"""验证模拟投递的去重、配额、报告与不写真实台账的行为。"""

from __future__ import annotations

import json
from datetime import timedelta

from jobbot.models import Job
from jobbot.simulation import simulate_jobs, write_simulation
from jobbot.storage import Storage, now_local


def strong_job(job_id: str, company: str, title: str = "Java后端开发工程师") -> Job:
    """提供 strong_job 辅助逻辑。

    Args:
        job_id: 职位唯一标识。
        company: 公司名称。
        title: 职位标题。
    """
    return Job(
        platform="boss",
        job_id=job_id,
        title=title,
        company=company,
        salary="15-25K",
        location="大连·高新园区",
        tags=["Java", "Spring Boot", "PostgreSQL", "5-10年"],
        description="负责 Java 后端开发，使用 Spring Boot 与 PostgreSQL，参与微服务架构设计。",
        url=f"https://example.com/{job_id}",
    )


def test_simulation_blocks_same_company_title_and_does_not_write(tmp_cfg, tmp_profile):
    """验证 simulation blocks same company title and does not write 的预期行为。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
        tmp_profile: 临时项目加载出的候选人简历。
    """
    storage = Storage(tmp_cfg.storage.db)
    sent = strong_job("sent-1", "示例科技", "Java后端开发工程师")
    storage.record_planned(sent, 90, "hi", "run-1")
    storage.mark_sent("boss", sent.job_id)
    before = dict(storage.status_counts("boss"))

    jobs = [
        strong_job("dup-1", "示例科技", "Java 后端开发工程师"),
        strong_job("new-1", "新公司"),
    ]
    result = simulate_jobs(tmp_cfg, tmp_profile, storage, jobs, limit=2, window_days=7)

    assert result["simulated"] is True
    assert [item["job"]["job_id"] for item in result["selected"]] == ["new-1"]
    assert any("同公司同职位 7 天内已投递" in item["reason"] for item in result["skipped"])
    assert result["would_send_now"] == 1
    assert dict(storage.status_counts("boss")) == before


def test_simulation_window_is_configurable(tmp_cfg, tmp_profile):
    """验证 simulation window is configurable 的预期行为。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
        tmp_profile: 临时项目加载出的候选人简历。
    """
    storage = Storage(tmp_cfg.storage.db)
    sent = strong_job("sent-1", "示例科技", "Java后端开发工程师")
    storage.record_planned(sent, 90, "hi", "run-1")
    storage.mark_sent("boss", sent.job_id)
    old = (now_local() - timedelta(days=8)).isoformat(timespec="seconds")
    import sqlite3

    with sqlite3.connect(storage.db if hasattr(storage, "db") else storage.path) as conn:
        conn.execute(
            "UPDATE applications SET sent_at=?, updated_at=? WHERE job_id='sent-1'",
            (old, old),
        )

    jobs = [strong_job("dup-1", "示例科技", "Java后端开发工程师")]
    result = simulate_jobs(tmp_cfg, tmp_profile, storage, jobs, limit=1, window_days=7)
    assert [item["job"]["job_id"] for item in result["selected"]] == ["dup-1"]


def test_write_simulation_creates_report(tmp_cfg, tmp_profile, tmp_path):
    """验证 write simulation creates report 的预期行为。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
        tmp_profile: 临时项目加载出的候选人简历。
        tmp_path: pytest 提供的临时目录路径。
    """
    storage = Storage(tmp_cfg.storage.db)
    result = simulate_jobs(tmp_cfg, tmp_profile, storage, [strong_job("new-1", "新公司")])
    path = write_simulation(tmp_cfg, result)
    data = json.loads(open(path, encoding="utf-8").read())
    assert data["simulated"] is True
    assert path.endswith(".json")


def test_simulation_reports_weakness_risks(tmp_cfg, tmp_profile):
    """验证 simulation reports weakness risks 的预期行为。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
        tmp_profile: 临时项目加载出的候选人简历。
    """
    storage = Storage(tmp_cfg.storage.db)
    fixture = tmp_cfg.root / "examples" / "weakness_jobs.json"
    data = json.loads(fixture.read_text(encoding="utf-8"))
    jobs = [Job.from_dict({**item, "platform": "boss"}) for item in data["jobs"]]
    result = simulate_jobs(tmp_cfg, tmp_profile, storage, jobs, limit=3)

    blocked = next(item for item in result["skipped"] if item["job_id"] == "weak-001")
    # 11-11 补全硬约束后：weak-001（35岁以下+全日制学位+英语流利）改由劣势**硬拦**，不再只是"低于阈值 60"
    assert "硬拦" in blocked["reason"], blocked["reason"]
    joined = "；".join(blocked["risks"])
    for axis in ("劣势：年龄", "劣势：学历", "劣势：外语"):
        assert axis in joined

    selected = {item["job"]["job_id"]: item for item in result["selected"]}
    assert {"weak-002", "weak-003"} <= set(selected)
    assert all(not [risk for risk in item["risks"] if "劣势" in risk] for item in selected.values())
