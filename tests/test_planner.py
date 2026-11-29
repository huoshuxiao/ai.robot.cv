"""验证投递计划的数量限制、平台配额、去重与 AI 结果集成。"""

from __future__ import annotations

import json
from datetime import datetime
from types import SimpleNamespace

from jobbot.adapters.fixture import FixtureAdapter
from jobbot.planner import Planner
from jobbot.storage import Storage

FIXED = datetime(2026, 10, 31, 12, 0, 0).astimezone()


def make_planner(cfg, profile, ai=None):
    """提供 make_planner 辅助逻辑。

    Args:
        cfg: 已加载的应用配置。
        profile: 用于匹配与提示词生成的候选人简历。
        ai: 被测 AI 客户端或 AI 配置对象。
    """
    storage = Storage(cfg.storage.db)
    pc = cfg.platform("boss")
    adapter = FixtureAdapter(
        pc,
        cfg.search,
        cfg.defaults,
        profile,
        jobs_path=cfg.root / "examples" / "sample_jobs.json",
    )
    planner = Planner(cfg, profile, storage, adapter, ai, clock=lambda: FIXED)
    return planner, storage, adapter


def test_plan_selects_five_and_records_skips(tmp_cfg, tmp_profile):
    """验证 plan selects five and records skips 的预期行为。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
        tmp_profile: 临时项目加载出的候选人简历。
    """
    planner, storage, _ = make_planner(tmp_cfg, tmp_profile)
    plan, path = planner.build_plan("boss")

    assert len(plan.items) == 5
    assert plan.limit == 5
    assert path.exists()
    scores = [item.match.score for item in plan.items]
    assert scores == sorted(scores, reverse=True)
    assert all(item.match.score >= 60 for item in plan.items)
    assert all(item.greeting and item.greeting_source == "template" for item in plan.items)
    assert all(item.job.job_id not in ("demo-sales-001", "demo-java-006", "demo-java-007") for item in plan.items)

    reasons = " ".join(item["reason"] for item in plan.skipped)
    assert "排除词" in reasons
    assert "已沟通" in reasons
    assert "本轮重复职位" in reasons
    # 2026-11-04：正文里的「应届」现在也拦（工作地/身份/岗位三类进正文匹配），
    # 于是夹具里那条低薪岗先被排除词挡掉，不再走到「硬拦」那一臂 ⇒ 「硬拦」由
    # tests/test_matcher.py 的薪资下限用例单独守，这里改验新加的那一档。
    assert "岗位正文命中排除词「应届」" in reasons
    assert storage.status_counts("boss") == {"planned": 5}


def test_limit_override(tmp_cfg, tmp_profile):
    """验证 limit override 的预期行为。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
        tmp_profile: 临时项目加载出的候选人简历。
    """
    planner, _, _ = make_planner(tmp_cfg, tmp_profile)
    plan, _ = planner.build_plan("boss", limit=2)
    assert len(plan.items) == 2
    assert plan.limit == 2


def test_planned_no_longer_blocks_replanning_but_sent_does(tmp_cfg, tmp_profile):
    """2026-11-04 裁定：注释掉「planned 3 天内不再投」这条限制——只发过的（sent，7 日窗）才拦。

    两半各挡一种错：只写第一半会把去重整条关掉而没人报警。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
        tmp_profile: 临时项目加载出的候选人简历。
    """
    planner, storage, _ = make_planner(tmp_cfg, tmp_profile)
    first, _ = planner.build_plan("boss")
    assert len(first.items) == 5

    # ① 只有 planned 记录 ⇒ 第二趟照样出同样的 5 条，不再出现「已有未执行的计划」
    second, _ = planner.build_plan("boss")
    assert len(second.items) == 5
    assert not any("计划" in item["reason"] for item in second.skipped)

    # ② 真发出去过的那一条 ⇒ 7 日窗内不再进计划（去重没被顺手关掉）。
    # 只标一条：全标上会先撞日配额（`limit_per_day=5`），那就变成在验配额而不是验去重。
    sent_one = first.items[0]
    storage.mark_sent("boss", sent_one.job.job_id, "bubble")
    third, _ = planner.build_plan("boss")
    assert sent_one.job.job_id not in [item.job.job_id for item in third.items]
    assert any("已投递" in item["reason"] for item in third.skipped)


def test_daily_quota_stops_planning(tmp_cfg, tmp_profile):
    """验证 daily quota stops planning 的预期行为。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
        tmp_profile: 临时项目加载出的候选人简历。
    """
    planner, storage, _ = make_planner(tmp_cfg, tmp_profile)
    plan, _ = planner.build_plan("boss")
    for item in plan.items:
        storage.mark_sent("boss", item.job.job_id, "test")
    assert storage.count_sent_today("boss") == 5

    blocked, _ = planner.build_plan("boss")
    assert blocked.items == []
    assert "配额" in blocked.meta.get("reason", "")


def test_platform_day_limit_is_respected(project, tmp_profile, mutate_cfg):
    """验证 platform day limit is respected 的预期行为。

    Args:
        project: 复制配置与示例后得到的临时项目目录。
        tmp_profile: 临时项目加载出的候选人简历。
        mutate_cfg: 修改临时配置并返回重新加载结果的函数。
    """
    cfg = mutate_cfg(lambda data: data["platforms"]["boss"].__setitem__("limit_per_day", 2))
    planner, _, _ = make_planner(cfg, tmp_profile)
    plan, _ = planner.build_plan("boss")
    assert len(plan.items) == 2


class FakeAI:
    enabled = True
    config = SimpleNamespace(use_for_scoring=True)

    def score_job(self, job, match):
        """实现测试替身的 score_job 方法。

        Args:
            self: 当前测试类实例。
            job: 被测职位数据。
            match: 规则匹配得到的职位结果。
        """
        return 100, ["AI 认为高度匹配"], []

    def write_greeting(self, job, match):
        """实现测试替身的 write_greeting 方法。

        Args:
            self: 当前测试类实例。
            job: 被测职位数据。
            match: 规则匹配得到的职位结果。
        """
        return "您好，我是孙文昆，21年Java后端经验，熟悉Spring Boot，看到岗位很匹配，方便聊聊吗？"


def test_ai_scores_and_greetings_are_used(tmp_cfg, tmp_profile):
    """验证 ai scores and greetings are used 的预期行为。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
        tmp_profile: 临时项目加载出的候选人简历。
    """
    planner, _, _ = make_planner(tmp_cfg, tmp_profile, ai=FakeAI())
    plan, _ = planner.build_plan("boss")
    assert len(plan.items) == 5
    assert all(item.match.ai_score == 100 for item in plan.items)
    assert all(item.greeting_source == "ai" for item in plan.items)
    assert all(item.match.score >= item.match.rule_score for item in plan.items)
    assert any("AI：" in reason for item in plan.items for reason in item.match.reasons)


class CountingAdapter(FixtureAdapter):
    def __init__(self, *args, **kwargs):
        """初始化测试替身或辅助对象。

        Args:
            self: 当前测试类实例。
            *args: 可变位置参数。
            **kwargs: 可变关键字参数。
        """
        super().__init__(*args, **kwargs)
        self.fetch_calls = 0

    def fetch_detail(self, job):
        """实现测试替身的 fetch_detail 方法。

        Args:
            self: 当前测试类实例。
            job: 被测职位数据。
        """
        self.fetch_calls += 1
        return job


def test_short_description_triggers_detail_fetch(tmp_cfg, tmp_profile, tmp_path):
    """验证 short description triggers detail fetch 的预期行为。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
        tmp_profile: 临时项目加载出的候选人简历。
        tmp_path: pytest 提供的临时目录路径。
    """
    jobs = {
        "jobs": [
            {
                "job_id": "short-1",
                "title": "Java后端开发工程师",
                "company": "示例公司",
                "salary": "15-25K",
                "location": "大连",
                "tags": ["Java", "Spring Boot", "3-5年"],
                "description": "Java",
                "url": "https://example.com/short-1",
            }
        ]
    }
    path = tmp_path / "jobs.json"
    path.write_text(json.dumps(jobs, ensure_ascii=False), encoding="utf-8")
    storage = Storage(tmp_cfg.storage.db)
    pc = tmp_cfg.platform("boss")
    adapter = CountingAdapter(pc, tmp_cfg.search, tmp_cfg.defaults, tmp_profile, jobs_path=path)
    planner = Planner(tmp_cfg, tmp_profile, storage, adapter, clock=lambda: FIXED)
    plan, _ = planner.build_plan("boss")
    assert adapter.fetch_calls == 1
    assert len(plan.items) == 1
