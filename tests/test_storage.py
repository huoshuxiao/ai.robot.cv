"""验证 SQLite 台账的状态、去重窗口、计数与日期查询。"""

from __future__ import annotations

import sqlite3
from datetime import timedelta

import pytest

from jobbot.models import Job
from jobbot.storage import Storage, now_local


@pytest.fixture
def storage(tmp_path):
    """提供 storage 测试夹具。

    Args:
        tmp_path: pytest 提供的临时目录路径。
    """
    return Storage(tmp_path / "jobbot.sqlite3")


def make_job(job_id: str = "j1", company: str = "示例科技", title: str = "Java后端开发工程师") -> Job:
    """提供 make_job 辅助逻辑。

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
        url=f"https://example.com/{job_id}",
    )


def test_planned_does_not_block_but_sent_does(storage):
    """2026-11-04 裁定：`planned` 不再参与去重（注释掉那条 3 天限制），只有真发过的 `sent` 拦。

    两半都要在：只留前半等于把去重整条关掉。

    Args:
        storage: 被测的简历投递台账对象。
    """
    job = make_job()
    storage.record_planned(job, 80, "您好", "run1")
    duplicate, reason = storage.is_duplicate("boss", "j1")
    assert not duplicate, f"planned 不该再拦，实得 {reason!r}"

    storage.mark_sent("boss", "j1", "bubble")
    duplicate, reason = storage.is_duplicate("boss", "j1")
    assert duplicate
    assert "已投递" in reason


def test_sent_is_duplicate_and_counted(storage):
    """验证 sent is duplicate and counted 的预期行为。

    Args:
        storage: 被测的简历投递台账对象。
    """
    job = make_job()
    storage.record_planned(job, 80, "您好", "run1")
    storage.mark_sent("boss", job.job_id, "bubble")
    duplicate, reason = storage.is_duplicate("boss", job.job_id)
    assert duplicate
    assert "已投递" in reason
    assert storage.count_sent_today("boss") == 1


def test_planned_does_not_overwrite_sent(storage):
    """验证 planned does not overwrite sent 的预期行为。

    Args:
        storage: 被测的简历投递台账对象。
    """
    job = make_job()
    storage.record_planned(job, 80, "您好", "run1")
    storage.mark_sent("boss", job.job_id)
    storage.record_planned(job, 99, "新招呼语", "run2")
    row = storage.get("boss", job.job_id)
    assert row["status"] == "sent"
    assert row["sent_at"] is not None


def test_expired_plan_can_be_replanned(storage):
    """验证 expired plan can be replanned 的预期行为。

    Args:
        storage: 被测的简历投递台账对象。
    """
    storage.record_planned(make_job(), 80, "您好", "run1")
    old = (now_local() - timedelta(days=4)).isoformat(timespec="seconds")
    with sqlite3.connect(storage.path) as conn:
        conn.execute(
            "UPDATE applications SET created_at=? WHERE platform='boss' AND job_id='j1'",
            (old,),
        )
    duplicate, _ = storage.is_duplicate("boss", "j1")
    assert not duplicate


def test_unknown_blocks_for_manual_check(storage):
    """验证 unknown blocks for manual check 的预期行为。

    Args:
        storage: 被测的简历投递台账对象。
    """
    storage.record_planned(make_job(), 80, "您好", "run1")
    storage.mark_status("boss", "j1", "unknown", "未确认")
    duplicate, reason = storage.is_duplicate("boss", "j1")
    assert duplicate
    assert "unknown" in reason


def test_requires_action_blocks(storage):
    """验证 requires action blocks 的预期行为。

    Args:
        storage: 被测的简历投递台账对象。
    """
    storage.record_planned(make_job(), 80, "您好", "run1")
    storage.mark_status("boss", "j1", "requires_action", "验证码")
    duplicate, reason = storage.is_duplicate("boss", "j1")
    assert duplicate
    assert "requires_action" in reason


def test_list_for_date_and_runs(storage):
    """验证 list for date and runs 的预期行为。

    Args:
        storage: 被测的简历投递台账对象。
    """
    job = make_job()
    storage.add_run("run1", "boss", 1)
    storage.record_planned(job, 80, "您好", "run1")
    storage.mark_sent("boss", job.job_id)
    storage.finish_run("run1", 1, 0, "completed")
    rows = storage.list_for_date(now_local().date(), "boss")
    assert len(rows) == 1
    assert rows[0]["status"] == "sent"
    run = storage.get_run("run1")
    assert run["sent"] == 1
    assert run["status"] == "completed"


def test_status_counts(storage):
    """验证 status counts 的预期行为。

    Args:
        storage: 被测的简历投递台账对象。
    """
    storage.record_planned(make_job("a"), 80, "hi", "r")
    storage.record_planned(make_job("b"), 70, "hi", "r")
    storage.mark_sent("boss", "a")
    assert storage.status_counts("boss") == {"planned": 1, "sent": 1}


def test_same_company_title_within_window_blocks_different_job(storage):
    """验证 same company title within window blocks different job 的预期行为。

    Args:
        storage: 被测的简历投递台账对象。
    """
    storage.record_planned(make_job("j1"), 80, "hi", "r")
    storage.mark_sent("boss", "j1")
    duplicate, reason = storage.is_duplicate(
        "boss", "j2", "示例科技", "Java 后端开发工程师", window_days=7
    )
    assert duplicate
    assert "同公司同职位 7 天内已投递" in reason
    assert "示例科技 / Java后端开发工程师" in reason


def test_same_company_title_after_window_allowed(storage):
    """验证 same company title after window allowed 的预期行为。

    Args:
        storage: 被测的简历投递台账对象。
    """
    storage.record_planned(make_job("j1"), 80, "hi", "r")
    storage.mark_sent("boss", "j1")
    old = (now_local() - timedelta(days=8)).isoformat(timespec="seconds")
    with sqlite3.connect(storage.path) as conn:
        conn.execute(
            "UPDATE applications SET sent_at=?, updated_at=? WHERE platform='boss' AND job_id='j1'",
            (old, old),
        )
    duplicate, _ = storage.is_duplicate(
        "boss", "j2", "示例科技", "Java后端开发工程师", window_days=7
    )
    assert not duplicate


def test_exact_sent_after_window_allowed(storage):
    """验证 exact sent after window allowed 的预期行为。

    Args:
        storage: 被测的简历投递台账对象。
    """
    storage.record_planned(make_job("j1"), 80, "hi", "r")
    storage.mark_sent("boss", "j1")
    old = (now_local() - timedelta(days=8)).isoformat(timespec="seconds")
    with sqlite3.connect(storage.path) as conn:
        conn.execute(
            "UPDATE applications SET sent_at=?, updated_at=? WHERE platform='boss' AND job_id='j1'",
            (old, old),
        )
    duplicate, _ = storage.is_duplicate("boss", "j1", window_days=7)
    assert not duplicate
