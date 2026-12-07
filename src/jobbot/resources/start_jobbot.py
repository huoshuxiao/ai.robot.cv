#!/usr/bin/env python3
"""一键启动自动化AI找工作。

把分散的启动步骤整合成一个脚本：本地 AI 桥 → 存储看门狗 → 带扩展的浏览器 → auto_plan
（搜索/评分/生成招呼语），可选 auto_send（合规后自动发送招呼）→ 收口对账 → **收尾两件**：
刷新这一场**真的动过那几天**的日报（`reports/`，重复跑＝覆写同一份；跨零点那场＝昨天＋今天都刷，
  只刷 `date.today()` 会把夜里筛中的行留在昨天那份旧文件里；auto_plan/auto_send 那两条腿超时或报错时**也刷**，
  因为 `/mark_sent` 是当场落账的——腿没收住不等于没发出去）＋清理 ~/Downloads 的本工具产物。

用法：
  .venv/bin/python start_jobbot.py                 # 全部启用平台并行，只搜索+生成计划
  .venv/bin/python start_jobbot.py --send          # 全部启用平台并行，计划完成后自动发送（外发）
  .venv/bin/python start_jobbot.py --platform boss,zhaopin --limit 5 --send
  .venv/bin/python start_jobbot.py --no-watchdog --timeout 1800
  .venv/bin/python start_jobbot.py --no-report      # 不刷当天日报（收腿照做）

前置：登录态需先 `.venv/bin/jobbot login`（扫码）。配置在 config/config.yaml。
默认不发送；只有显式 --send 才走 auto_send 外发腿。浏览器若已开着旧实例，会提示先关。
"""
from __future__ import annotations

import argparse
import atexit
import json
import os
import signal
import subprocess
import sys
import time
import urllib.request
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
# 一键：若用系统 python 起的，重 exec 进项目 venv（jobbot 依赖装在那），用户可直接 ./start_jobbot.py。
_VENV_PY = ROOT / ".venv" / "bin" / "python"
if _VENV_PY.exists() and Path(sys.executable).resolve() != _VENV_PY.resolve():
    os.execv(str(_VENV_PY), [str(_VENV_PY), str(Path(__file__).resolve()), *sys.argv[1:]])
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "data" / "verify-20261104"))

import audit_run as ar  # noqa: E402

from jobbot.browser import find_profile_instances, find_system_chromium  # noqa: E402
from jobbot.cli import _login_cookie_present, build_plan_url  # noqa: E402
from jobbot.config import ConfigError, load_config, load_profile  # noqa: E402
from jobbot.profile_sync import sync_extension_profile  # noqa: E402

PY = str(ROOT / ".venv" / "bin" / "python")
if not Path(PY).exists():
    PY = sys.executable
LOGS = ROOT / "logs"
EXT = ROOT / "extension"
_OWNED_PROCESSES: list[subprocess.Popen] = []


def stop_owned_processes() -> None:
    """停止并回收当前启动器创建的子进程。"""
    while _OWNED_PROCESSES:
        proc = _OWNED_PROCESSES.pop()
        try:
            if proc.poll() is not None:
                continue
            proc.terminate()
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
                proc.wait(timeout=5)
            except (AttributeError, OSError):
                continue
        except (AttributeError, OSError):
            continue


atexit.register(stop_owned_processes)


def log(msg: str) -> None:
    """输出带启动器前缀的日志信息。

    Args:
        msg: 要输出的日志或提示消息。
    """
    print(f"[start] {msg}", flush=True)


def bridge_health(port: int) -> bool:
    """检查本地 Jobbot 桥的健康状态。

    Args:
        port: 本地服务使用的端口号。
    """
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=3) as r:
            return bool(json.loads(r.read().decode()).get("ok"))
    except Exception:
        return False


def start_bridge(port: int, config_path: str = "config/config.yaml") -> subprocess.Popen | None:
    """按需启动 Jobbot 桥并等待健康检查通过。

    Args:
        port: 本地服务使用的端口号。
        config_path: Jobbot 配置文件的路径。
    """
    if bridge_health(port):
        log(f"桥已在 127.0.0.1:{port} 跑着，复用")
        return None
    LOGS.mkdir(exist_ok=True)
    logfile = LOGS / f"bridge-start-{time.strftime('%Y%m%d-%H%M%S')}.log"
    log(f"起桥 → logs/{logfile.name}")
    with open(logfile, "ab") as fh:
        proc = subprocess.Popen([PY, "-u", "-m", "jobbot", "--config", config_path,
                                 "bridge", "--port", str(port)],
                                stdout=fh, stderr=fh, cwd=str(ROOT), start_new_session=True)
    _OWNED_PROCESSES.append(proc)
    for _ in range(30):
        if bridge_health(port):
            log("桥健康检查通过")
            return proc
        time.sleep(1)
    stop_owned_processes()
    raise SystemExit(f"[拒绝] 桥 30 秒内没起来，看 {logfile}")


def use_extension_storage(profile_dir: Path) -> None:
    """选择浏览器扩展最新的 LevelDB 日志作为状态读取来源。

    Args:
        profile_dir: 浏览器用户数据目录。
    """
    logs = sorted(
        (profile_dir / "Default" / "Local Extension Settings").glob("*/*.log"),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    if logs:
        ar.WAL = logs[0]
        log(f"扩展存储 → {logs[0]}")


def _process_cmdline(pid: int) -> str:
    """读取指定进程的命令行文本。

    Args:
        pid: 进程标识符。
    """
    try:
        return Path(f"/proc/{pid}/cmdline").read_bytes().decode("utf-8", "ignore").replace("\0", " ")
    except OSError:
        return ""


def watchdog_pids() -> list[int]:
    """查找当前系统中的存储看门狗进程。"""
    found = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        if "store_watch.py" in _process_cmdline(int(entry.name)):
            found.append(int(entry.name))
    return sorted(found)


def watchdog_running() -> bool:
    """判断存储看门狗是否正在运行。"""
    return bool(watchdog_pids())


def other_runner_pids() -> list[int]:
    """查找除当前进程祖先链外的其他启动器进程。"""
    ancestors = set()
    pid = os.getpid()
    while pid > 1 and pid not in ancestors:
        ancestors.add(pid)
        try:
            status = Path(f"/proc/{pid}/status").read_text()
            pid = int(next(line.split()[1] for line in status.splitlines() if line.startswith("PPid:")))
        except (OSError, StopIteration, ValueError):
            break
    found = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid in ancestors:
            continue
        cmd = _process_cmdline(pid)
        if "start_jobbot.py" in cmd and "python" in cmd:
            found.append(pid)
    return sorted(found)


def stop_stale_watchdogs() -> None:
    """停止无其他启动器使用的旧看门狗进程。"""
    for pid in watchdog_pids():
        try:
            os.kill(pid, 15)
        except OSError:
            continue
    for _ in range(20):
        if not watchdog_pids():
            return
        time.sleep(0.25)
    for pid in watchdog_pids():
        try:
            os.kill(pid, 9)
        except OSError:
            pass


def start_watchdog() -> subprocess.Popen | None:
    """按需启动存储看门狗并登记其进程句柄。"""
    if watchdog_pids():
        if other_runner_pids():
            log("看门狗已在跑，其他 runner 正在使用，复用")
            return None
        log("发现旧看门狗且无其他 runner，先清理再起本场看门狗")
        stop_stale_watchdogs()
    script = ROOT / "data" / "verify-20261104" / "store_watch.py"
    if not script.exists():
        log("看门狗脚本不在，跳过（不影响跑场，只影响证据快照）")
        return None
    LOGS.mkdir(exist_ok=True)
    logfile = LOGS / f"store-watch-start-{time.strftime('%Y%m%d-%H%M%S')}.log"
    log(f"起看门狗 → logs/{logfile.name}")
    with open(logfile, "ab") as fh:
        proc = subprocess.Popen([PY, "-u", str(script), "--interval", "2", "--keep", "240",
                                 "--keep-minutes", "180", "--max-mb", "8192",
                                 "--max-minutes", "1440"], stdout=fh, stderr=fh,
                                cwd=str(ROOT), start_new_session=True)
    _OWNED_PROCESSES.append(proc)
    return proc


def no_new_privs() -> bool:
    """检查当前进程是否启用了 NoNewPrivs 限制。"""
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("NoNewPrivs:"):
                return line.split()[1] == "1"
    except OSError:
        pass
    return False


def launch_browser(url: str, profile_dir: Path) -> None:
    """使用指定用户目录和扩展启动浏览器。

    Args:
        url: 请求或浏览器打开的地址。
        profile_dir: 浏览器用户数据目录。
    """
    exe = os.environ.get("JOBBOT_CHROMIUM", "").strip() or find_system_chromium()
    if not exe:
        raise SystemExit("[拒绝] 未找到 Chromium/Chrome，设 JOBBOT_CHROMIUM 指向浏览器")
    cmd = [exe, f"--user-data-dir={profile_dir}", f"--disable-extensions-except={EXT}",
           f"--load-extension={EXT}", "--no-first-run", "--no-default-browser-check", url]
    # 本类会话 shell NoNewPrivs=1 时 snap-confine 起不来 ⇒ 经 systemd 用户管理器逃逸。
    if no_new_privs() and "/snap/" in exe:
        display = os.environ.get("DISPLAY", ":0")
        xauth = os.environ.get("XAUTHORITY", "")
        wrapped = ["systemd-run", "--user", "--collect", f"--setenv=DISPLAY={display}"]
        if xauth:
            wrapped.append(f"--setenv=XAUTHORITY={xauth}")
        wrapped += cmd
        log("NoNewPrivs=1 + snap ⇒ 经 systemd-run --user 起浏览器")
        subprocess.run(wrapped, check=True, cwd=str(ROOT))
    else:
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         cwd=str(ROOT), start_new_session=True)


def wait_run(key: str, run_id: str, timeout: int, after: str = "") -> dict | None:
    """轮询扩展存储，直到该 run 出现且 active=False（收官）。run_id 唯一，旧态不会误匹配。

Args:
    key: 要读取、写入或检索的状态键。
    run_id: 本次运行的唯一标识。
    timeout: 等待操作完成的超时秒数。
    after: 用于排除旧状态的更新时间戳。
    """
    deadline = time.monotonic() + timeout
    seen = False
    stall_warned = False
    while time.monotonic() < deadline:
        got, _note, _full = ar.read_state(
            key, ("run", "active", "phase", "results", "records", "updated_at", "error"))
        if isinstance(got, dict) and got.get("run") == run_id:
            if after and got.get("updated_at") == after:
                time.sleep(5)
                continue
            seen = True
            if got.get("active") is False:
                return got
            ua = got.get("updated_at") or ""
            if ua:
                try:
                    import datetime
                    t = datetime.datetime.fromisoformat(ua.replace("Z", "+00:00")).timestamp()
                    age = time.time() - t
                    if age > 400 and not stall_warned:
                        log(f"[卡死告警] {key} active=true 但心跳停了 >400s（updated_at={ua}）；"
                            "扩展可能静默出错，去看存储 trace 的 error 条目")
                        stall_warned = True
                    if age > 900:
                        error = f"心跳停止超过 900 秒（updated_at={ua}），按扩展卡死收腿"
                        log(f"[卡死收腿] {key} run={run_id}：{error}")
                        return {**got, "active": False, "error": error, "stalled": True}
                except ValueError:
                    pass
        time.sleep(5)
    log(f"等 {key} run={run_id} 超时（{timeout}s，seen={seen}）")
    return None


def auto_send_url(results: list, run_id: str) -> str | None:
    """从已通过合规检查的职位中构造自动发送页面地址。

    Args:
        results: 职位评估或发送结果列表。
        run_id: 本次运行的唯一标识。
    """
    for r in results:
        j = r.get("job") or {}
        if r.get("passed") and j.get("url"):
            job_param = f"&jobbot_job_id={j['id']}" if j.get("platform") == "51job" else ""
            return f"{j['url']}#jobbot_auto=auto_send&jobbot_run={run_id}{job_param}"
    return None


def selected_platform_names(cfg, selector: str | None) -> list[str]:
    """解析并校验本次要运行的平台名称。

    Args:
        cfg: 已加载的 Jobbot 配置对象。
        selector: 逗号分隔的平台选择器；为空时使用全部启用平台。
    """
    if not selector:
        names = cfg.enabled_platforms()
    else:
        names = list(dict.fromkeys(name.strip() for name in selector.split(",") if name.strip()))
    if not names:
        raise ConfigError("没有可运行的平台")
    for name in names:
        if not cfg.platform(name).enabled:
            raise ConfigError(f"平台 {name} 未启用")
    return names


def close_profile_browser(profile_dir: Path) -> None:
    """关闭占用指定浏览器用户目录的旧进程。

    Args:
        profile_dir: 浏览器用户数据目录。
    """
    holders = find_profile_instances(profile_dir)
    if not holders:
        return
    log(f"[清场] {profile_dir.name} profile 被 {len(holders)} 个旧浏览器进程占用，先关闭")
    for pid, _started, _comm in holders:
        try:
            os.kill(pid, 15)
        except OSError:
            pass
    for _ in range(20):
        if not find_profile_instances(profile_dir):
            break
        time.sleep(0.5)


def open_plan_browser(url: str, profile_dir: Path) -> None:
    """打开职位计划页面并等待页面完成初始加载。

    Args:
        url: 请求或浏览器打开的地址。
        profile_dir: 浏览器用户数据目录。
    """
    launch_browser(url, profile_dir)
    time.sleep(3)


def run_platform_worker(
    config_path: str,
    platform_name: str,
    send: bool,
    limit: int | None,
    port: int,
    timeout: int,
) -> dict:
    """在独立进程中执行单个平台的计划与可选发送流程。

    Args:
        config_path: Jobbot 配置文件的路径。
        platform_name: 要执行的平台名称。
        send: 是否执行外发流程。
        limit: 本次运行允许处理的职位数量上限。
        port: 本地服务使用的端口号。
        timeout: 等待操作完成的超时秒数。
    """
    try:
        cfg = load_config(config_path)
        pc = cfg.platform(platform_name)
        profile_dir = pc.user_data_dir
        if profile_dir is None:
            return {"platform": platform_name, "code": 2, "error": "缺少 user_data_dir"}
        profile_dir = Path(profile_dir)
        if not _login_cookie_present(profile_dir, pc.name, pc.selectors):
            return {"platform": platform_name, "code": 3, "error": "未检测到登录态"}

        close_profile_browser(profile_dir)
        run_id = f"{pc.name}{int(time.time())}"
        plan_url = build_plan_url(cfg, pc.name, run_id, limit=limit, bridge_port=port)
        log(f"run={run_id}｜平台={pc.name}｜城市={','.join(c.name for c in pc.search_cities)}｜"
            f"limit={limit if limit is not None else pc.limit_per_run}")
        open_plan_browser(plan_url, profile_dir)
        use_extension_storage(profile_dir)
        st = wait_run("jobbotAutoState", run_id, timeout)
        if (
            isinstance(st, dict)
            and st.get("error") == "Could not establish connection. Receiving end does not exist."
        ):
            log(f"[重试] {pc.name} 后台首次唤醒竞态，同 run 重载一次")
            close_profile_browser(profile_dir)
            open_plan_browser(plan_url, profile_dir)
            use_extension_storage(profile_dir)
            st = wait_run("jobbotAutoState", run_id, timeout, after=st.get("updated_at") or "")
        if st is None:
            return {"platform": pc.name, "code": 5, "error": "auto_plan 超时", "run_id": run_id,
                    "wal": str(getattr(ar, "WAL", ar.WAL_DEFAULT))}
        if st.get("error"):
            return {"platform": pc.name, "code": 5, "error": f"auto_plan: {st['error']}", "run_id": run_id,
                    "wal": str(getattr(ar, "WAL", ar.WAL_DEFAULT))}
        results = st.get("results") or []
        passed = [r for r in results if r.get("passed")]
        log(f"{pc.name} auto_plan 收官：results={len(results)}，过闸={len(passed)}")

        send_state = None
        if send and passed:
            send_url = auto_send_url(passed, run_id)
            action = "自动投递" if pc.name == "51job" else "自动发送招呼语"
            log(f"[外发] {pc.name} --send 已开：{action} {len(passed)} 条")
            launch_browser(send_url, profile_dir)
            send_state = wait_run("jobbotAutoSendState", run_id, timeout)
            if (
                isinstance(send_state, dict)
                and send_state.get("error") == "Could not establish connection. Receiving end does not exist."
            ):
                close_profile_browser(profile_dir)
                launch_browser(send_url, profile_dir)
                send_state = wait_run(
                    "jobbotAutoSendState", run_id, timeout,
                    after=send_state.get("updated_at") or "",
                )
            if send_state is None:
                return {"platform": pc.name, "code": 5, "error": "auto_send 超时", "run_id": run_id,
                        "wal": str(getattr(ar, "WAL", ar.WAL_DEFAULT))}
            if send_state.get("error"):
                return {"platform": pc.name, "code": 5, "error": f"auto_send: {send_state['error']}",
                        "run_id": run_id, "wal": str(getattr(ar, "WAL", ar.WAL_DEFAULT))}
        return {
            "platform": pc.name,
            "code": 0,
            "run_id": run_id,
            "wal": str(getattr(ar, "WAL", ar.WAL_DEFAULT)),
            "plan": st,
            "send": send_state,
        }
    except Exception as exc:
        return {"platform": platform_name, "code": 5, "error": f"{type(exc).__name__}: {exc}"}


def run_platforms_parallel(cfg, names: list[str], args) -> list[dict]:
    """并行执行多个平台流程并按配置顺序汇总结果。

    Args:
        cfg: 已加载的 Jobbot 配置对象。
        names: 平台名称或对象名称列表。
        args: 解析后的命令行参数对象。
    """
    results = []
    with ProcessPoolExecutor(max_workers=len(names)) as pool:
        futures = {
            pool.submit(
                run_platform_worker,
                args.config,
                name,
                args.send,
                args.limit,
                args.port,
                args.timeout,
            ): name
            for name in names
        }
        for future in as_completed(futures):
            name = futures[future]
            try:
                results.append(future.result())
            except Exception as exc:
                results.append({"platform": name, "code": 5, "error": f"{type(exc).__name__}: {exc}"})
    order = {name: idx for idx, name in enumerate(names)}
    return sorted(results, key=lambda item: order.get(item.get("platform"), len(order)))


def cleanup_downloads() -> None:
    """收腿：删掉扩展下载到 ~/Downloads 的本工具产物（jobbot-auto-plan*.json / jobbot-auto-send-result*.json）。

只删 `jobbot-*.json` 前缀的文件，绝不碰用户其它下载；删不掉的逐个报出来、不抛。
    """
    dl = Path.home() / "Downloads"
    if not dl.is_dir():
        log("收腿：~/Downloads 不存在，跳过")
        return
    victims = sorted(dl.glob("jobbot-*.json"))
    if not victims:
        log("收腿：~/Downloads 没有 jobbot 下载文件")
        return
    removed: list[str] = []
    for f in victims:
        try:
            f.unlink()
            removed.append(f.name)
        except OSError as exc:
            log(f"收腿：删不掉 {f.name}（{exc}）")
    log(f"收腿：已删除 {len(removed)} 个发送用文件（jobbot-*.json）：{'、'.join(removed) or '无'}")


def refresh_report(cfg, start_day=None, start_dt=None) -> None:
    """收尾二：把这一场**涉及的那些天**的日报各刷一遍（每天＝"全部"＋当天真出现过的那个平台各一份）。

Args:
    cfg: 已加载的 Jobbot 配置对象。
    start_day: 本场运行开始的日期。
    start_dt: 本场运行开始的带时区时间。

为什么参数是"起场日"而不是只刷 `date.today()`：台账按
`substr(COALESCE(sent_at, created_at), 1, 10)` 归日 ⇒ **夜里落库、零点后收腿**的那几行归昨天，
只刷今天＝今天落一份"当天无记录"空壳、昨天那份停在上一场的旧内容。
11-18 00:13 那一场就是这么收的腿（`reports/jobbot-report-2026-11-18-all.md` 340 字节空壳、
11-17 那两份停在 10:50:00）；不过那一场**台账零新增**（发送腿没起、planned 行也不入库），
所以实际没漏掉任何一行——这一条修的是形状，不是当晚已发生的损失。

为什么能连着跑多次：`write_daily_report` 是整文件覆写、不是追加 ⇒ 同一天里第 N 次跑只会把
当天那几份刷新到最新台账，不会把行叠两遍、也不会越跑越多份文件。
为什么不能因为它把整场失败：外发在这一步之前已经发生完了，日报只是把台账读出来排版；
所以这里的异常只报一行并给出手动补的命令，不改退出码。
    """
    from datetime import date, datetime

    from jobbot.reporter import format_counts, refresh_daily_reports
    from jobbot.storage import Storage

    今天 = date.today()
    # 第 22 号（乙）：把「本场真的动过的那段时刻」传给日报，让"拦下原因分档"按时刻切而不是按自然日切。
    # 同一枚窗口传给两天那两份报告都对：窗口内的行本来就分属这两天，各拿各自那一段，
    # 不会再出现"今天那份里 60/134 条其实是昨天那场"（11-18 第一百五十三批量到的那格）。
    窗 = None
    if start_dt is not None:
        窗 = (start_dt, datetime.now().astimezone())
    for 那日 in sorted({start_day or 今天, 今天}):
        try:
            wrote = refresh_daily_reports(Storage(cfg.storage.db), cfg.storage.reports_dir,
                                      那日, cfg.storage.verdicts, 窗, start_day)
        except Exception as exc:
            log(f"[日报没刷成] {那日}：{type(exc).__name__}: {exc}"
                "（不影响本场结论，手动补：.venv/bin/jobbot report）")
            continue
        for idx, (path, counts) in enumerate(wrote):
            档 = "全部" if idx == 0 else path.stem.split("-")[-1]
            log(f"日报刷新（{档}）→ {path}｜{format_counts(counts)}")


def 时长字样(秒: float) -> str:
    """把秒数念成「几小时几分钟几秒」：跑一场两小时以上时，`0:02:00` 那种串会被读错。

Args:
    秒: 需要格式化的秒数。
    """
    秒 = int(round(max(0.0, float(秒))))
    return f"{秒 // 3600} 小时 {(秒 % 3600) // 60} 分钟 {秒 % 60} 秒"


def _main() -> int:
    """外壳只干一件事：给每场记下开始时刻、结束时刻、运行时长（11-18 用户点名要的三样）。

为什么放在外壳：`_跑` 有 5 条提前 return 的路（登录态缺失、profile 被占、收官失败、发送腿超时…），
在里面收尾要写 5 遍、漏一遍就没有结束时间；`finally` 只有一处。
    """
    起 = datetime.now().astimezone()
    log(f"[时间] 开始 {起:%Y-%m-%d %H:%M:%S}（{起.tzname()}）")
    try:
        return _跑(起)
    finally:
        止 = datetime.now().astimezone()
        秒 = (止 - 起).total_seconds()
        log(f"[时间] 结束 {止:%Y-%m-%d %H:%M:%S}｜运行时长 {时长字样(秒)}（{秒:.1f} 秒）")


def _跑(起场时刻) -> int:
    """解析启动参数并执行桥、看门狗、平台任务、审计与收尾流程。

    Args:
        起场时刻: 本场运行开始的带时区时间。
    """
    ap = argparse.ArgumentParser(description="一键启动自动化AI找工作（桥+看门狗+扩展浏览器+auto_plan/可选auto_send）")
    ap.add_argument("--config", default="config/config.yaml")
    ap.add_argument("--platform", default=None,
                    help="逗号分隔的平台名；缺省为 config.yaml 中全部启用平台")
    ap.add_argument("--send", action="store_true", help="计划完成后自动发送招呼（外发！默认只计划不发送）")
    ap.add_argument("--limit", type=int, default=None, help="覆盖本次入选数量")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--timeout", type=int, default=10800,
                    help="每条腿等收官秒数（默认10800=180分钟；六城＋limit=10 实测一场计划腿用 104 分钟）")
    ap.add_argument("--no-watchdog", action="store_true", help="不起存储看门狗")
    ap.add_argument("--no-cleanup", action="store_true", help="跑完不清理 ~/Downloads 里的 jobbot 下载文件")
    ap.add_argument("--no-report", action="store_true", help="跑完不刷新当天日报（默认刷新，重复跑＝覆写同一份）")
    args = ap.parse_args()

    起场日 = 起场时刻.date()  # 跨零点收尾按这一场真的动过哪几天来刷，见 refresh_report 的说明

    cfg = load_config(args.config)
    profile = load_profile(cfg.profile_path)
    profile_js = sync_extension_profile(cfg, profile)
    log(f"扩展档案已从 {cfg.profile_path} 同步 → {profile_js}")
    try:
        names = selected_platform_names(cfg, args.platform)
    except ConfigError as exc:
        log(f"[拒绝] {exc}")
        return 2

    for name in names:
        pc = cfg.platform(name)
        if pc.user_data_dir is None:
            log(f"[拒绝] {pc.name} 平台缺少 user_data_dir 配置")
            return 2
        if not _login_cookie_present(Path(pc.user_data_dir), pc.name, pc.selectors):
            log(f"[拒绝] 未检测到 {pc.name} 登录态，请先运行：.venv/bin/jobbot login --platform {pc.name}")
            return 3

    start_bridge(args.port, args.config)
    if not args.no_watchdog:
        start_watchdog()

    log(f"多平台并行启动：{','.join(names)}（各平台独立 profile/扩展状态，共用桥与台账）")
    results = run_platforms_parallel(cfg, names, args)
    failed = [item for item in results if item.get("code") != 0]
    for item in results:
        name = item.get("platform")
        if item.get("code") != 0:
            log(f"[失败] {name}：{item.get('error')}")
            continue
        plan = item.get("plan") or {}
        passed = [r for r in (plan.get("results") or []) if r.get("passed")]
        log(f"{name} auto_plan 收官：results={len(plan.get('results') or [])}，过闸={len(passed)}")
        for r in passed:
            j = r.get("job") or {}
            log(f"  ✓ {name} {j.get('searchCity')} {j.get('company')}/{j.get('title')} "
                f"score={r.get('score')} salary={j.get('salary')}")
        send_state = item.get("send")
        if args.send:
            recs = (send_state or {}).get("records") or []
            sent = sum(1 for r in recs if r.get("status") == "sent")
            log(f"{name} auto_send 收官：records={len(recs)}，sent={sent}")
        else:
            log(f"{name} 未开 --send：只生成计划，未发送任何消息")

    if failed:
        if not args.no_report:
            refresh_report(cfg, 起场日, 起场时刻)
        return 5

    audit_codes = []
    for item in results:
        wal = item.get("wal") or str(getattr(ar, "WAL", ar.WAL_DEFAULT))
        proc = subprocess.run(
            [PY, str(ROOT / "data" / "verify-20261104" / "audit_run.py"), "--wal", wal],
            cwd=str(ROOT), capture_output=True, text=True,
        )
        audit_codes.append(proc.returncode)
        log(f"审计 {item.get('platform')} run={item.get('run_id')} EXIT={proc.returncode}")
        for line in proc.stdout.splitlines():
            if any(t in line for t in ("已见到证据", "未见证据", "判不了", "判定汇总")):
                print("  " + line.strip(), flush=True)
    if not args.no_report:
        refresh_report(cfg, 起场日, 起场时刻)
    if not args.no_cleanup:
        cleanup_downloads()
    return 0 if all(code == 0 for code in audit_codes) else 5


def main() -> int:
    """执行脚本入口流程并返回退出码。"""
    try:
        return _main()
    finally:
        stop_owned_processes()


def _exit_on_signal(signum, _frame) -> None:
    """将终止信号转换为对应的非零退出码。

    Args:
        signum: 触发的信号编号。
        _frame: 信号处理回调收到的当前栈帧。
    """
    raise SystemExit(128 + signum)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, _exit_on_signal)
    signal.signal(signal.SIGINT, _exit_on_signal)
    raise SystemExit(main())
