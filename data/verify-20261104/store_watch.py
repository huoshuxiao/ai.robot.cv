#!/usr/bin/env python3
"""扩展存储快照看门狗：leveldb 一 compaction，可读的 `NNNNNN.log` 就折进 `.ldb`（压缩＋delta），
整段状态（`results/skipped/filtered/records` 这些数组）事后**取不出来**——本仓库已被这件事咬过两次
（11-04 19:47→20:57 折过一次，D/E 两格当场从"能读"变成"只能抢救少数字段"）。
这个看门狗只做一件事：目录里任何一个数据文件的 (名字, 大小, mtime) 一变，就把整目录**读一份留在工程内**。

对浏览器目录严格只读：只 `read_bytes`/`copy`，不写、不 lock、不删（`LOCK` 文件本身跳过不复制）。
写入面只有 `--out`（默认 `data/store-snapshots/`，在本工程内）。

用法：
  .venv/bin/python data/verify-20261104/store_watch.py --once        # 扫一遍就退（夹具/自检用）
  .venv/bin/python data/verify-20261104/store_watch.py --max-minutes 240   # 守 4 小时
  WATCH_TEETH=1 .venv/bin/python data/verify-20261104/store_watch.py --once --store <夹具目录> --out <夹具输出>
"""
from __future__ import annotations

import argparse
import datetime
import json
import pathlib
import shutil
import time

DATA_GLOBS = ("*.log", "*.ldb", "CURRENT", "MANIFEST-*")
SKIP_NAMES = {"LOCK"}  # leveldb 的锁文件：空且由 Chrome 持有，复制它没有信息、还可能误导「谁在写」


def fingerprint(store: pathlib.Path) -> dict:
    """目录现状的可比较签名。用 (大小, mtime_ns) 而不是只 mtime：跨文件系统拷贝时 mtime 可能相同。

Args:
    store: 扩展存储目录。
    """
    out = {}
    for pattern in DATA_GLOBS:
        for p in sorted(store.glob(pattern)):
            if p.name in SKIP_NAMES or not p.is_file():
                continue
            st = p.stat()
            out[p.name] = [st.st_size, st.st_mtime_ns]
    return out


def copy_one(p: pathlib.Path, target: pathlib.Path) -> str:
    """把一枚源文件复制进快照目录，返回要写进 manifest 的那一格（拿不到就返回 `名字:MISSING-原因`）。

Args:
    p: p 输入值。
    target: target 输入值。

为什么单独拆出来：LevelDB 会在"列完目录"与"读这一个"之间把它换掉（compaction 删旧 `.log`），
那**不是错误、是常态**。11-18 00:18:15 这场看门狗就是死在这一格上——旧代码只
`except PermissionError`，`FileNotFoundError` 直接穿出主循环，214 枚快照之后没人再抓证据，
而发送腿的数组恰好在 compaction 之后就再也取不回来。
拆成函数也是为了可测：夹具能直接喂一枚不存在的路径，验"不抛＋留 MISSING 标记"。
    """
    try:
        (target / p.name).write_bytes(p.read_bytes())
        return f"{p.name}:{p.stat().st_size}"
    except OSError as error:  # FileNotFoundError / PermissionError / 设备忙，一视同仁：记下来，别死
        (target / f"{p.name}.MISSING").write_text(f"{type(error).__name__}: {error}\n", encoding="utf-8")
        return f"{p.name}:MISSING-{type(error).__name__}"


def snapshot(store: pathlib.Path, out_root: pathlib.Path, reason: str) -> pathlib.Path:
    """创建扩展存储的一致性快照。

    Args:
        store: 扩展存储目录。
        out_root: 快照输出根目录。
        reason: 创建快照的原因。
    """
    stamp = time.strftime("%Y%m%d-%H%M%S")
    target = out_root / stamp
    n = 1
    while target.exists():  # 同一秒内两次变更（compaction 常连着写）：加序号，绝不覆盖上一份
        target = out_root / f"{stamp}-{n}"
        n += 1
    target.mkdir(parents=True)
    # 第 23 号（乙）：**先落一枚空壳 manifest，再复制文件**。
    # 旧顺序（mkdir → 复制 → 最后写 manifest）留过第三种状态：11-13/11-17/11-18 各一枚目录里只有 1 枚 `.log`
    # 却没有 manifest（第三枚正是 00:18:15 那次崩溃当场留下的，mtime 00:18:17），合计 12.5 MB；
    # 而 `prune()` 认定"我的目录"的条件是**带 SNAPSHOT.json** ⇒ 那种帧永远不会被回收，也不会被点名。
    # 现在帧只有两种状态：`incomplete=true`（复制中断）与 `incomplete=false`（完整），没有第三种。
    壳 = {"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "reason": reason, "store": str(store),
         "files": [], "missing": [], "incomplete": True}
    (target / "SNAPSHOT.json").write_text(json.dumps(壳, ensure_ascii=False, indent=2), encoding="utf-8")
    copied = []
    for pattern in DATA_GLOBS:
        for p in sorted(store.glob(pattern)):
            if p.name in SKIP_NAMES or not p.is_file():
                continue
            格 = copy_one(p, target)
            if 格:
                copied.append(格)
    manifest = {
        "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "reason": reason,
        "store": str(store),
        "files": copied,
        "missing": [c.split(":")[0] for c in copied if ":MISSING-" in c],
        "incomplete": False,
    }
    (target / "SNAPSHOT.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return target


def frame_epoch(name: str) -> float | None:
    """帧名 `YYYYMMDD-HHMMSS` ⇒ 本地epoch；名不对形的帧不算我的帧（宁可不删）。

Args:
    name: 检查、记录或配置项的名称。
    """
    try:
        return datetime.datetime.strptime(name, "%Y%m%d-%H%M%S").timestamp()
    except ValueError:
        return None


def prune(out_root: pathlib.Path, keep: int, keep_minutes: float = 0.0,
          max_mb: float = 0.0, now: float | None = None) -> dict:
    """只清我自己写的快照目录（名字必须匹配我这套时间戳格式），别的任何目录不碰。

Args:
    out_root: 快照输出根目录。
    keep: 至少保留的快照数量。
    keep_minutes: 必须保留的分钟数。
    max_mb: 快照总大小上限 MB。
    now: 清理策略使用的当前时间。

保留规则从"只看条数"改成**条数 ∪ 时间窗**：11-17 现读，爆发写量下相邻帧只差 16 秒
⇒ `--keep 240` 只够盖 ~64 分钟的连续跑场，而那一跑已经跑到 59 分钟还没进发送腿——
再写下去，**本场开头的帧会被自己剪掉**，而那正是 compaction 之后唯一能回看的东西。
`--max-mb` 是硬闸（磁盘不是借口：现读单帧 ~7 MB、242 帧 1.5 GB、本盘还剩 98 GB），
它一旦真的动到时间窗内的帧，就在返回里点名 `lost_in_window`——剪掉证据必须留下话，不许静默。
    """
    now = now if now is not None else time.time()
    半截: list[str] = []
    旧帧: list[str] = []
    无壳: list[str] = []
    mine = []
    for d in out_root.iterdir():
        if not (d.is_dir() and d.name[:8].isdigit() and "-" in d.name):
            continue
        if not (d / "SNAPSHOT.json").exists():
            # 第 23 号剩下的最后一种形状：**连空壳都没有**的目录（甲′落地之前那批）。
            # 旧版把它整个 `continue` 掉 ⇒ 它既不进保留数、也不进回收，永远没人知道它存在（磁盘与取证两头漏）。
            # 现在**点名但不删**：里面可能是那次 compaction 前唯一一份 `.log` 副本，删不删归用户，不许由我替他决定。
            无壳.append(d.name)
            continue
        # 第 23 号（乙）的另一半：`incomplete=true` 的帧**不删**，只点名——它是"复制中途被打断"的物证，
        # 正是旧版那种"没有 manifest 就永远没人管"的目录该有的替代形状（有名字、有状态、看得见）。
        try:
            壳 = json.loads((d / "SNAPSHOT.json").read_text(encoding="utf-8"))
        except (ValueError, OSError):
            壳 = {}
        if 壳.get("incomplete") is True:
            半截.append(d.name)
            continue
        # 键**不存在**＝第 23 号落地之前写的旧帧（那时还没有 incomplete 这枚键）⇒ 按普通旧帧回收。
        # 把"没这枚键"也当半截保留，会让旧帧永远清不掉——那正是我要消掉的那种漏。
        if "incomplete" not in 壳:
            旧帧.append(d.name)
        mine.append(d)
    mine.sort(key=lambda d: d.name)
    if not mine:
        return {"removed": [], "kept": 0, "lost_in_window": [], "半截": 半截, "旧帧": 旧帧, "无壳": 无壳}
    窗 = keep_minutes * 60.0
    keep_set = set(d.name for d in (mine[-keep:] if keep > 0 else []))
    if 窗 > 0:
        for d in mine:
            epoch = frame_epoch(d.name)
            if epoch is not None and now - epoch <= 窗:
                keep_set.add(d.name)
    待删 = [d for d in mine if d.name not in keep_set]
    lost_in_window: list[str] = []
    if max_mb > 0:
        def _kb(名: str) -> float:
            """将字节数格式化为 KB 文本。

            Args:
                名: 命令或报告项名称。
            """
            目 = out_root / 名
            return sum(f.stat().st_size for f in 目.rglob("*") if f.is_file()) / 1024.0 if 目.is_dir() else 0.0
        留 = sorted(keep_set)
        总kb = sum(_kb(n) for n in 留)
        限 = max_mb * 1024.0
        while 总kb > 限 and len(留) > 1:
            最旧 = 留[0]
            老 = _kb(最旧)
            留.pop(0)
            总kb -= 老
            待删.append(out_root / 最旧)
            # 走到这里说明这一枚本来被"条数或时间窗"护着，是尺寸闸把它挤掉了 ⇒ 必须点名
            lost_in_window.append(最旧)
    removed = []
    for d in 待删:
        try:
            shutil.rmtree(d)
            removed.append(d.name)
        except OSError as exc:
            print(f"[保留数] 删不掉 {d.name}（{exc}）", flush=True)
    return {"removed": removed, "kept": len(mine) - len(removed),
            "lost_in_window": lost_in_window, "半截": 半截, "旧帧": 旧帧, "无壳": 无壳}


def notice_changes(收: dict, 已报: dict[str, tuple[str, ...]]) -> dict[str, tuple[str, ...]]:
    """更新保留提示状态并返回本轮需要打印的新变化。

    Args:
        收: prune 返回的保留与删除结果。
        已报: 本轮运行已打印过的提示名称元组。

    Returns:
        只包含新增或名称集合发生变化的提示。
    """
    变化 = {}
    for 键 in ("半截", "无壳"):
        名称 = tuple(收.get(键) or [])
        if 名称 and 名称 != 已报.get(键, ()):
            变化[键] = 名称
        已报[键] = 名称
    return 变化


def main() -> int:
    """执行脚本入口流程并返回退出码。"""
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--store",
        default="data/browser/boss/Default/Local Extension Settings/kmfpideafheokddegigiohnbmdagfdgf",
    )
    ap.add_argument("--out", default="data/store-snapshots")
    ap.add_argument("--interval", type=float, default=2.0)
    ap.add_argument("--max-minutes", type=float, default=0.0, help="0＝不限时（--once 模式下用不上）")
    ap.add_argument("--keep", type=int, default=12)
    ap.add_argument(
        "--keep-minutes", type=float, default=180.0,
        help="这个时间内的帧一律保留（0＝只看条数，回到旧行为）；"
             "跑一场 1 小时以上时，只按条数会把本场开头的帧剪掉",
    )
    ap.add_argument("--max-mb", type=float, default=8192.0,
                    help="快照总占用的硬闸；真动到时间窗内的帧时会点名报出来（0＝不设闸）")
    ap.add_argument("--once", action="store_true", help="扫一遍就退出（夹具与自检用）")
    ap.add_argument("--state", default="", help="签名存这个文件，跨次比较用；默认 <out>/.watch-state.json")
    args = ap.parse_args()

    store = pathlib.Path(args.store)
    out_root = pathlib.Path(args.out)
    if not store.is_dir():
        print(f"[拒绝] 存储目录不存在：{store}", flush=True)
        return 2
    out_root.mkdir(parents=True, exist_ok=True)
    state_path = pathlib.Path(args.state) if args.state else out_root / ".watch-state.json"

    def run_once(prev: dict | None) -> tuple[dict, int]:
        """执行单次存储监控与快照采集。

        Args:
            prev: 上一轮监控状态。
        """
        fp = fingerprint(store)
        if not fp:
            print(f"[注] {store} 里没有任何数据文件（{', '.join(DATA_GLOBS)}）⇒ 这一趟不快照", flush=True)
            return {}, 0
        changed = []
        if prev is not None:
            for name, val in fp.items():
                old = prev.get(name)
                if old is None:
                    changed.append(f"+{name}:{val[0]}")
                elif old != val:
                    changed.append(f"~{name}:{old[0]}→{val[0]}")
            for name in prev:
                if name not in fp:
                    changed.append(f"-{name}")
        if prev is None:
            reason = f"首次建档（{len(fp)} 个数据文件）"
        elif changed:
            reason = "变更：" + " ".join(changed)
        else:
            return fp, 0
        target = snapshot(store, out_root, reason)
        print(f"[快照] {target}｜{reason}", flush=True)
        return fp, 1

    prev = None
    提示状态 = {}
    if state_path.exists():
        try:
            prev = json.loads(state_path.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            prev = None
    deadline = time.time() + args.max_minutes * 60 if args.max_minutes else None
    snaps = 0
    while True:
        prev, made = run_once(prev)
        snaps += made
        state_path.write_text(json.dumps(prev, ensure_ascii=False), encoding="utf-8")
        # 保留数每次都收：只在新落快照时清，会让旧快照一直挂在盘上（夹具第 6 格量到的就是这个）
        收 = prune(out_root, args.keep, args.keep_minutes, args.max_mb)
        removed = 收["removed"]
        if removed:
            print(f"[保留数] 清掉更早的 {len(removed)} 份：{','.join(removed)}"
                  f"｜留 {收['kept']} 份（条数 {args.keep} ∪ 时间窗 {args.keep_minutes:.0f} 分钟）", flush=True)
        if 收["lost_in_window"]:
            print(f"[证据被剪] 尺寸上限 {args.max_mb:g} MB 动到了**时间窗内**的帧："
                  f"{','.join(收['lost_in_window'])} ⇒ 这一段的 compaction 前状态再也回看不了", flush=True)
        提示 = notice_changes(收, 提示状态)
        if "半截" in 提示:
            print(f"[半截帧] {len(提示['半截'])} 份 incomplete 的帧被保留不删：{','.join(提示['半截'][:6])}"
                  "（复制中途被打断的物证）", flush=True)
        if "无壳" in 提示:
            尺 = sum(sum(f.stat().st_size for f in (pathlib.Path(args.out) / n).rglob("*") if f.is_file())
                     for n in 提示["无壳"])
            print(f"[无 manifest 帧] {len(提示['无壳'])} 份共 {尺/1048576:.1f} MB 连空壳都没有（甲′之前那批）："
                  f"{','.join(sorted(提示['无壳'])[:6])} ⇒ **不删**：里面可能是那次 compaction 前唯一的 `.log` 副本，"
                  "删不删归用户；旧版直接 `continue`，所以它们谁也看不见", flush=True)
        if args.once:
            return 0
        if deadline and time.time() >= deadline:
            print(f"[收工] 守了 {args.max_minutes:.0f} 分钟，共落 {snaps} 份快照", flush=True)
            return 0
        time.sleep(args.interval)


if __name__ == "__main__":
    raise SystemExit(main())
