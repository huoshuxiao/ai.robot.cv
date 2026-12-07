"""日报的三件事：地区列取的是**真值**、多平台不互相覆盖、同一天重复刷不叠行。

这几格对应的都是"报告读起来像事实但来源不成立"那一类：
- 地区不许从评分兜底来（`job_from_payload` 没带 area 时兜「大连」是给评分用的，写进台账＝把北京记成大连）；
- 老库迁移补出来的空列要念成「未记地区」，不许折成任何城市名；
- 一天的日报文件名带日期，读的人默认它就是那天最新的事实 ⇒ 刷一份必须刷齐当天出现过的每个平台；
- `start_jobbot.py` 会被一天跑很多次 ⇒ 覆写要逐字节幂等，不许把行叠两遍。
"""
from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path

from jobbot.bridge import make_mark_sent
from jobbot.models import Job
from jobbot.reporter import refresh_daily_reports, write_daily_report
from jobbot.storage import Storage


def _job(job_id: str, company: str, area: str, platform: str = "boss") -> Job:
    """提供 _job 辅助逻辑。

    Args:
        job_id: 职位唯一标识。
        company: 公司名称。
        area: 地区或区域名称。
        platform: 招聘平台名称或平台句柄。
    """
    return Job(platform=platform, job_id=job_id, title="Java后端开发", company=company,
               salary="20-30K", location=area, url=f"https://www.zhipin.com/job_detail/{job_id}.html")


def _seed(tmp_cfg, rows: list[tuple[str, str, str]]) -> Storage:
    """rows = [(平台, 公司, 地区)]；写进去的就是当天台账，`地区=''` 表示扩展没传地区。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
        rows: 待写入或统计的台账记录。
    """
    storage = Storage(tmp_cfg.storage.db)
    for platform, company, area in rows:
        job = _job(f"{platform}-{company}", company, area or "大连", platform)
        # 只有显式传 area 才可能避开 `job.location` 的评分兜底——这一枚参数正是台账与评分的分界
        storage.record_planned(job, 88, f"您好，我是孙文昆，{company} 这岗方便聊聊吗？", "run-1", area=area)
        storage.mark_sent(platform, job.job_id, "test:seed")
    return storage


def test_daily_report_shows_area_and_platform_columns(tmp_cfg):
    """验证 daily report shows area and platform columns 的预期行为。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
    """
    _seed(tmp_cfg, [("boss", "大连某某科技", "大连·甘井子区·七贤岭"),
                    ("boss", "北京某某集团", "北京·朝阳区·望京")])
    path, _counts = write_daily_report(Storage(tmp_cfg.storage.db), tmp_cfg.storage.reports_dir,
                                       date.today(), "boss")
    text = path.read_text(encoding="utf-8")
    assert "| 平台 | 地区 | 状态 |" in text, f"表头没有地区/平台列：{text.splitlines()[9:12]}"
    assert "大连·甘井子区·七贤岭" in text and "北京·朝阳区·望京" in text
    assert "- 地区：" in text, "分地区小结没出来——多城投递时看不出各城几条"
    assert "大连 1" in text and "北京 1" in text, f"分地区小结没按城市分开：{text.splitlines()[3]}"


def test_mark_sent_stores_payload_area_not_the_scoring_default(tmp_cfg):
    """台账那格只认扩展真传上来的 `area`：`job_from_payload` 的「大连」兜底属于评分，不属于事实。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
    """
    没传 = {"job": {"id": "no-area-1", "title": "Java后端开发", "company": "上海某某信息"},
            "score": 72, "greeting": "您好，我是孙文昆。", "run": "run-x"}
    assert make_mark_sent(tmp_cfg, 没传, logger=None)["ok"] is True
    with closing(sqlite3.connect(str(tmp_cfg.storage.db))) as conn:
        got = conn.execute("SELECT area FROM applications WHERE job_id='no-area-1'").fetchone()[0]
    assert got == "", f"扩展没传地区时台账被兜底污染成 {got!r} ⇒ 日报会把上海岗念成大连"

    传了 = {"job": {"id": "with-area-2", "title": "Java后端开发", "company": "上海某某信息",
                   "area": "上海·浦东新区·张江"}, "score": 75, "greeting": "您好。", "run": "run-x"}
    assert make_mark_sent(tmp_cfg, 传了, logger=None)["ok"] is True
    with closing(sqlite3.connect(str(tmp_cfg.storage.db))) as conn:
        got2 = conn.execute("SELECT area FROM applications WHERE job_id='with-area-2'").fetchone()[0]
    assert got2 == "上海·浦东新区·张江"


def test_unrecorded_area_reads_as_third_state(tmp_path):
    """老库那 39 行迁移后 `area=''`：日报必须念「未记地区」，不许折成任何城市，也不许干脆没这列。

    Args:
        tmp_path: pytest 提供的临时目录路径。
    """
    db = tmp_path / "old.sqlite3"
    with closing(sqlite3.connect(str(db))) as conn:
        conn.execute("""
            CREATE TABLE applications (
                platform TEXT NOT NULL, job_id TEXT NOT NULL, title TEXT NOT NULL DEFAULT '',
                company TEXT NOT NULL DEFAULT '', salary TEXT NOT NULL DEFAULT '',
                url TEXT NOT NULL DEFAULT '', score INTEGER NOT NULL DEFAULT 0,
                greeting TEXT NOT NULL DEFAULT '', status TEXT NOT NULL,
                error TEXT NOT NULL DEFAULT '', run_id TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL, sent_at TEXT,
                PRIMARY KEY (platform, job_id))
        """)
        conn.execute(
            "INSERT INTO applications (platform, job_id, title, company, status, created_at,"
            " updated_at, sent_at) VALUES ('boss','old-1','Java开发','老公司','sent',"
            " '2026-11-11T09:00:00+08:00','2026-11-11T09:00:00+08:00','2026-11-11T09:00:00+08:00')")
        conn.commit()
    storage = Storage(db)  # 起一次就该把 area 补上
    with closing(sqlite3.connect(str(db))) as conn:
        列 = {r[1] for r in conn.execute("PRAGMA table_info(applications)")}
    assert "area" in 列, f"迁移没补列：{sorted(列)}"
    path, _ = write_daily_report(storage, tmp_path / "reports", date(2026, 11, 11), None)
    text = path.read_text(encoding="utf-8")
    assert "未记地区" in text and "大连" not in text, "空地区被折成了某个城市名"


def test_refresh_covers_every_platform_and_is_byte_identical_when_rerun(tmp_cfg):
    """一天的日报＝"全部"＋当天真出现过的每个平台；同一天再跑一次必须逐字节相同（一天多次一键脚本）。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
    """
    _seed(tmp_cfg, [("boss", "大连某某科技", "大连·甘井子区"),
                    ("liepin", "杭州某某网络", "杭州·滨江区")])
    wrote = refresh_daily_reports(Storage(tmp_cfg.storage.db), tmp_cfg.storage.reports_dir, date.today())
    assert len(wrote) == 3, f"应该三份（全部+boss+liepin），实得 {len(wrote)}"
    全部路径, 全部计数 = wrote[0]
    assert 全部路径.name.endswith("-all.md")
    文本 = 全部路径.read_text(encoding="utf-8")
    assert "当天出现过 2 个" in 文本 and "分平台：" in 文本, "多平台那格没说话"
    assert "| liepin |" in 文本 and "| boss |" in 文本
    名们 = sorted(p.name for p, _ in wrote)
    assert 名们 == sorted([f"jobbot-report-{date.today().isoformat()}-{s}.md"
                          for s in ("all", "boss", "liepin")])

    第一次 = {p: p.read_bytes() for p, _ in wrote}
    又跑 = refresh_daily_reports(Storage(tmp_cfg.storage.db), tmp_cfg.storage.reports_dir, date.today())
    assert {p for p, _ in 又跑} == set(第一次), "第二次跑多出了文件"
    for p, 字节 in 第一次.items():
        assert p.read_bytes() == 字节, f"同一天重复刷不幂等：{p.name}"
    行数 = 全部路径.read_text(encoding="utf-8").count("| 已投递 |")
    assert 行数 == 2, f"覆写把行叠成了 {行数} 行（应为 2 条台账）"


def test_start_jobbot_report_step_survives_a_bad_db(tmp_path, monkeypatch, capsys):
    """一键脚本收尾那步：库读不通只报一行并给出手动补的命令，绝不能把已经发完的外发腿判成失败。

    Args:
        tmp_path: pytest 提供的临时目录路径。
        monkeypatch: pytest 提供的环境、属性和模块替换夹具。
        capsys: pytest 提供的标准输出与标准错误捕获夹具。
    """
    import importlib.util
    import sys

    spec = importlib.util.spec_from_file_location(
        "start_jobbot", Path(__file__).resolve().parents[1] / "start_jobbot.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["start_jobbot"] = mod
    spec.loader.exec_module(mod)

    class 假cfg:
        class storage:  # noqa: N801
            # 指到一枚**不是 SQLite 的文件**上：`Storage()` 只会替 db 建父目录，
            # 所以"路径不存在"根本不会失败——真形状是这文件读不开（sqlite3.DatabaseError）
            db = tmp_path / "not-a-db"
            reports_dir = tmp_path / "reports"

    假cfg.storage.db.write_text("这不是 sqlite 库", encoding="utf-8")
    mod.refresh_report(假cfg)
    out = capsys.readouterr().out
    assert "[日报没刷成]" in out and "jobbot report" in out, out
    assert "[start] 日报刷新" not in out


def test_backfill_area_from_flow_fills_only_empties(tmp_cfg, capsys):
    """老行的地区只能由**流水里扩展传上来的原文**回推：只填空、不改已有值、空 area 不算证据。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
        capsys: pytest 提供的标准输出与标准错误捕获夹具。
    """
    from jobbot.cli import main

    storage = Storage(tmp_cfg.storage.db)
    for job_id, 存进去 in (("j-fill", ""), ("j-keep", "大连·沙河口区"), ("j-none", "")):
        job = Job(platform="boss", job_id=job_id, title="Java开发", company=f"公司{job_id}",
                  salary="20-30K", location="大连")
        storage.record_planned(job, 88, "您好，我是孙文昆。", "run-1", area=存进去)

    流水 = tmp_cfg.storage.verdicts
    流水.parent.mkdir(parents=True, exist_ok=True)
    流水.write_text("\n".join([
        '{"stage":"score","job_id":"j-fill","area":"北京·朝阳区·望京"}',
        '{"stage":"greeting","job_id":"j-none","area":""}',        # 空原文不许当证据
        '{"stage":"score","job_id":"j-orphan","area":"杭州·滨江区"}',  # 台账里没这条
        "不是 JSON 的一行",                                        # 读不动就跳过，不整批放弃
    ]), encoding="utf-8")

    code = main(["--config", str(tmp_cfg.path), "backfill-area"])
    captured = capsys.readouterr()
    assert code == 0, captured.err
    with closing(sqlite3.connect(str(tmp_cfg.storage.db))) as conn:
        got = dict(conn.execute("SELECT job_id, area FROM applications").fetchall())
    assert got["j-fill"] == "北京·朝阳区·望京", got
    assert got["j-keep"] == "大连·沙河口区", f"回推把已有值改了：{got}"
    assert got["j-none"] == "", f"流水里 area 是空串却被当成证据：{got}"
    assert "公司j-none" in captured.err, "填不上的那条没点名，会被折成『没问题』"
    assert "填上=1 行" in captured.out, captured.out

    code = main(["--config", str(tmp_cfg.path), "backfill-area"])
    out2 = capsys.readouterr().out
    assert code == 0 and "填上=0 行" in out2, out2   # 再跑一次＝没有可填的，幂等


def test_failed_leg_still_refreshes_the_report(tmp_cfg, capsys, monkeypatch):
    """跑场没收官（超时/报错）也要刷日报：`/mark_sent` 是**当场**落账的，
    没收官不等于没发出去 ⇒ 让日报停在上一场＝报出来的数比真发过的还少。退出码仍必须是 5。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
        capsys: pytest 提供的标准输出与标准错误捕获夹具。
        monkeypatch: pytest 提供的环境、属性和模块替换夹具。
    """
    import importlib.util
    import sys

    spec = importlib.util.spec_from_file_location(
        "start_jobbot3", Path(__file__).resolve().parents[1] / "start_jobbot.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["start_jobbot3"] = mod
    spec.loader.exec_module(mod)

    _seed(tmp_cfg, [("boss", "大连某某科技", "大连·甘井子区")])
    monkeypatch.setattr(mod, "_login_cookie_present", lambda *args: True)
    monkeypatch.setattr(mod, "find_profile_instances", lambda p: [])
    monkeypatch.setattr(mod, "start_bridge", lambda port, config_path="config/config.yaml": None)
    monkeypatch.setattr(mod, "start_watchdog", lambda: None)
    monkeypatch.setattr(mod, "launch_browser", lambda url, profile_dir: None)
    monkeypatch.setattr(
        mod, "build_plan_url", lambda cfg, name, run_id, limit=None, bridge_port=8765: "http://x"
    )
    monkeypatch.setattr(mod, "wait_run", lambda key, run_id, timeout: None)  # 模拟超时
    monkeypatch.setattr(sys, "argv", ["start_jobbot.py", "--config", str(tmp_cfg.path)])

    code = mod.main()
    out = capsys.readouterr().out
    assert code == 5, f"收官失败却把退出码洗成 {code}"
    assert "日报刷新（全部）" in out, out
    assert "已投递 1" in out, "刷的不是刚种下去那一条"
    今日 = tmp_cfg.storage.reports_dir / f"jobbot-report-{date.today().isoformat()}-all.md"
    assert 今日.exists() and "大连·甘井子区" in 今日.read_text(encoding="utf-8")


def test_start_jobbot_runs_enabled_platforms_in_parallel(monkeypatch, tmp_path, capsys):
    """验证 start jobbot runs enabled platforms in parallel 的预期行为。

    Args:
        monkeypatch: pytest 提供的环境、属性和模块替换夹具。
        tmp_path: pytest 提供的临时目录路径。
        capsys: pytest 提供的标准输出与标准错误捕获夹具。
    """
    from types import SimpleNamespace

    import start_jobbot

    platforms = {
        name: SimpleNamespace(
            name=name,
            enabled=True,
            user_data_dir=tmp_path / name,
            search_cities=(SimpleNamespace(name="北京", code="010"),),
            limit_per_run=4,
            selectors=None,
        )
        for name in ("boss", "zhaopin")
    }

    class FakeConfig:
        profile_path = tmp_path / "profile.yaml"

        def enabled_platforms(self):
            """实现测试替身的 enabled_platforms 方法。

            Args:
                self: 当前测试类实例。
            """
            return ["boss", "zhaopin"]

        def platform(self, name=None):
            """实现测试替身的 platform 方法。

            Args:
                self: 当前测试类实例。
                name: 对象名称或平台名称。
            """
            return platforms[name or "boss"]

    calls = []
    monkeypatch.setattr(start_jobbot, "load_config", lambda path: FakeConfig())
    monkeypatch.setattr(start_jobbot, "load_profile", lambda path: SimpleNamespace(name="测试使用者"))
    monkeypatch.setattr(start_jobbot, "sync_extension_profile", lambda cfg, profile: tmp_path / "profile.js")
    monkeypatch.setattr(start_jobbot, "_login_cookie_present", lambda *args: True)
    monkeypatch.setattr(start_jobbot, "start_bridge", lambda port, config_path: calls.append(("bridge", port)))

    def fake_parallel(cfg, names, args):
        """提供 fake_parallel 辅助逻辑。

        Args:
            cfg: 已加载的应用配置。
            names: 对象名称集合。
            args: 可变位置参数。
        """
        calls.append(("parallel", tuple(names), args.port))
        return [
            {"platform": name, "code": 0, "run_id": f"{name}-run", "wal": str(tmp_path / name / "state.log"),
             "plan": {"results": []}, "send": None}
            for name in names
        ]

    monkeypatch.setattr(start_jobbot, "run_platforms_parallel", fake_parallel)
    audit_calls = []

    def fake_audit(args, **kwargs):
        """提供 fake_audit 辅助逻辑。

        Args:
            args: 可变位置参数。
            **kwargs: 可变关键字参数。
        """
        audit_calls.append(args)
        return SimpleNamespace(returncode=0, stdout="")

    monkeypatch.setattr(
        start_jobbot.subprocess,
        "run",
        fake_audit,
    )
    monkeypatch.setattr(
        start_jobbot.sys,
        "argv",
        ["start_jobbot.py", "--config", "custom.yaml", "--port", "9876",
         "--no-watchdog", "--no-report", "--no-cleanup"],
    )

    assert start_jobbot.main() == 0
    assert calls[0] == ("bridge", 9876)
    assert calls[1] == ("parallel", ("boss", "zhaopin"), 9876)
    out = capsys.readouterr().out
    assert "多平台并行启动：boss,zhaopin" in out
    assert "审计 boss run=boss-run EXIT=0" in out
    assert "审计 zhaopin run=zhaopin-run EXIT=0" in out
    audit_wals = [args[args.index("--wal") + 1] for args in audit_calls]
    assert audit_wals == [str(tmp_path / "boss" / "state.log"),
                          str(tmp_path / "zhaopin" / "state.log")]


def test_selected_platform_names_supports_subset_and_rejects_disabled():
    """验证 selected platform names supports subset and rejects disabled 的预期行为。"""
    from types import SimpleNamespace

    import start_jobbot
    from jobbot.config import ConfigError

    cfg = SimpleNamespace(
        enabled_platforms=lambda: ["boss", "zhaopin"],
        platform=lambda name: SimpleNamespace(enabled=name != "51job"),
    )
    assert start_jobbot.selected_platform_names(cfg, None) == ["boss", "zhaopin"]
    assert start_jobbot.selected_platform_names(cfg, "zhaopin,boss") == ["zhaopin", "boss"]
    try:
        start_jobbot.selected_platform_names(cfg, "51job")
    except ConfigError:
        pass
    else:
        raise AssertionError("禁用平台未被拒绝")


def test_parallel_failure_is_not_hidden(monkeypatch, tmp_path, capsys):
    """验证 parallel failure is not hidden 的预期行为。

    Args:
        monkeypatch: pytest 提供的环境、属性和模块替换夹具。
        tmp_path: pytest 提供的临时目录路径。
        capsys: pytest 提供的标准输出与标准错误捕获夹具。
    """
    from types import SimpleNamespace

    import start_jobbot

    platforms = {
        name: SimpleNamespace(name=name, enabled=True, user_data_dir=tmp_path / name, selectors=None)
        for name in ("boss", "zhaopin")
    }
    cfg = SimpleNamespace(enabled_platforms=lambda: ["boss", "zhaopin"],
                          platform=lambda name=None: platforms[name or "boss"],
                          profile_path=tmp_path / "profile.yaml")
    monkeypatch.setattr(start_jobbot, "load_config", lambda path: cfg)
    monkeypatch.setattr(start_jobbot, "load_profile", lambda path: SimpleNamespace(name="测试使用者"))
    monkeypatch.setattr(start_jobbot, "sync_extension_profile", lambda cfg, profile: tmp_path / "profile.js")
    monkeypatch.setattr(start_jobbot, "_login_cookie_present", lambda *args: True)
    monkeypatch.setattr(start_jobbot, "start_bridge", lambda *args: None)
    monkeypatch.setattr(
        start_jobbot, "run_platforms_parallel",
        lambda cfg, names, args: [
            {"platform": "boss", "code": 0, "run_id": "boss-run", "wal": "boss.log",
             "plan": {"results": []}, "send": None},
            {"platform": "zhaopin", "code": 5, "error": "auto_plan 超时"},
        ],
    )
    reports = []
    monkeypatch.setattr(start_jobbot, "refresh_report", lambda *args: reports.append(args))
    monkeypatch.setattr(
        start_jobbot.sys, "argv",
        ["start_jobbot.py", "--config", "custom.yaml", "--no-watchdog", "--no-cleanup"],
    )
    assert start_jobbot.main() == 5
    assert reports
    assert "[失败] zhaopin：auto_plan 超时" in capsys.readouterr().out


def test_platform_worker_uses_its_own_profile_storage(monkeypatch, tmp_path):
    """验证 platform worker uses its own profile storage 的预期行为。

    Args:
        monkeypatch: pytest 提供的环境、属性和模块替换夹具。
        tmp_path: pytest 提供的临时目录路径。
    """
    from types import SimpleNamespace

    import start_jobbot

    profile = tmp_path / "zhaopin"
    platform = SimpleNamespace(
        name="zhaopin", enabled=True, user_data_dir=profile,
        search_cities=(SimpleNamespace(name="大连", code="大连"),), limit_per_run=10,
        selectors=None,
    )
    cfg = SimpleNamespace(platform=lambda name=None: platform)
    calls = []
    monkeypatch.setattr(start_jobbot, "load_config", lambda path: cfg)
    monkeypatch.setattr(start_jobbot, "_login_cookie_present", lambda *args: True)
    monkeypatch.setattr(start_jobbot, "close_profile_browser", lambda p: calls.append(("close", p)))
    monkeypatch.setattr(start_jobbot, "open_plan_browser", lambda url, p: calls.append(("open", p)))
    monkeypatch.setattr(
        start_jobbot, "use_extension_storage",
        lambda p: (calls.append(("storage", p)), setattr(start_jobbot.ar, "WAL", p / "state.log")),
    )
    monkeypatch.setattr(
        start_jobbot, "build_plan_url",
        lambda cfg, name, run_id, limit=None, bridge_port=8765: calls.append(
            ("url", name, bridge_port)
        ) or "http://x",
    )
    monkeypatch.setattr(
        start_jobbot, "wait_run",
        lambda key, run_id, timeout: {"active": False, "results": []},
    )

    result = start_jobbot.run_platform_worker("custom.yaml", "zhaopin", False, None, 8765, 10)
    assert result["code"] == 0 and result["platform"] == "zhaopin"
    assert result["wal"] == str(profile / "state.log")
    assert ("storage", profile) in calls and ("open", profile) in calls
    assert ("url", "zhaopin", 8765) in calls


def test_wait_run_ignores_stale_error_after_reload(monkeypatch):
    """验证 wait run ignores stale error after reload 的预期行为。

    Args:
        monkeypatch: pytest 提供的环境、属性和模块替换夹具。
    """
    import start_jobbot

    states = iter([
        ({"run": "r1", "active": False, "error": "wake", "updated_at": "old"}, "", True),
        ({"run": "r1", "active": True, "error": "", "updated_at": "new-active"}, "", True),
        ({"run": "r1", "active": False, "error": "", "updated_at": "new-done"}, "", True),
    ])
    monkeypatch.setattr(start_jobbot.ar, "read_state", lambda *args, **kwargs: next(states))
    monkeypatch.setattr(start_jobbot.time, "sleep", lambda seconds: None)
    got = start_jobbot.wait_run("jobbotAutoState", "r1", 10, after="old")
    assert got["updated_at"] == "new-done"


def test_wait_run_fails_fast_when_heartbeat_stops(monkeypatch, capsys):
    """扩展静默卡死时立即失败收腿，让主任务继续刷报告。

    Args:
        monkeypatch: pytest 提供的环境、属性和模块替换夹具。
        capsys: pytest 提供的标准输出与标准错误捕获夹具。
    """
    from datetime import datetime, timedelta, timezone

    import start_jobbot

    old = (datetime.now(timezone.utc) - timedelta(seconds=901)).isoformat()
    monkeypatch.setattr(
        start_jobbot.ar,
        "read_state",
        lambda *args, **kwargs: ({"run": "r1", "active": True, "updated_at": old}, "", True),
    )
    monkeypatch.setattr(start_jobbot.time, "sleep", lambda seconds: None)

    got = start_jobbot.wait_run("jobbotAutoSendState", "r1", 10)

    assert got["stalled"] is True
    assert got["active"] is False
    assert "心跳停止超过 900 秒" in got["error"]
    assert "[卡死收腿]" in capsys.readouterr().out


def test_use_extension_storage_selects_current_profile(tmp_path):
    """验证 use extension storage selects current profile 的预期行为。

    Args:
        tmp_path: pytest 提供的临时目录路径。
    """
    import start_jobbot

    log = tmp_path / "Default" / "Local Extension Settings" / "extension-id" / "000003.log"
    log.parent.mkdir(parents=True)
    log.write_bytes(b"state")
    start_jobbot.use_extension_storage(tmp_path)
    assert start_jobbot.ar.WAL == log


def test_open_plan_browser_never_opens_blank_tab(monkeypatch, tmp_path):
    """验证 open plan browser never opens blank tab 的预期行为。

    Args:
        monkeypatch: pytest 提供的环境、属性和模块替换夹具。
        tmp_path: pytest 提供的临时目录路径。
    """
    import start_jobbot

    calls = []
    monkeypatch.setattr(start_jobbot, "launch_browser", lambda url, profile: calls.append((url, profile)))
    monkeypatch.setattr(start_jobbot.time, "sleep", lambda _seconds: None)
    start_jobbot.open_plan_browser("https://example.test/search", tmp_path)
    assert calls == [("https://example.test/search", tmp_path)]


def test_stop_owned_processes_terminates_and_waits(monkeypatch):
    """验证 stop owned processes terminates and waits 的预期行为。

    Args:
        monkeypatch: pytest 提供的环境、属性和模块替换夹具。
    """
    import start_jobbot

    class FakeProcess:
        def __init__(self):
            """初始化测试替身或辅助对象。

            Args:
                self: 当前测试类实例。
            """
            self.terminated = False
            self.killed = False
            self.waited = False

        def poll(self):
            """实现测试替身的 poll 方法。

            Args:
                self: 当前测试类实例。
            """
            return None

        def terminate(self):
            """实现测试替身的 terminate 方法。

            Args:
                self: 当前测试类实例。
            """
            self.terminated = True

        def wait(self, timeout):
            """实现测试替身的 wait 方法。

            Args:
                self: 当前测试类实例。
                timeout: 请求或等待的超时秒数。
            """
            self.waited = True

    proc = FakeProcess()
    monkeypatch.setattr(start_jobbot, "_OWNED_PROCESSES", [proc])
    start_jobbot.stop_owned_processes()
    assert proc.terminated and proc.waited and not proc.killed


def test_stop_owned_processes_kills_after_timeout(monkeypatch):
    """验证 stop owned processes kills after timeout 的预期行为。

    Args:
        monkeypatch: pytest 提供的环境、属性和模块替换夹具。
    """
    import subprocess

    import start_jobbot

    class FakeProcess:
        def __init__(self):
            """初始化测试替身或辅助对象。

            Args:
                self: 当前测试类实例。
            """
            self.terminated = False
            self.killed = False
            self.waits = 0

        def poll(self):
            """实现测试替身的 poll 方法。

            Args:
                self: 当前测试类实例。
            """
            return None

        def terminate(self):
            """实现测试替身的 terminate 方法。

            Args:
                self: 当前测试类实例。
            """
            self.terminated = True

        def wait(self, timeout):
            """实现测试替身的 wait 方法。

            Args:
                self: 当前测试类实例。
                timeout: 请求或等待的超时秒数。
            """
            self.waits += 1
            if self.waits == 1:
                raise subprocess.TimeoutExpired("fake", timeout)

        def kill(self):
            """实现测试替身的 kill 方法。

            Args:
                self: 当前测试类实例。
            """
            self.killed = True

    proc = FakeProcess()
    monkeypatch.setattr(start_jobbot, "_OWNED_PROCESSES", [proc])
    start_jobbot.stop_owned_processes()
    assert proc.terminated and proc.killed and proc.waits == 2


def test_main_stops_owned_processes_on_return(monkeypatch):
    """验证 main stops owned processes on return 的预期行为。

    Args:
        monkeypatch: pytest 提供的环境、属性和模块替换夹具。
    """
    import start_jobbot

    class FakeProcess:
        terminated = False

        def poll(self):
            """实现测试替身的 poll 方法。

            Args:
                self: 当前测试类实例。
            """
            return None

        def terminate(self):
            """实现测试替身的 terminate 方法。

            Args:
                self: 当前测试类实例。
            """
            self.terminated = True

        def wait(self, timeout):
            """实现测试替身的 wait 方法。

            Args:
                self: 当前测试类实例。
                timeout: 请求或等待的超时秒数。
            """
            return 0

    proc = FakeProcess()
    monkeypatch.setattr(start_jobbot, "_OWNED_PROCESSES", [proc])
    monkeypatch.setattr(start_jobbot, "_main", lambda: 5)
    assert start_jobbot.main() == 5
    assert proc.terminated


def test_start_bridge_passes_custom_config(monkeypatch, tmp_path):
    """验证 start bridge passes custom config 的预期行为。

    Args:
        monkeypatch: pytest 提供的环境、属性和模块替换夹具。
        tmp_path: pytest 提供的临时目录路径。
    """
    import start_jobbot

    calls = []
    health = iter((False, True))
    monkeypatch.setattr(start_jobbot, "bridge_health", lambda port: next(health))
    monkeypatch.setattr(start_jobbot, "LOGS", tmp_path)
    monkeypatch.setattr(start_jobbot.time, "strftime", lambda fmt: "stamp")

    def fake_popen(args, **kwargs):
        """提供 fake_popen 辅助逻辑。

        Args:
            args: 可变位置参数。
            **kwargs: 可变关键字参数。
        """
        calls.append((args, kwargs))
        return object()

    monkeypatch.setattr(start_jobbot.subprocess, "Popen", fake_popen)
    start_jobbot.start_bridge(8765, "custom-config.yaml")

    args, kwargs = calls[0]
    assert args[:5] == [start_jobbot.PY, "-u", "-m", "jobbot", "--config"]
    assert args[5:8] == ["custom-config.yaml", "bridge", "--port"]
    assert args[8] == "8765"
    assert kwargs["cwd"] == str(start_jobbot.ROOT)
    assert (tmp_path / "bridge-start-stamp.log").exists()


def test_start_watchdog_reuses_process_used_by_other_runner(monkeypatch, tmp_path):
    """验证 start watchdog reuses process used by other runner 的预期行为。

    Args:
        monkeypatch: pytest 提供的环境、属性和模块替换夹具。
        tmp_path: pytest 提供的临时目录路径。
    """
    import start_jobbot

    def forbidden(*args, **kwargs):
        """提供 forbidden 辅助逻辑。

        Args:
            *args: 可变位置参数。
            **kwargs: 可变关键字参数。
        """
        raise AssertionError("不该操作并发看门狗")

    monkeypatch.setattr(start_jobbot, "watchdog_pids", lambda: [111])
    monkeypatch.setattr(start_jobbot, "other_runner_pids", lambda: [222])
    monkeypatch.setattr(start_jobbot, "stop_stale_watchdogs", forbidden)
    monkeypatch.setattr(start_jobbot.subprocess, "Popen", forbidden)
    assert start_jobbot.start_watchdog() is None


def test_start_watchdog_cleans_stale_process_without_other_runner(monkeypatch, tmp_path):
    """验证 start watchdog cleans stale process without other runner 的预期行为。

    Args:
        monkeypatch: pytest 提供的环境、属性和模块替换夹具。
        tmp_path: pytest 提供的临时目录路径。
    """
    import start_jobbot

    calls = []
    proc = object()
    monkeypatch.setattr(start_jobbot, "watchdog_pids", lambda: [111])
    monkeypatch.setattr(start_jobbot, "other_runner_pids", lambda: [])
    monkeypatch.setattr(start_jobbot, "stop_stale_watchdogs", lambda: calls.append("stop"))
    monkeypatch.setattr(start_jobbot, "LOGS", tmp_path)
    monkeypatch.setattr(start_jobbot, "_OWNED_PROCESSES", [])
    monkeypatch.setattr(start_jobbot.time, "strftime", lambda fmt: "stamp")
    monkeypatch.setattr(start_jobbot.subprocess, "Popen", lambda *args, **kwargs: proc)
    assert start_jobbot.start_watchdog() is proc
    assert calls == ["stop"]


def test_start_watchdog_writes_log_under_logs(monkeypatch, tmp_path):
    """验证 start watchdog writes log under logs 的预期行为。

    Args:
        monkeypatch: pytest 提供的环境、属性和模块替换夹具。
        tmp_path: pytest 提供的临时目录路径。
    """
    import start_jobbot

    proc = object()
    monkeypatch.setattr(start_jobbot, "watchdog_running", lambda: False)
    monkeypatch.setattr(start_jobbot, "watchdog_pids", lambda: [])
    monkeypatch.setattr(start_jobbot, "other_runner_pids", lambda: [])
    monkeypatch.setattr(start_jobbot, "LOGS", tmp_path)
    monkeypatch.setattr(start_jobbot, "_OWNED_PROCESSES", [])
    monkeypatch.setattr(start_jobbot.time, "strftime", lambda fmt: "stamp")
    monkeypatch.setattr(start_jobbot.subprocess, "Popen", lambda *args, **kwargs: proc)
    assert start_jobbot.start_watchdog() is proc
    assert (tmp_path / "store-watch-start-stamp.log").exists()
    assert start_jobbot._OWNED_PROCESSES == [proc]


def test_start_jobbot_report_step_prints_each_file(tmp_cfg, capsys):
    """验证 start jobbot report step prints each file 的预期行为。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
        capsys: pytest 提供的标准输出与标准错误捕获夹具。
    """
    import importlib.util
    import sys

    spec = importlib.util.spec_from_file_location(
        "start_jobbot2", Path(__file__).resolve().parents[1] / "start_jobbot.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["start_jobbot2"] = mod
    spec.loader.exec_module(mod)

    _seed(tmp_cfg, [("boss", "大连某某科技", "大连·甘井子区")])
    mod.refresh_report(tmp_cfg)
    out = capsys.readouterr().out
    assert "日报刷新（全部）" in out and "日报刷新（boss）" in out, out
    assert "已投递 1" in out


def _shift_to_yesterday(tmp_cfg) -> date:
    """把刚种下的那条台账整体挪到**昨天**（跨零点那场的真形状：行属于昨天，收尾时刻是今天）。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
    """
    from datetime import timedelta

    昨天 = date.today() - timedelta(days=1)
    with closing(sqlite3.connect(str(tmp_cfg.storage.db))) as conn:
        conn.execute("UPDATE applications SET created_at=?, sent_at=?, updated_at=?",
                     (f"{昨天} 23:58:11",) * 3)
        conn.commit()
    return 昨天


def _load_start_jobbot(别名: str):
    """提供 _load_start_jobbot 辅助逻辑。

    Args:
        别名: 测试输入参数 别名。
    """
    import importlib.util
    import sys

    spec = importlib.util.spec_from_file_location(
        别名, Path(__file__).resolve().parents[1] / "start_jobbot.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[别名] = mod
    spec.loader.exec_module(mod)
    return mod


def test_refresh_report_covers_the_day_the_run_started(tmp_cfg, capsys):
    """11-18 00:13 实测到的那格：跑了一夜的场在 00:13 收腿，日报只刷 `date.today()` ⇒
    今天落一份「当天无记录」空壳，昨天那份还停在上午 10:50——夜里筛中/发出去的岗一条都不在里面。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
        capsys: pytest 提供的标准输出与标准错误捕获夹具。
    """
    mod = _load_start_jobbot("start_jobbot_cross")
    _seed(tmp_cfg, [("boss", "大连某某科技", "大连·甘井子区")])
    昨天 = _shift_to_yesterday(tmp_cfg)

    mod.refresh_report(tmp_cfg, 昨天)
    out = capsys.readouterr().out
    昨日份 = tmp_cfg.storage.reports_dir / f"jobbot-report-{昨天}-all.md"
    今日份 = tmp_cfg.storage.reports_dir / f"jobbot-report-{date.today()}-all.md"
    assert 昨日份.exists(), "起场日那份没刷 ⇒ 跨零点的台账停在上一场的旧内容"
    assert "大连·甘井子区" in 昨日份.read_text(encoding="utf-8"), "昨天那条岗没进昨天那份日报"
    assert 今日份.exists(), "今天那份也要有（收腿时刻在今天，读的人按今天找）"
    assert "当天无记录" in 今日份.read_text(encoding="utf-8")
    assert f"jobbot-report-{昨天}-all.md" in out and f"jobbot-report-{date.today()}-all.md" in out, \
        f"收尾那几行只报了两天里的一天：{out}"


def test_refresh_report_without_start_day_only_refreshes_today(tmp_cfg, capsys):
    """负对照：不传起场日＝只刷今天（证明上面那格是那个参数在起作用，不是恒刷两天）。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
        capsys: pytest 提供的标准输出与标准错误捕获夹具。
    """
    mod = _load_start_jobbot("start_jobbot_neg")
    _seed(tmp_cfg, [("boss", "大连某某科技", "大连·甘井子区")])
    昨天 = _shift_to_yesterday(tmp_cfg)

    mod.refresh_report(tmp_cfg)
    capsys.readouterr()
    assert not (tmp_cfg.storage.reports_dir / f"jobbot-report-{昨天}-all.md").exists(), \
        "没传起场日也去刷昨天 ⇒ 前一格的红就不是那个参数造成的（尺子恒真）"
    assert (tmp_cfg.storage.reports_dir / f"jobbot-report-{date.today()}-all.md").exists()


# ---- 丁（11-18 点档）：日报要能回答"今天为什么只发了 N 条"（第 9 号）----

# 句子全部逐字取自 11-17 那场 `data/verdicts.jsonl` 的真读数（不手写行形：编出来的原因串
# 会与生产不同形，尺子就会绿着瞎——11-06 那条规矩）。
今晚真句 = [
    ("薪资上限 14K 低于可接受下限 25K（期望 13-26K） ⇒ 硬拦，不投递", "薪资硬拦"),
    ("薪资上限 11K 低于可接受下限 12K（期望 13-26K） ⇒ 硬拦，不投递", "薪资硬拦"),
    ("岗位正文命中排除词「应届」，主动跳过", "硬过滤"),
    ("岗位要求「统招」，候选人为非全日制且无学位证（劣势：学历） ⇒ 硬拦，不投递", "学历硬拦"),
    ("岗位带「短期」类型标记，不在 job_types 白名单（全职），主动跳过", "岗位类型/外语"),
    ("岗位要求「日语流利」，候选人外语仅可读写（劣势：外语） ⇒ 硬拦，不投递", "岗位类型/外语"),
    ("AI 生成失败", "招呼语回退（模板不发送）"),
    ("规则分 46 未拿到通过判定", "低分/其他"),          # 兜底必须还活着，不许所有句子都有桶
    ("7 日内已投递过，跳过", "已在台账"),                # 老桶优先级不许被新桶抢走
]


def test_skip_category_buckets_real_reasons():
    """11-18 现读：那场 98 条拦下里 **87 条**挤在兜底桶；新四档必须各接到自己的句子。"""
    from jobbot.reporter import _skip_category

    for 句, 期望 in 今晚真句:
        assert _skip_category(句) == 期望, f"{句[:26]}… 归到了 {_skip_category(句)}，应为 {期望}"


def _写流水(路径, 天, 平台句=None):
    """提供 _写流水 辅助逻辑。

    Args:
        路径: 测试输入参数 路径。
        天: 测试输入参数 天。
        平台句: 测试输入参数 平台句。
    """
    import json

    rows = []
    for 句, _ in (平台句 or 今晚真句):
        rows.append({"stage": "score", "skipped": True, "time": f"{天}T23:01:02+08:00",
                     "reasons": [句, "技能命中 Java、Spring Boot（+40）"], "job_id": 句[:6]})
    # 加分句故意跟在拦下句后面：挑句子的 `_blocking_reason` 必须挑**拦下那句**，不是拼整段
    rows.append({"stage": "greeting", "source": "template", "time": f"{天}T23:05:02+08:00",
                 "reasons": [], "job_id": "tpl-1"})
    rows.append({"stage": "score", "skipped": True, "time": "2026-01-01T23:01:02+08:00",  # 别的日子
                 "reasons": ["薪资上限 9K 低于可接受下限 12K（期望 13-26K） ⇒ 硬拦，不投递"], "job_id": "old"})
    路径.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")


def test_flow_breakdown_counts_day_and_states_source(tmp_path):
    """验证 flow breakdown counts day and states source 的预期行为。

    Args:
        tmp_path: pytest 提供的临时目录路径。
    """
    from datetime import date as D

    from jobbot.reporter import skip_breakdown_from_flow

    流水 = tmp_path / "verdicts.jsonl"
    天 = D.today().isoformat()
    _写流水(流水, 天)
    计, 说 = skip_breakdown_from_flow(流水, D.today())
    assert 计["薪资硬拦"] == 2, 计
    assert 计["硬过滤"] == 1 and 计["学历硬拦"] == 1, 计
    assert 计["岗位类型/外语"] == 2, 计
    assert 计["招呼语回退（模板不发送）"] == 2, f"模板条＝1（greeting 行）＋1（'AI 生成失败' 那句）：{计}"
    assert 计["低分/其他"] == 1 and 计["已在台账"] == 1, 计
    assert "别的日子" not in str(计) and sum(计.values()) == 10, f"跨日行漏进来了：{dict(计)}"
    assert "取自流水 10 条" in 说, 说


def test_flow_breakdown_says_it_cannot_judge(tmp_path):
    """流水不在＝「判不了」，不许折成"今天没拦下任何东西"（11-06 那类假绿：缺数据与零事件同读数）。

    Args:
        tmp_path: pytest 提供的临时目录路径。
    """
    from datetime import date as D

    from jobbot.reporter import skip_breakdown_from_flow

    计, 说 = skip_breakdown_from_flow(tmp_path / "没这个文件.jsonl", D.today())
    assert 计 == {} and "判不了" in 说, (dict(计), 说)


def _跨零点流水(tmp_path):
    """造一场真的跨过零点的流水：窗内 2 条（昨天 23:58 ＋今天 00:05），窗外昨天还有 2 条（上一场）。

    句子逐字取自生产流水的形状（见 `今晚真句` 那条规矩），日期用 `date.today()` 推出来 ⇒ 不会过期。

    Args:
        tmp_path: pytest 提供的临时目录路径。
    """
    import json
    from datetime import date, datetime, timedelta

    今 = date.today()
    昨 = 今 - timedelta(days=1)

    def 串(d, t):
        """提供 串 辅助逻辑。

        Args:
            d: 待处理的数据对象。
            t: 待处理的对象。
        """
        return f"{d.isoformat()}T{t}+08:00"
    行们 = [
        {"stage": "score", "skipped": True, "time": 串(昨, "23:58:11"), "job_id": "a1",
         "reasons": ["薪资上限 9K 低于可接受下限 12K（期望 13-26K） ⇒ 硬拦，不投递"]},
        {"stage": "score", "skipped": True, "time": 串(今, "00:05:02"), "job_id": "a2",
         "reasons": ["岗位要求「统招」，候选人为非全日制且无学位证（劣势：学历） ⇒ 硬拦，不投递"]},
        {"stage": "score", "skipped": True, "time": 串(昨, "20:01:00"), "job_id": "a3",
         "reasons": ["岗位正文命中排除词「应届」，主动跳过"]},
        {"stage": "score", "skipped": True, "time": 串(昨, "21:00:00"), "job_id": "a4",
         "reasons": ["7 日内已投递过，跳过"]},
    ]
    流 = tmp_path / "cross.jsonl"
    流.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in 行们), encoding="utf-8")
    窗 = (datetime.fromisoformat(串(昨, "23:30:00")), datetime.fromisoformat(串(今, "00:30:00")))
    return 流, 窗, 昨, 今


def test_flow_breakdown_window_is_not_day_scoped(tmp_path):
    """第 22 号（乙）：同一枚时刻窗，**问哪一天都拿到同一个总数**——旧口径按自然日切，
    11-17 22:43→11-18 00:27 那一场被拆成 88｜60，今天那份里 44.8% 其实是昨天那场。

    Args:
        tmp_path: pytest 提供的临时目录路径。
    """
    from datetime import datetime

    from jobbot.reporter import skip_breakdown_from_flow

    流, 窗, 昨, 今 = _跨零点流水(tmp_path)
    计昨, 说昨 = skip_breakdown_from_flow(流, 昨, window=窗)
    计今, 说今 = skip_breakdown_from_flow(流, 今, window=窗)
    assert sum(计昨.values()) == sum(计今.values()) == 2, (dict(计昨), dict(计今))
    assert 说昨 == 说今, (说昨, 说今)
    assert "时刻窗" in 说今 and "跨零点不再拆两天" in 说今, 说今

    自然, 说自然 = skip_breakdown_from_flow(流, 昨)
    assert sum(自然.values()) == 3, f"没给 window 时仍按自然日切，昨天那段该是 3 条：{dict(自然)}"
    assert "时刻窗" not in 说自然, "两种口径不许长得一样"

    # 负对照（前提真翻得动）：把窗缩到今天那一段 ⇒ 必须只数出 1 条，
    # 否则"窗"可能只是形参，切分根本没生效（11-06「先量这条取证路有没有分辨力」）。
    窄 = (datetime.fromisoformat(f"{今.isoformat()}T00:00:00+08:00"), 窗[1])
    计窄, 说窄 = skip_breakdown_from_flow(流, 昨, window=窄)
    assert sum(计窄.values()) == 1 and 计窄.get("学历硬拦") == 1, dict(计窄)
    assert 说窄 != 说今, (说窄, 说今)


def test_offday_report_points_instead_of_double_counting(tmp_cfg, tmp_path):
    """跨零点收尾的另一半：非起场日那份**只指路**——同一段拦下不许在两天的日报里各数一遍，
    也不许干脆没有（那会变回"当天无记录"空壳）。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
        tmp_path: pytest 提供的临时目录路径。
    """
    from jobbot.reporter import write_daily_report

    流, 窗, 昨, 今 = _跨零点流水(tmp_path)
    存 = Storage(tmp_cfg.storage.db)
    起场份, _ = write_daily_report(存, tmp_cfg.storage.reports_dir, 昨, None, 流, 窗, offday=False)
    别日份, _ = write_daily_report(存, tmp_cfg.storage.reports_dir, 今, None, 流, 窗, offday=True)
    文起 = 起场份.read_text(encoding="utf-8")
    文别 = 别日份.read_text(encoding="utf-8")
    assert "拦下原因分档（取自流水 2 条" in 文起, 文起[:400]
    assert "薪资硬拦 1" in 文起 and "学历硬拦 1" in 文起, "窗内那两条必须都进起场日那份"
    assert "本场起场不在这天" in 文别, 文别[:400]
    assert "取自流水" not in 文别, "非起场日那份不许把同一段数字再列一遍"
    assert "薪资硬拦" not in 文别.split("## 明细")[0], "分档数字漏进了非起场日那份的表头段"
    assert "- AI 契合度档位（取自流水" not in 文别, "指路那行说了两件事都在起场日 ⇒ 档位数字不许在这份里重算"


def test_轮次序_numbers_by_first_seen_and_report_sorts_numerically(tmp_cfg):
    """日报「投递轮次」这一列（11-18 用户点的那两案里改动量小的那案）。

    三件事各挡一种说谎：
    ① 编号按**每一场最早时刻**排 ⇒ 第 3 场是 R3，不是按公司名/插入顺序猜；
    ② `R10` 不许排到 `R2` 前面（字典序会把 R2 当最新 ⇒ 一天跑 10 场以上就读错）；
    ③ 没有 `run_id` 的行不许被折进任何一场 ⇒ 只能落 `R?`，那是"没记到"而不是"没发生"。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
    """
    from datetime import date as D

    from jobbot.reporter import _轮次序, write_daily_report

    # 不用 `_seed`：它自己就带一条 `run-1`（时刻＝现在）⇒ 会被编成 R12 抢走"最新"，第一版就是这么错的
    存 = Storage(tmp_cfg.storage.db)
    今天 = D.today().isoformat()
    for i in range(1, 12):
        job = _job(f"j{i:02d}", f"轮测公司{i:02d}", "大连·甘井子区")
        存.record_planned(job, 80, f"您好，我是孙文昆，第{i}场这岗方便聊聊吗？", f"run-{i:02d}",
                          area="大连·甘井子区")
        存.mark_sent("boss", job.job_id, "test:轮次")
    # 第 12 枚故意不带 run_id：老库/手工补账那类行，只能念成"没记到"
    job = _job("j99", "无轮次公司", "大连·甘井子区")
    存.record_planned(job, 80, "您好，这条没有 run_id", "", area="大连·甘井子区")
    存.mark_sent("boss", job.job_id, "test:无轮次")

    # 时刻要**在 Storage 写完之后再改**：先开第二枚连接写 UPDATE 会带着隐式事务不放，
    # 上面的 record_planned 就撞 `database is locked`（第一版就是这么死的，看着像生产锁问题，其实是夹具顺序）。
    with closing(sqlite3.connect(str(tmp_cfg.storage.db), timeout=30)) as conn:
        for i in range(1, 12):
            刻 = f"{今天} {i:02d}:10:00"
            conn.execute("UPDATE applications SET sent_at=?, created_at=?, updated_at=? WHERE run_id=?",
                         (刻, 刻, 刻, f"run-{i:02d}"))
        conn.commit()

    行们 = 存.list_for_date(D.today(), None)
    序 = _轮次序(行们)
    assert 序["run-01"] == "R1" and 序["run-11"] == "R11", 序
    assert "" not in 序, "空 run_id 不该被编进任何一场"

    份, _ = write_daily_report(存, tmp_cfg.storage.reports_dir, D.today())
    文 = 份.read_text(encoding="utf-8")
    头 = 文.splitlines()
    assert "最新＝R11" in " ".join(头), "11 场里最新那场没被认成 R11"
    体 = [行 for 行 in 文.splitlines() if 行.startswith("| R")]
    首枚 = 体[0].split("|")[1].strip()
    assert 首枚 == "R11", f"表体第一行不是最新轮次而是 {首枚}（字典序会把 R2 排在 R11 前）"
    assert any("R?" in 行 for 行 in 体), "没有 run_id 的那行必须落进 R?，不许被折进任何一场"
    assert 体.index(next(行 for 行 in 体 if "| R2 " in 行)) > 体.index(next(行 for 行 in 体 if "| R10 " in 行)), \
        "R2 排到了 R10 前面 ⇒ 数值序没生效"


def test_daily_report_shows_the_bucket_line_only_in_the_all_copy(tmp_cfg):
    """报告里那一段：「全部」那份要有，分平台那份**不许**有（流水不带平台字段，写进去＝假精确）。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
    """
    from datetime import date as D

    from jobbot.reporter import write_daily_report

    _seed(tmp_cfg, [("boss", "大连某某科技", "大连·甘井子区")])
    流水 = tmp_cfg.storage.verdicts
    流水.parent.mkdir(parents=True, exist_ok=True)
    _写流水(流水, D.today().isoformat())

    全部, _ = write_daily_report(Storage(tmp_cfg.storage.db), tmp_cfg.storage.reports_dir,
                                 D.today(), None, 流水)
    文 = 全部.read_text(encoding="utf-8")
    assert "- 拦下原因分档" in 文 and "薪资硬拦 2" in 文, 文.splitlines()[2:6]
    assert "取自流水 10 条" in 文

    单平台, _ = write_daily_report(Storage(tmp_cfg.storage.db), tmp_cfg.storage.reports_dir,
                                   D.today(), "boss", 流水)
    assert "拦下原因分档" not in 单平台.read_text(encoding="utf-8"), "分平台那份写不了这格，别装作写得出"
