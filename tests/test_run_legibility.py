"""这一场"看得懂自己跑了什么"的三格：日报按时刻切窗、按轮次排序、跑场日志记下时间。

对应的三条指令都是 11-18 平台实跑里量出来的：
- 第 22 号：日报的拦下分档按**自然日**切，而一场跑 1.5-3 小时常跨零点 ⇒ 底场 148 条拦下被拆成
  `11-17: 88｜11-18: 60`，今天那份里 44.8% 其实是昨天那场的尾巴；
- 一天跑 3 场时（今天台账就是三组各 10 行），日报读不出"最新一轮发了什么"；
- 第 27 号：AI 契合度实测只有 65/75/85 三档，而合并分＝规则×0.4＋AI×0.6、过闸线 60 ⇒ 刻度比想象的粗。
"""
from __future__ import annotations

import importlib.util
import json
from datetime import date, datetime, timedelta
from pathlib import Path

from jobbot.reporter import fit_breakdown_from_flow, skip_breakdown_from_flow, write_daily_report
from jobbot.storage import Storage

ROOT = Path(__file__).resolve().parents[1]


def _流水(路径: Path, 行: list[dict]) -> None:
    """提供 _流水 辅助逻辑。

    Args:
        路径: 测试输入参数 路径。
        行: 测试输入参数 行。
    """
    路径.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in 行), encoding="utf-8")


def _拦句(天: str, 时分: str, 句: str, 平台: str = "boss") -> dict:
    """提供 _拦句 辅助逻辑。

    Args:
        天: 测试输入参数 天。
        时分: 测试输入参数 时分。
        句: 测试输入参数 句。
        平台: 测试输入参数 平台。
    """
    return {"stage": "score", "skipped": True, "time": f"{天}T{时分}+08:00",
            "reasons": [句, "技能命中 Java、Spring Boot（+40）"], "job_id": f"{天}{时分}"}


def test_window_split_beats_the_calendar_day(tmp_path):
    """跨零点那一场的核心断言：给时刻窗 ⇒ 昨天的 88 条不许混进今天那份。

    Args:
        tmp_path: pytest 提供的临时目录路径。
    """
    流水 = tmp_path / "verdicts.jsonl"
    昨 = (date.today() - timedelta(days=1)).isoformat()
    今 = date.today().isoformat()
    _流水(流水, [_拦句(昨, "23:58:11", "薪资上限 9K 低于可接受下限 12K ⇒ 硬拦，不投递") for _ in range(3)]
          + [_拦句(今, "00:12:03", "岗位正文命中排除词「应届」，主动跳过") for _ in range(2)]
          + [{"stage": "greeting", "source": "template", "time": f"{今}T00:20:03+08:00",
              "reasons": [], "job_id": "tpl-1"}])
    # 旧口径：只按自然日 ⇒ 今天那份数到 3 条（2 拦下 + 1 模板回退）
    计日, 说日 = skip_breakdown_from_flow(流水, date.today(), None)
    assert 计日["硬过滤"] == 2 and 计日["招呼语回退（模板不发送）"] == 1, 计日
    assert "自然日" in 说日 and "跨零点的场会被拆成两天" in 说日, 说日
    # 新口径一：**起场日那份**按时刻窗切 ⇒ 一整场都在里面，跨零点之后的尾巴不再被算到今天那份去
    起 = datetime.fromisoformat(f"{昨}T23:50:00+08:00")
    止 = datetime.fromisoformat(f"{今}T00:30:00+08:00")
    计窗, 说窗 = skip_breakdown_from_flow(流水, date.fromisoformat(昨), None, (起, 止))
    assert sum(计窗.values()) == 6, f"窗口＝这一场全程，6 条都该在：{计窗}"
    assert 计窗["薪资硬拦"] == 3 and 计窗["硬过滤"] == 2, 计窗
    assert "时刻窗" in 说窗 and "自然日" not in 说窗, 说窗
    assert 说日 != 说窗, "两种口径的说明串不许长一样（否则读的人分不清分的是哪一刀）"

    # 新口径二：**今天那份**（起场不在今天）不再重复列同一段，只说去哪看
    st = Storage(tmp_path / "空台账.sqlite3")
    wrote = __import__("jobbot.reporter", fromlist=["refresh_daily_reports"]).refresh_daily_reports(
        st, tmp_path / "reports", date.today(), 流水, (起, 止), date.fromisoformat(昨))
    文 = wrote[0][0].read_text(encoding="utf-8")
    assert "本场起场不在这天" in 文, [行 for 行 in 文.splitlines() if "分档" in 行]
    assert "薪资硬拦" not in 文, "同一段拦下被两天各算一遍 ⇒ 第 22 号反过来再犯一次"
    昨文 = __import__("jobbot.reporter", fromlist=["refresh_daily_reports"]).refresh_daily_reports(
        st, tmp_path / "reports", date.fromisoformat(昨), 流水, (起, 止), date.fromisoformat(昨))[0][0]
    昨字 = 昨文.read_text(encoding="utf-8")
    assert "薪资硬拦 3" in 昨字 and "时刻窗" in 昨字, [行 for 行 in 昨字.splitlines() if "分档" in 行]


def test_breakdown_says_when_the_clock_cannot_be_read(tmp_path):
    """时间读不动的行要**点名**，不许悄悄少算（缺数据与零事件不许同读数）。

    Args:
        tmp_path: pytest 提供的临时目录路径。
    """
    流水 = tmp_path / "v.jsonl"
    今 = date.today().isoformat()
    _流水(流水, [{"stage": "score", "skipped": True, "time": "这不是时间",
                 "reasons": ["薪资上限 9K 低于可接受下限 12K ⇒ 硬拦，不投递"], "job_id": "x"}])
    起 = datetime.fromisoformat(f"{今}T00:00:00+08:00")
    计, 说 = skip_breakdown_from_flow(流水, date.today(), None, (起, 起 + timedelta(hours=23)))
    assert 计 == {} and "读不动" in 说, (dict(计), 说)


def test_fit_histogram_is_a_measurement_not_a_gate(tmp_path):
    """第 27 号甲：只数档，不判红不拦投递；缺 `ai_fit` 键的旧行要念出来而不是算成 0。

    Args:
        tmp_path: pytest 提供的临时目录路径。
    """
    流水 = tmp_path / "v.jsonl"
    今 = date.today().isoformat()
    行 = [{"stage": "ai_score", "time": f"{今}T01:0{i}:00+08:00", "ai_fit": f, "job_id": f"j{i}"}
         for i, f in enumerate((75, 75, 65, 85))]
    行.append({"stage": "ai_score", "time": f"{今}T02:00:00+08:00", "job_id": "old"})  # 旧代没这键
    _流水(流水, 行)
    计, 说 = fit_breakdown_from_flow(流水, date.today())
    assert dict(计) == {75: 2, 65: 1, 85: 1}, 计
    assert "4 枚 ai_fit" in 说 and "另有 1 枚" in 说 and "没有 ai_fit 键" in 说, 说


def _种三场(tmp_cfg) -> Storage:
    """一天三场：R1 8 条、R2 2 条、R3 10 条（形状与今天台账的 `今日各 run` 一致）。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
    """
    from jobbot.models import Job
    st = Storage(tmp_cfg.storage.db)
    for 场, 条数 in (("run-1", 8), ("run-2", 2), ("run-3", 10)):
        for i in range(条数):
            job = Job(platform="boss", job_id=f"{场}-{i}", title="Java后端", company=f"公司{场}{i}",
                      salary="20-30K", location="大连")
            st.record_planned(job, 70 + i, "您好，我是孙文昆。", 场, area="大连·甘井子区")
            st.mark_sent("boss", job.job_id, "test:seed")
    return st


def test_daily_report_has_the_round_column_and_newest_first(tmp_cfg):
    """第 21 号那批"日报读起来分不清是哪一场"的修法：加轮次列，最新轮次排前。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
    """
    st = _种三场(tmp_cfg)
    路径, _ = write_daily_report(st, tmp_cfg.storage.reports_dir, date.today(), None)
    文 = 路径.read_text(encoding="utf-8")
    表头 = [行 for 行 in 文.splitlines() if 行.startswith("| 轮次")]
    assert 表头, f"表头没有轮次列：{[行 for 行 in 文.splitlines() if 行.startswith('|')][:2]}"
    说明 = [行 for 行 in 文.splitlines() if 行.startswith("- 投递轮次")]
    assert 说明 and "当天 3 场" in 说明[0] and "最新＝R3" in 说明[0], 说明
    行 = [行 for 行 in 文.splitlines() if 行.startswith("| R")]
    assert 行, "明细行一个都没有"
    assert 行[0].startswith("| R3 |"), f"最新轮次没排在最前：{行[0]}"
    次序 = [行.split("|")[1].strip() for 行 in 行]
    assert 次序 == sorted(次序, key=lambda s: -int(s[1:])), 次序
    assert "R?" not in 文, "轮次取不到时不许留个问号蒙过去"


def test_more_than_nine_rounds_sorts_numerically(tmp_cfg):
    """十场以上时：`R10` 按字符串会排到 `R2` 前面 ⇒ 序号必须按数值比（一天 10 场不是幻想场景）。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
    """
    import sqlite3

    from jobbot.models import Job
    st = Storage(tmp_cfg.storage.db)
    for 序 in range(1, 11):
        场 = f"run-{序:02d}"
        for i in range(2):
            job = Job(platform="boss", job_id=f"{场}-{i}", title="Java后端", company=f"公司{序}{i}",
                      salary="20-30K", location="大连")
            st.record_planned(job, 70, "您好，我是孙文昆。", 场, area="大连")
            st.mark_sent("boss", job.job_id, "test:seed")
    # 每一场的起点要分得开，否则"谁是最新一轮"由并列偶然决定，测不出数值排序那一格
    今 = date.today().isoformat()
    with sqlite3.connect(str(st.path)) as conn:
        for 序 in range(1, 11):
            分 = f"{今} {8 + 序:02d}:00:00"
            conn.execute("UPDATE applications SET sent_at=?, created_at=? WHERE run_id=?",
                         (分, 分, f"run-{序:02d}"))
        conn.commit()
    路径, _ = write_daily_report(st, tmp_cfg.storage.reports_dir, date.today(), None)
    次序 = [行.split("|")[1].strip()
            for 行 in 路径.read_text(encoding="utf-8").splitlines() if 行.startswith("| R")]
    assert 次序[:2] == ["R10", "R10"], f"第 10 场（最新）没排在最前：{次序[:4]}"
    assert len(set(次序)) == 10, f"轮次应有 10 档：{sorted(set(次序))}"
    assert 次序[-2:] == ["R1", "R1"], f"最早那一场应当垫底：{次序[-4:]}"


# ---- 看门狗第 23 号（乙）：帧只剩"完整"或"复制中断"两种状态 ----

def _看门狗():
    """提供 _看门狗 辅助逻辑。"""
    名 = "store_watch"
    路 = ROOT / "data" / "verify-20261104" / "store_watch.py"
    档 = importlib.util.spec_from_file_location(名, 路)
    模 = importlib.util.module_from_spec(档)
    档.loader.exec_module(模)
    return 模


def test_frame_manifest_is_written_before_the_copy(tmp_path):
    """旧顺序（mkdir→复制→最后写 manifest）会留下"没有 manifest 的帧"，prune 永不认它。

    夹具做法：把 `copy_one` 换成"复制第一枚就抛"的假版本 ⇒ 断在中间，看这一帧还认不认得出来。

    Args:
        tmp_path: pytest 提供的临时目录路径。
    """
    模 = _看门狗()
    源 = tmp_path / "store"
    源.mkdir()
    (源 / "000001.log").write_bytes(b"x" * 10)
    (源 / "000002.log").write_bytes(b"y" * 10)
    出 = tmp_path / "frames"
    出.mkdir()
    真 = 模.copy_one
    次 = []

    def 半路断(p, target):
        """提供 半路断 辅助逻辑。

        Args:
            p: 待处理的对象。
            target: 目标文件、目录或对象。
        """
        次.append(p.name)
        if len(次) > 1:
            raise RuntimeError("假装被 compaction 抢走")
        return 真(p, target)

    模.copy_one = 半路断
    try:
        帧 = 模.snapshot(源, 出, "测试：复制中途断")
    except RuntimeError as exc:
        帧 = 出 / sorted(d.name for d in 出.iterdir())[-1]
        print(f"（按预期半路断：{type(exc).__name__}）")
    finally:
        模.copy_one = 真
    壳 = 帧 / "SNAPSHOT.json"
    assert 壳.exists(), f"半截帧又没有 manifest 了 ⇒ 第 23 号那格没修：{sorted(p.name for p in 帧.iterdir())}"
    内 = json.loads(壳.read_text(encoding="utf-8"))
    assert 内.get("incomplete") is True, f"断在半路的帧必须带 incomplete 标记：{内}"


def test_prune_keeps_incomplete_frames_and_names_them(tmp_path):
    """prune 不许把 incomplete 的帧当普通旧帧删掉，也不许看不见它们。

    Args:
        tmp_path: pytest 提供的临时目录路径。
    """
    模 = _看门狗()
    出 = tmp_path / "frames"
    for i in range(3):
        d = 出 / f"2026111{i}-000000"
        d.mkdir(parents=True)
        (d / "SNAPSHOT.json").write_text(json.dumps(
            {"files": ["000001.log:10"], "incomplete": i == 0}, ensure_ascii=False), encoding="utf-8")
        (d / "000001.log").write_bytes(b"x")
    收 = 模.prune(出, 1, 0.0, 0.0)
    assert "20261110-000000" in 收["半截"], f"半截帧没被点名：{收}"
    assert "20261110-000000" not in 收["removed"], f"半截帧被当旧帧删了：{收['removed']}"
    assert (出 / "20261110-000000").exists(), "证据目录被剪掉了"


def test_notice_changes_suppresses_repeated_frame_warnings():
    """同一批半截帧与无壳帧只提示一次，集合变化或重新出现时再次提示。"""
    模 = _看门狗()
    已报 = {}
    收 = {"半截": ["20261127-173801"], "无壳": ["20261118-001817"]}

    assert 模.notice_changes(收, 已报) == {
        "半截": ("20261127-173801",), "无壳": ("20261118-001817",),
    }
    assert 模.notice_changes(收, 已报) == {}
    收["半截"] = ["20261127-173801", "20261127-173802"]
    assert 模.notice_changes(收, 已报) == {
        "半截": ("20261127-173801", "20261127-173802"),
    }
    assert 模.notice_changes({"半截": [], "无壳": []}, 已报) == {}
    assert 模.notice_changes(收, 已报) == {
        "半截": ("20261127-173801", "20261127-173802"),
        "无壳": ("20261118-001817",),
    }


# ---- start_jobbot 的三样时间 ----

def test_duration_reads_as_hours_minutes_seconds():
    """时长要念成「几小时几分钟几秒」；`0:02:00` 那种串在两小时的场里会被读错。"""
    档 = importlib.util.spec_from_file_location("sj", ROOT / "start_jobbot.py")
    模 = importlib.util.module_from_spec(档)
    档.loader.exec_module(模)
    assert 模.时长字样(3725) == "1 小时 2 分钟 5 秒", 模.时长字样(3725)
    assert 模.时长字样(0) == "0 小时 0 分钟 0 秒"
    assert 模.时长字样(-5) == "0 小时 0 分钟 0 秒", "负数不该念成 -0 小时"


def test_main_wrapper_logs_start_and_end_on_every_exit_path(tmp_path, monkeypatch, capsys):
    """5 条提前 return 的路（登录态缺失等）也必须留下结束时间与时长 ⇒ 计时放在 finally。

    Args:
        tmp_path: pytest 提供的临时目录路径。
        monkeypatch: pytest 提供的环境、属性和模块替换夹具。
        capsys: pytest 提供的标准输出与标准错误捕获夹具。
    """
    档 = importlib.util.spec_from_file_location("sj_time", ROOT / "start_jobbot.py")
    模 = importlib.util.module_from_spec(档)
    档.loader.exec_module(模)
    monkeypatch.setattr(模, "_login_cookie_present", lambda *args: False)
    import sys
    # 配置用仓库里那份真的：`main()` 第一关就是读配置与登录态，登录态被 monkeypatch 成 False ⇒ 提前 return，
    # 但 `[时间] 开始/结束` 那两行必须照样落下（这正是把计时放在 finally 的唯一理由）
    monkeypatch.setattr(sys, "argv", ["start_jobbot.py", "--config", str(ROOT / "config" / "config.yaml")])
    码 = 模.main()
    out = capsys.readouterr().out
    assert "[时间] 开始" in out and "[时间] 结束" in out and "运行时长" in out, out
    assert 码 != 0, "这条路径本该提前退出，正好用来验 finally"
