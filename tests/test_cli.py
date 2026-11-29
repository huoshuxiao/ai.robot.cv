"""验证命令行运行、发送、报告、AI 配置与计划参数等流程。"""

from __future__ import annotations

import json

from jobbot.cli import main
from jobbot.storage import Storage


def run_cli(capsys, *args):
    """提供 run_cli 辅助逻辑。

    Args:
        capsys: pytest 提供的标准输出与标准错误捕获夹具。
        *args: 可变位置参数。
    """
    code = main(list(args))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_demo_runs_offline_end_to_end(tmp_cfg, capsys):
    """验证 demo runs offline end to end 的预期行为。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
        capsys: pytest 提供的标准输出与标准错误捕获夹具。
    """
    code, out, err = run_cli(capsys, "--config", str(tmp_cfg.path), "demo")
    assert code == 0, err
    assert "离线演示" in out
    assert "已投递 5" in out
    assert "去重复核" in out
    assert "不会重复投递" in out

    demo_dirs = list((tmp_cfg.root / "data").glob("demo-*"))
    assert len(demo_dirs) == 1
    reports = list((demo_dirs[0] / "reports").glob("*.md"))
    assert len(reports) == 1
    assert "已投递：5" in reports[0].read_text(encoding="utf-8")


def test_run_without_yes_only_plans(tmp_cfg, capsys):
    """验证 run without yes only plans 的预期行为。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
        capsys: pytest 提供的标准输出与标准错误捕获夹具。
    """
    fixture = str(tmp_cfg.root / "examples" / "sample_jobs.json")
    code, out, err = run_cli(
        capsys, "--config", str(tmp_cfg.path), "run", "--fixture", fixture, "--limit", "2"
    )
    assert code == 0, err
    assert "未发送" in out
    plans = list((tmp_cfg.root / "data" / "plans").glob("*.json"))
    assert len(plans) == 1
    assert not list((tmp_cfg.root / "data" / "plans").glob("*.result.json"))


def test_run_with_yes_sends_to_fixture(tmp_cfg, capsys):
    """验证 run with yes sends to fixture 的预期行为。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
        capsys: pytest 提供的标准输出与标准错误捕获夹具。
    """
    fixture = str(tmp_cfg.root / "examples" / "sample_jobs.json")
    code, out, err = run_cli(
        capsys,
        "--config",
        str(tmp_cfg.path),
        "run",
        "--fixture",
        fixture,
        "--limit",
        "2",
        "--yes",
    )
    assert code == 0, err
    assert "已投递 2" in out
    results = list((tmp_cfg.root / "data" / "plans").glob("*.result.json"))
    assert len(results) == 1
    data = json.loads(results[0].read_text(encoding="utf-8"))
    assert data["sent"] == 2
    assert data["failed"] == 0
    storage = Storage(tmp_cfg.storage.db)
    assert storage.count_sent_today("boss") == 2


def test_apply_requires_yes_in_non_interactive_mode(tmp_cfg, capsys):
    """验证 apply requires yes in non interactive mode 的预期行为。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
        capsys: pytest 提供的标准输出与标准错误捕获夹具。
    """
    fixture = str(tmp_cfg.root / "examples" / "sample_jobs.json")
    code, _, err = run_cli(
        capsys, "--config", str(tmp_cfg.path), "run", "--fixture", fixture, "--limit", "1"
    )
    assert code == 0, err
    plan = next((tmp_cfg.root / "data" / "plans").glob("*.json"))
    code, _, err = run_cli(capsys, "--config", str(tmp_cfg.path), "apply", "--plan", str(plan))
    assert code == 2
    assert "非交互" in err


def test_report_after_apply(tmp_cfg, capsys):
    """验证 report after apply 的预期行为。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
        capsys: pytest 提供的标准输出与标准错误捕获夹具。
    """
    fixture = str(tmp_cfg.root / "examples" / "sample_jobs.json")
    code, _, err = run_cli(
        capsys,
        "--config",
        str(tmp_cfg.path),
        "run",
        "--fixture",
        fixture,
        "--limit",
        "1",
        "--yes",
    )
    assert code == 0, err
    code, out, err = run_cli(capsys, "--config", str(tmp_cfg.path), "report")
    assert code == 0, err
    assert "日报" in out
    # 不带 `--platform` 时刷的是"全部"＋当天真出现过的那个平台 ⇒ 两份，不是一份
    reports = sorted(p.name for p in tmp_cfg.storage.reports_dir.glob("*.md"))
    assert len(reports) == 2, f"日报应该两份（all + boss），实得 {reports}"
    assert all(name.endswith(("-all.md", "-boss.md")) for name in reports), reports
    text = (tmp_cfg.storage.reports_dir / reports[1]).read_text(encoding="utf-8")
    assert "已投递" in text
    assert "| 平台 | 地区 | 状态 |" in text, "日报列表没有地区/平台这两列"


def test_reports_dir_is_sibling_of_data(tmp_cfg):
    """报告从 `data/reports/` 挪到与 `data/` 同级的 `reports/`——这一格钉住位置，别再漂回去。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
    """
    assert tmp_cfg.storage.reports_dir == tmp_cfg.root / "reports"
    assert tmp_cfg.storage.reports_dir.parent == tmp_cfg.root
    assert tmp_cfg.storage.db.parent == tmp_cfg.root / "data"


def test_doctor_prints_config(tmp_cfg, capsys):
    """验证 doctor prints config 的预期行为。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
        capsys: pytest 提供的标准输出与标准错误捕获夹具。
    """
    code, out, err = run_cli(capsys, "--config", str(tmp_cfg.path), "doctor")
    assert code in (0, 2), err
    assert "孙文昆" in out
    assert "21 年经验" in out
    assert "大连" in out


def test_ai_switch_off(tmp_cfg, capsys):
    """验证 ai switch off 的预期行为。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
        capsys: pytest 提供的标准输出与标准错误捕获夹具。
    """
    code, out, err = run_cli(capsys, "--config", str(tmp_cfg.path), "--ai", "off", "doctor")
    assert code in (0, 2), err
    assert "AI：已关闭" in out


def test_ai_switch_local_enables_provider(tmp_cfg, capsys):
    """验证 ai switch local enables provider 的预期行为。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
        capsys: pytest 提供的标准输出与标准错误捕获夹具。
    """
    code, out, err = run_cli(capsys, "--config", str(tmp_cfg.path), "--ai", "local", "doctor")
    assert code in (0, 2), err
    assert "选择：local" in out


def test_ai_switch_online_enables_disabled_provider(tmp_cfg, mutate_cfg, capsys):
    """生效配置里 online 已整段注释；机制要能读回它——临时把这段贴回临时配置再试 --ai online。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
        mutate_cfg: 修改临时配置并返回重新加载结果的函数。
        capsys: pytest 提供的标准输出与标准错误捕获夹具。
    """
    mutate_cfg(
        lambda d: d["ai"]["providers"].__setitem__(
            "online",
            {
                "enabled": False,
                "type": "openai",
                "base_url": "https://api.openai.com/v1",
                "model": "gpt-4o-mini",
                "api_key_env": "OPENAI_API_KEY",
                "timeout_seconds": 60,
            },
        )
    )
    code, out, err = run_cli(capsys, "--config", str(tmp_cfg.path), "--ai", "online", "doctor")
    assert code in (0, 2), err
    assert "选择：online" in out
    assert "未设置 OPENAI_API_KEY" in out


def test_ai_switch_provider_not_in_shipped_config(tmp_cfg, capsys):
    """第二十二批之后生效配置只剩 local：--ai online 报「未知」，不会静默回落到别的模型。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
        capsys: pytest 提供的标准输出与标准错误捕获夹具。
    """
    code, _, err = run_cli(capsys, "--config", str(tmp_cfg.path), "--ai", "online", "doctor")
    assert code == 2
    assert "未知 AI provider" in err


def test_ai_switch_unknown_provider(tmp_cfg, capsys):
    """验证 ai switch unknown provider 的预期行为。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
        capsys: pytest 提供的标准输出与标准错误捕获夹具。
    """
    code, _, err = run_cli(capsys, "--config", str(tmp_cfg.path), "--ai", "nope", "doctor")
    assert code == 2
    assert "未知 AI provider" in err


def test_simulate_does_not_write_ledger(tmp_cfg, capsys):
    """验证 simulate does not write ledger 的预期行为。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
        capsys: pytest 提供的标准输出与标准错误捕获夹具。
    """
    code, out, err = run_cli(capsys, "--config", str(tmp_cfg.path), "simulate", "--limit", "2")
    assert code == 0, err
    assert "模拟测试（不发送）" in out
    assert "未写入投递台账" in out
    storage = Storage(tmp_cfg.storage.db)
    assert storage.status_counts("boss") == {}


def test_simulate_prints_each_weakness_risk(tmp_cfg, capsys):
    """验证 simulate prints each weakness risk 的预期行为。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
        capsys: pytest 提供的标准输出与标准错误捕获夹具。
    """
    fixture = str(tmp_cfg.root / "examples" / "weakness_jobs.json")
    code, out, err = run_cli(
        capsys, "--config", str(tmp_cfg.path), "simulate", "--fixture", fixture, "--limit", "3"
    )
    assert code == 0, err
    for axis in ("劣势：年龄", "劣势：学历", "劣势：外语"):
        assert axis in out
    assert out.count("风险：") >= 3


def _plan_hash_params(url: str) -> dict[str, str]:
    """按扩展 init() 的口径解析 hash：#jobbot_auto=…&… 用 URLSearchParams 等价方式拆。

    Args:
        url: 请求目标 URL。
    """
    from urllib.parse import parse_qs, unquote

    hash_part = url.split("#", 1)[1]
    parsed = parse_qs(hash_part, keep_blank_values=True)
    return {k: unquote(v) for k, v in ( (k, vals[0]) for k, vals in parsed.items() )}


def test_plan_url_carries_every_config_value(tmp_cfg, capsys):
    """验证 plan url carries every config value 的预期行为。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
        capsys: pytest 提供的标准输出与标准错误捕获夹具。
    """
    code, out, err = run_cli(
        capsys, "--config", str(tmp_cfg.path), "plan-url", "--run", "vtestrun"
    )
    assert code == 0, err
    url = out.strip().splitlines()[-1]
    assert url.startswith("https://www.zhipin.com/web/geek/job?query=")
    params = _plan_hash_params(url)
    boss = tmp_cfg.platform("boss")
    assert params["jobbot_auto"] == "auto_plan"
    assert params["jobbot_run"] == "vtestrun"
    assert params["jobbot_cities"] == ",".join(
        f"{c.code}:{c.name}" for c in boss.search_cities
    )
    assert params["jobbot_keywords"] == ",".join(tmp_cfg.search.keywords)
    assert params["jobbot_limit"] == str(boss.limit_per_run)
    assert params["jobbot_max_pages"] == str(tmp_cfg.search.max_pages)
    assert params["jobbot_exclude"] == ",".join(tmp_cfg.search.exclude_keywords)
    assert params["jobbot_exclude_companies"] == ",".join(tmp_cfg.search.exclude_companies)
    assert params["jobbot_exclude_title"] == ",".join(tmp_cfg.search.exclude_title)
    assert params["jobbot_title_keywords"] == ",".join(tmp_cfg.search.title_keywords)
    assert params["jobbot_dedupe_days"] == str(tmp_cfg.defaults.dedupe_window_days)
    assert params["jobbot_min_interval_seconds"] == str(tmp_cfg.defaults.min_interval_seconds)
    assert params["jobbot_max_interval_seconds"] == str(tmp_cfg.defaults.max_interval_seconds)
    assert params["jobbot_min_navigation_interval_seconds"] == str(
        tmp_cfg.defaults.min_navigation_interval_seconds
    )
    assert params["jobbot_max_navigation_interval_seconds"] == str(
        tmp_cfg.defaults.max_navigation_interval_seconds
    )
    assert params["jobbot_resume_local"] == tmp_cfg.platform("boss").resume_local_name
    assert params["jobbot_resume_non_local"] == tmp_cfg.platform("boss").resume_non_local_name
    assert params["jobbot_bridge_port"] == "8765"


def test_plan_url_overrides_and_limit(tmp_cfg, capsys):
    """验证 plan url overrides and limit 的预期行为。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
        capsys: pytest 提供的标准输出与标准错误捕获夹具。
    """
    code, out, err = run_cli(
        capsys, "--config", str(tmp_cfg.path), "plan-url", "--run", "v1", "--limit", "1",
        "--port", "9876"
    )
    assert code == 0, err
    params = _plan_hash_params(out.strip().splitlines()[-1])
    assert params["jobbot_limit"] == "1"
    assert params["jobbot_bridge_port"] == "9876"
    assert params["jobbot_cities"] != ""          # 不是扩展内置缺省，而是配置里的城市全量


def test_51job_plan_url_carries_resume_names(tmp_cfg, capsys):
    """验证 51job 计划 URL 携带当前使用者的附件简历名。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
        capsys: pytest 提供的标准输出与标准错误捕获夹具。
    """
    code, out, err = run_cli(
        capsys, "--config", str(tmp_cfg.path), "plan-url", "--platform", "51job", "--run", "j51"
    )
    assert code == 0, err
    params = _plan_hash_params(out.strip().splitlines()[-1])
    assert params["jobbot_resume_local"] == tmp_cfg.platform("51job").resume_local_name
    assert params["jobbot_resume_non_local"] == tmp_cfg.platform("51job").resume_non_local_name


def test_plan_url_default_run_is_unique_and_encoded(tmp_cfg, capsys):
    """验证 plan url default run is unique and encoded 的预期行为。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
        capsys: pytest 提供的标准输出与标准错误捕获夹具。
    """
    code, out, err = run_cli(capsys, "--config", str(tmp_cfg.path), "plan-url")
    assert code == 0, err
    url = out.strip().splitlines()[-1]
    params = _plan_hash_params(url)
    assert params["jobbot_run"].startswith("boss")
    # 扩展用 URLSearchParams 解 hash：字面 + 会被解成空格，所以中文/空格只能百分号转义
    assert "+" not in url
    assert "%" in params["jobbot_cities"] or all(c.isascii() for c in url)


def test_plan_url_explain_names_the_config_source(tmp_cfg, capsys):
    """验证 plan url explain names the config source 的预期行为。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
        capsys: pytest 提供的标准输出与标准错误捕获夹具。
    """
    code, out, err = run_cli(capsys, "--config", str(tmp_cfg.path), "plan-url", "--explain")
    assert code == 0, err
    for token in (
        "platforms.boss.cities",
        "search.keywords",
        "search.max_pages",
        "search.exclude_keywords",
        "search.exclude_companies",
        "search.exclude_title",
        "search.title_keywords",
        "defaults.dedupe_window_days",
        "defaults.min_interval_seconds",
        "defaults.max_interval_seconds",
        "defaults.min_navigation_interval_seconds",
        "defaults.max_navigation_interval_seconds",
        "--port",
    ):
        assert token in err
