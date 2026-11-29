"""验证招呼语生成、事实约束、长度控制、拒绝原因与回退重试。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from jobbot.greeting import build_greeting, template_greeting, truncate_text, validate_greeting
from jobbot.models import Job, MatchResult


def 系统提示词(min_chars: int = 30, max_chars: int = 120) -> str:
    """第 55 号之后提示词分两段拼出来：正文段＋按配置生成的字数段。

    测试里统一走这枚函数，是为了让"配置改了提示词跟着改"这件事在测试上**可见**：
    凡要断言字数口径，就把配置值传进来（旧写法读的是一个写死 120 的类常量，配置一改它就假绿）。

    Args:
        min_chars: 招呼语最小字数。
        max_chars: 招呼语最大字数。
    """
    from jobbot.ai import AIClient

    return AIClient.GREETING_SYSTEM_BODY + "\n" + AIClient.greeting_system_tail(min_chars, max_chars)


def make_job(title="Java后端开发工程师") -> Job:
    """提供 make_job 辅助逻辑。

    Args:
        title: 职位标题。
    """
    return Job(platform="boss", job_id="j1", title=title, company="示例科技", salary="15-25K")


def make_match() -> MatchResult:
    """提供 make_match 辅助逻辑。"""
    return MatchResult(score=85, matched_skills=["Java", "PostgreSQL"])


class FakeAI:
    enabled = True
    config = SimpleNamespace(use_for_scoring=False)

    def __init__(self, text):
        """初始化测试替身或辅助对象。

        Args:
            self: 当前测试类实例。
            text: 待解析或待校验的文本。
        """
        self.text = text

    def write_greeting(self, job, match):
        """实现测试替身的 write_greeting 方法。

        Args:
            self: 当前测试类实例。
            job: 被测职位数据。
            match: 规则匹配得到的职位结果。
        """
        return self.text


def test_template_contains_facts_and_fits_limit(profile):
    """验证 template contains facts and fits limit 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    text = template_greeting(profile, make_job(), ["Java", "PostgreSQL"], max_chars=120)
    assert profile.name in text
    assert str(profile.years_experience) in text
    assert "Java" in text
    assert len(text) <= 120


def test_template_truncates_long_title(profile):
    """验证 template truncates long title 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    text = template_greeting(profile, make_job("超长标题" * 30), [], max_chars=60)
    assert len(text) <= 60


def test_validate_rejects_placeholder(profile):
    """验证 validate rejects placeholder 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    ok, _, reason = validate_greeting(
        "您好，我是孙文昆，21年Java经验，看到{company}岗位很感兴趣", profile, make_job()
    )
    assert not ok
    assert "占位符" in reason


def test_validate_rejects_missing_name(profile):
    """验证 validate rejects missing name 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    ok, _, reason = validate_greeting("您好，21年Java后端经验，方便聊聊吗？", profile, make_job())
    assert not ok
    assert "姓名" in reason


def test_validate_rejects_missing_skill(profile):
    """验证 validate rejects missing skill 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    ok, _, reason = validate_greeting("您好，我是孙文昆，21年开发经验，方便聊聊吗？", profile, make_job())
    assert not ok
    assert "技能" in reason


def test_validate_truncates_long_text(profile):
    """验证 validate truncates long text 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    text = "您好，我是孙文昆，21年Java后端经验，" + "非常匹配。" * 40
    ok, cleaned, _ = validate_greeting(text, profile, make_job(), max_chars=60)
    assert ok
    assert len(cleaned) <= 60
    assert cleaned.endswith("。")


def test_truncate_still_cuts_at_sentence_boundary():
    # 断句截断本身的行为（不再顺带断言“截完就能发”）：22/102 字属于残稿，见下一条
    """验证 truncate still cuts at sentence boundary 的预期行为。"""
    text = "您好，我是孙文昆，21年Java后端经验。" + "补充说明" * 20 + "。"
    assert truncate_text(text, 60) == "您好，我是孙文昆，21年Java后端经验。"


def test_truncation_that_wastes_the_window_is_a_residual(profile):
    """验证 truncation that wastes the window is a residual 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    text = "您好，我是孙文昆，21年Java后端经验。" + "补充说明" * 20 + "。"
    ok, cleaned, reason = validate_greeting(text, profile, make_job(), max_chars=60)
    assert not ok
    assert "残稿" in reason
    assert len(cleaned) == 21


def test_truncation_survives_when_half_the_window_is_kept(profile):
    """验证 truncation survives when half the window is kept 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    head = "您好，我是孙文昆，有21年Java后端与数据库迁移经验，擅长Spring Boot。"
    text = head + "另外还负责微服务治理。" + "补充说明" * 10
    ok, cleaned, reason = validate_greeting(text, profile, make_job(), max_chars=len(head) + 6)
    assert ok and reason == ""
    assert cleaned == head


def test_build_greeting_uses_valid_ai_text(profile):
    """验证 build greeting uses valid ai text 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    ai = FakeAI("您好，我是孙文昆，21年Java后端经验，熟悉PostgreSQL，方便聊聊吗？")
    greeting = build_greeting(ai, profile, make_job(), make_match())
    assert greeting.source == "ai"


def test_offtopic_migration_claim_falls_back_to_template(profile):
    """岗位没提迁移/信创，招呼却写「Oracle→PostgreSQL 迁移」⇒ 回退模板（用户 11-12 反馈的漏放）。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    job = Job(platform="boss", job_id="mig-x", title="Java开发工程师", company="示例",
              salary="20-30K", location="大连", tags=["Java", "MySQL"],
              description="负责Java后端，熟悉MySQL、Redis数据库，Spring Boot 微服务。")
    greeting = build_greeting(
        FakeAI("我是孙文昆，主导过 Oracle→PostgreSQL 数据库迁移，转换准确率 99.97%。"),
        profile, job, make_match(), 120, min_chars=30)
    assert greeting.source == "template"
    assert "Oracle" not in greeting.text and "数据库迁移" not in greeting.text


def test_migration_claim_allowed_for_xinchuang_job(profile):
    """信创/国产化岗位适用「Oracle→PostgreSQL 迁移」招呼语（用户 11-12 点名），跑题守卫不许误判回退。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    job = Job(platform="boss", job_id="xc-1", title="Java开发工程师（信创方向）", company="示例",
              salary="20-30K", location="大连", tags=["Java", "信创"],
              description="负责信创环境下的Java后端与数据库国产化替换，Spring Boot。")
    greeting = build_greeting(
        FakeAI("我是孙文昆，主导过 Oracle→PostgreSQL 数据库迁移，转换准确率 99.97%。"),
        profile, job, make_match(), 120, min_chars=30)
    assert greeting.source == "ai"


def test_ai_tools_jd_forces_ai_project_into_greeting(profile):
    """JD 提到 AI 工具、招呼没体现 AI 项目 ⇒ 回退到带 Cursor/Qoder 项目的模板（用户 11-12 反馈）。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    job = Job(platform="boss", job_id="ai-1", title="Java后端工程师", company="示例",
              salary="20-30K", location="大连", tags=["Java"],
              description="负责后端开发，使用 AI 工具提升效率，Java、Spring Boot。")
    greeting = build_greeting(
        FakeAI("我是孙文昆，负责 Java 后端开发，Spring Boot 微服务。"),
        profile, job, make_match(), 120, min_chars=30)
    assert greeting.source == "template"
    assert "Cursor" in greeting.text or "Qoder" in greeting.text


def test_agent_jd_forces_ai_project(profile):
    """11-13：JD 提「Agent」也要带出 AI 项目（用户反馈 Agent 岗没带 AI 经验）。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    job = Job(platform="boss", job_id="ag-1", title="Java后端工程师", company="示例",
              salary="20-30K", location="大连", tags=["Java"],
              description="负责后端开发，需要 Agent 开发经验，Java、Spring Boot。")
    greeting = build_greeting(
        FakeAI("我是孙文昆，负责 Java 后端开发，Spring Boot 微服务。"),
        profile, job, make_match(), 120, min_chars=30)
    assert greeting.source == "template"
    assert "Cursor" in greeting.text or "Qoder" in greeting.text
    assert greeting.text.startswith("您好，我是孙文昆")


def test_build_greeting_falls_back_on_invalid_ai(profile):
    """验证 build greeting falls back on invalid ai 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    ai = FakeAI("{placeholder}")
    greeting = build_greeting(ai, profile, make_job(), make_match())
    assert greeting.source == "template"
    assert profile.name in greeting.text


@pytest.mark.parametrize(
    "text",
    [
        "您好，我是孙文昆，21年Java后端经验，英语流利可与海外团队沟通。",
        "您好，我是孙文昆，全日制本科学历，21年Java与PostgreSQL经验。",
        "您好，我是孙文昆，持有学位证，21年Java后端与微服务经验。",
    ],
)
def test_validate_rejects_overclaim_beyond_the_supplement(profile, text):
    """验证 validate rejects overclaim beyond the supplement 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        text: 待解析或待校验的文本。
    """
    ok, _, reason = validate_greeting(text, profile, make_job())
    assert not ok
    assert "劣势" in reason


@pytest.mark.parametrize(
    "text",
    [
        "您好，我是孙文昆，非全日制本科，21年Java后端经验。",
        "您好，我是孙文昆，英语不流利但可阅读资料，21年Java后端经验。",
    ],
)
def test_validate_allows_honest_negation_of_weakness(profile, text):
    """验证 validate allows honest negation of weakness 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        text: 待解析或待校验的文本。
    """
    ok, cleaned, reason = validate_greeting(text, profile, make_job())
    assert ok, reason
    assert cleaned == text


def test_build_greeting_falls_back_when_ai_overclaims(profile):
    """验证 build greeting falls back when ai overclaims 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    ai = FakeAI("您好，我是孙文昆，21年Java后端经验，日语可流利沟通。")
    greeting = build_greeting(ai, profile, make_job(), make_match())
    assert greeting.source == "template"


# 11-06 平台实跑真发出去过的那一条（`run=boss1793939777` 第 3 条，无锡盖酷）：模型把提示词里的
# 槽位名「槽一／槽二」原样抄进正文，旧正则 `\{...\}|\[...\]|XX+|公司名称…` 一条都不认。
_SLOT_TEXT = "我是孙文昆，负责后端开发与数据库优化。槽一：Java 微服务经验；槽二：Selenium 平台维护。"


def test_build_greeting_falls_back_on_leaked_slot_names(profile):
    """验证 build greeting falls back on leaked slot names 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    greeting = build_greeting(FakeAI(_SLOT_TEXT), profile, make_job(), make_match())
    assert greeting.source == "template"
    assert "槽" not in greeting.text


@pytest.mark.parametrize("text", [_SLOT_TEXT, "您好，我是孙文昆，槽3：Java 与 PostgreSQL 经验。"])
def test_validate_rejects_slot_labels(profile, text):
    """验证 validate rejects slot labels 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        text: 待解析或待校验的文本。
    """
    ok, _, reason = validate_greeting(text, profile, make_job())
    assert not ok
    assert "占位符" in reason


# 这一格是上一条的牙：窄档只认「槽＋序号」。若有人把它放宽成通用的「序号＋冒号/顿号」，
# 下面这些本来正常的句子会被判成占位符 ⇒ 招呼语白退回模板（第 103 批实测构造反例 4/5 误杀）。
@pytest.mark.parametrize(
    "text",
    [
        "您好，我是孙文昆，负责过统一、规范化的交付流程，21年Java后端经验。",
        "您好，我是孙文昆，核心模块一：订单服务，我用 Spring Cloud 拆过，Java 与 PostgreSQL 都熟。",
        "您好，我是孙文昆，第一、第二阶段都由我牵头，Java 后端与微服务经验 21 年。",
        "您好，我是孙文昆，21年Java后端经验，PostgreSQL 迁移做过。",
    ],
)
def test_validate_still_allows_ordinary_numbered_chinese(profile, text):
    """验证 validate still allows ordinary numbered chinese 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        text: 待解析或待校验的文本。
    """
    ok, cleaned, reason = validate_greeting(text, profile, make_job())
    assert ok, reason
    assert cleaned == text

# 实测残稿：qwen3.5:9b 写 141 字，truncate_text 按句号只留回第一段 43 字
# （data/verify-20261103/cap-qwen3.5_9b-162618.jsonl，demo-java-005 那条），改前它照样过校验发出去。
STUB_HEAD = "我是孙文昆，21 年 Java 开发经验，精通 Spring Cloud 微服务架构。"
STUB_RAW = (
    STUB_HEAD
    + "曾主导 Oracle 到 PostgreSQL 的数据库迁移并把回归测试工时降低四成，"
    + "同时负责微服务拆分、线上稳定性保障与团队代码评审，这类工作持续了很多年，"
    + "覆盖需求分析到上线部署的完整交付"
)


def test_the_measured_residual_is_now_rejected(profile):
    """验证 the measured residual is now rejected 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    assert len(STUB_HEAD) == 43 and len(STUB_RAW) > 120
    ok, cleaned, reason = validate_greeting(STUB_RAW, profile, make_job(), 120, 30)
    assert not ok
    assert "残稿" in reason
    assert cleaned == STUB_HEAD  # 复现实测：截断后正好只剩那 43 字


def test_short_but_complete_greeting_still_passes(profile):
    """验证 short but complete greeting still passes 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    text = "您好，我是孙文昆，21年Java后端经验，熟悉Spring Boot，看到岗位很匹配，方便聊聊吗？"
    assert len(text) < 55  # 短但完整，不该被当成残稿
    ok, _, reason = validate_greeting(text, profile, make_job(), 120, 30)
    assert ok and reason == ""


def test_absolute_floor_rejects_a_degenerate_stub(profile):
    """验证 absolute floor rejects a degenerate stub 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    ok, _, reason = validate_greeting("我是孙文昆，会Java。", profile, make_job(), 120, 30)
    assert not ok and "过短" in reason


def test_build_greeting_falls_back_when_ai_returns_a_stub(profile):
    """验证 build greeting falls back when ai returns a stub 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    ai = FakeAI(STUB_RAW)
    greeting = build_greeting(ai, profile, make_job(), make_match(), 120, None, 30)
    assert greeting.source == "template"
    assert len(greeting.text) > len(STUB_HEAD)


def test_overwindow_draft_gets_one_compression_retry(profile):
    """第 20 号＋#57 合成的一格：超窗的稿子**先重问一次索要字数**，而不是"截完照发"或"截剩一半就白烧"。

    旧行为（11-18 实测 5 条）：124 字截到 39 字 ⇒ 判残稿 ⇒ 回退模板，212 秒白烧、发出去的是模板；
    另一半形状（#57）：124 字截到 68 字（45%）**照样过校验发出去**，被砍掉的正是带技能那半句。
    新行为：两次都不发截断稿——第一次带"压到 110 字以内"重问，第二次仍超窗才回退模板。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    from jobbot.bridge import verdict_row

    长稿 = (
        "我是孙文昆，负责 Java 后端与微服务治理，主导过高并发系统与性能优化，转换准确率超过 99.97%，"
        "并在 Selenium 脚本维护平台上减少约 40% 回归测试工时，另外还参与过华为全连接大会的秒级数据刷新系统建设，"
        "制定了统一 API 规范与技术文档，显著降低跨团队沟通成本，还带过小型团队做过技术选型和线上排障，"
        "这些经验可以复用到贵司的岗位上，期待与您进一步沟通。"
    )

    class 可重问AI:
        enabled = True

        def __init__(self, 二稿):
            """初始化测试替身或辅助对象。

            Args:
                self: 当前测试类实例。
                二稿: 测试输入参数 二稿。
            """
            self.首稿 = 长稿
            self.二稿 = 二稿
            self.rules = []

        def write_greeting(self, j, m, extra_rules=""):
            """实现测试替身的 write_greeting 方法。

            Args:
                self: 当前测试类实例。
                j: 待处理的职位对象。
                m: 待处理的匹配或模拟对象。
                extra_rules: 追加到提示词的规则文本。
            """
            self.rules.append(extra_rules)
            return self.首稿 if len(self.rules) == 1 else self.二稿

    ai = 可重问AI("我是孙文昆，看到贵司要做 Java 后端，我在 Spring Boot 与 Selenium 上有经验。")
    g = build_greeting(ai, profile, make_job(), make_match(), 120, min_chars=30)
    assert len(长稿) > 120, f"夹具本身要超窗才有意义：{len(长稿)}"
    assert len(ai.rules) == 2, f"超窗该重问一次，实际 {len(ai.rules)} 次"
    assert "110 字以内" in ai.rules[1], f"重问那句没给压缩预算：{ai.rules[1][:80]}"
    assert g.source == "ai" and len(g.text) <= 120, f"重问后仍超窗？{g.source}/{len(g.text)}"
    assert g.retried_reason.startswith("超长："), f"救回留痕没写长度档：{g.retried_reason[:40]}"
    assert g.truncated is False, "重问后是整稿，不该报『被截过』"
    row = verdict_row("greeting", {"title": make_job().title, "company": make_job().company, "area": "大连"},
                      {"job_id": "t", "greeting": g.text, "source": g.source, "raw_chars": g.raw_chars,
                       "truncated": g.truncated, "retried_reason": g.retried_reason,
                       "score": 80, "min_score": 60, "passed": True})
    assert row["greeting_retried_reason"].startswith("超长："), row["greeting_retried_reason"]


def test_overwindow_draft_without_retry_falls_back(profile):
    """不能重问（旧客户端/夹具没有 extra_rules 参数）时：**回退模板**，绝不把截断稿发出去。

    这一格是上一格的负对照：把"重问"这条路堵掉，看结果是不是从"发截断稿"变成"发模板"。
    旧行为在这里会发一条 98 字、`raw_chars=338` 的截断稿——档案事实无声少掉 240 字。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    长稿 = (
        "我是孙文昆，负责 Java 后端与微服务治理，主导过高并发系统与性能优化，转换准确率超过 99.97%，"
        "并在 Selenium 脚本维护平台上减少约 40% 回归测试工时，另外还参与过华为全连接大会的秒级数据刷新系统建设，"
        "制定了统一 API 规范与技术文档，显著降低跨团队沟通成本，还带过小型团队做过技术选型和线上排障，"
        "这些经验可以复用到贵司的岗位上，期待与您进一步沟通。"
    )

    class 旧版AI:
        enabled = True

        def write_greeting(self, j, m):        # 没有 extra_rules ⇒ can_retry=False
            """实现测试替身的 write_greeting 方法。

            Args:
                self: 当前测试类实例。
                j: 待处理的职位对象。
                m: 待处理的匹配或模拟对象。
            """
            return 长稿

    g = build_greeting(旧版AI(), profile, make_job(), make_match(), 120, min_chars=30)
    assert g.source == "template", f"超窗又不许重问时不该发截断稿：{g.source}/{len(g.text)}"
    assert g.reject_reason.startswith("超长："), g.reject_reason
    assert f"{len(长稿)} 字" in g.reject_reason, f"原因里没留原始字数：{g.reject_reason}"
    assert g.truncated is False, "模板不是截断来的"


def test_prompt_forbids_contradictory_not_done(profile):
    """甲：提示词必须把「没做过」条件化，禁止「我没做过这块，但在 Java 上有经验」。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    sys_text = 系统提示词()
    assert "确实没有" in sys_text
    assert "绝不许" in sys_text and "我没做过这块，但在" in sys_text


def _greet(profile, job, text):
    """提供 _greet 辅助逻辑。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        job: 被测职位数据。
        text: 待解析或待校验的文本。
    """
    return build_greeting(FakeAI(text), profile, job, make_match(), 120)


# ---- 甲补：JD 要的正是档案里有的技能却写「没做过」⇒ 自相矛盾，回退模板 ----

def test_contradictory_not_done_falls_back(profile):
    """11-13 平台实发（吉利）：『看到贵司要做Java开发，我没做过这块』。

    第 28 号（戊，11-19 用户点）之后这一档分成两半，两半都要有牙：
    ① 宾语含糊（这块）⇒ 切掉那半句后成稿，**自我否定不再发给招聘方**（这才是要守的不变量）；
    ② 同一句把宾语换成档案具体技能（Java）⇒ 切除不该发生，照常判死回退模板。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    job = Job(platform="boss", job_id="c1", title="资深java开发工程师", company="吉利控股集团")
    text = ("我是孙文昆，看到贵司要做Java开发，我没做过这块，但在Spring Cloud上有经验，"
            "主导过使用Spring Boot进行微服务开发，优化了系统性能。")
    g = _greet(profile, job, text)
    assert g.source == "ai", f"含糊宾语该被 戊 救回：{g.reject_reason}"
    assert g.self_negation == 1 and "没做过" not in g.text, g.text
    assert g.reject_reason == ""

    具体 = ("我是孙文昆，看到贵司要做Java开发，我没做过Java开发，但在Spring Cloud上有经验，"
            "主导过使用Spring Boot进行微服务开发，优化了系统性能。")
    g2 = _greet(profile, job, 具体)
    assert g2.source == "template" and "自相矛盾" in g2.reject_reason, g2.reject_reason
    assert g2.self_negation == 0, "宾语是档案具体技能时不该动刀"



def test_missing_domain_not_done_passes(profile):
    """负对照一：JD 域（IoT）档案里没有，说「没做过这块」是对的，不许拦。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    job = Job(platform="boss", job_id="c2", title="Java高级框架开发工程师", company="乔安")
    text = ("我是孙文昆，看到贵司要做物联网领域关键技术研究和技术预研，我没有做过这块，"
            "但在Java和Spring Cloud上有丰富经验，主导过Selenium脚本维护平台，减少回归测试约40%工时。")
    g = _greet(profile, job, text)
    assert g.source == "ai", g.reject_reason


def test_nodejs_not_done_is_contradiction_because_profile_lists_it(profile):
    """Node.js 在档案技能表里（familiar）⇒「没做过 Node.js」与档案矛盾。

    戊 之后：含糊宾语（这块）切掉成稿；把宾语换成 Node.js 这个具体技能名 ⇒ 照常判死。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    job = Job(platform="boss", job_id="c3", title="后端开发", company="大连优创")
    text = ("我是孙文昆，看到贵司要做Node.js后端开发，我没做过这块，但在Java后端开发上有经验，"
            "主导过Selenium脚本维护平台，减少回归测试约40%工时。")
    g = _greet(profile, job, text)
    assert g.source == "ai" and g.self_negation == 1, g.reject_reason
    assert "没做过" not in g.text, g.text

    具体 = ("我是孙文昆，看到贵司要做Node.js后端开发，我没做过Node.js，但在Java后端开发上有经验，"
            "主导过Selenium脚本维护平台，减少回归测试约40%工时。")
    g2 = _greet(profile, job, 具体)
    assert g2.source == "template" and "自相矛盾" in g2.reject_reason, g2.reject_reason



def test_generic_quality_words_are_not_jd_only_terms(profile):
    """丙的精度对照：JD 里的「稳定性/扩展性」是通用质量词，写进招呼语不算把 JD 业务写成经历。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    job = Job(platform="boss", job_id="g1", title="后端 JAVA工程师", company="某公司",
              description="负责电商后端服务架构设计，要求系统稳定性与扩展性，熟练Java。")
    text = ("我是孙文昆，看到贵司要做电商后端服务架构设计，我有相关经验。"
            "我负责过订单处理系统的后端核心功能开发，涉及 Java 和 Spring Boot 技术栈，"
            "提升了系统稳定性与扩展性。")
    g = _greet(profile, job, text)
    assert g.source == "ai", g.reject_reason


def test_generic_ability_words_are_not_jd_only_terms(profile):
    """「能独立」是能力短语，不是 JD 独有业务；真实业务词仍要拦。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    job = Job(platform="boss", job_id="ability-1", title="后端开发工程师", company="思傲拓",
              description="要求能独立完成架构、部署、开发、运维全流程，支撑远程控船，熟练 Java/Spring Boot。")
    text = ("我是孙文昆，看到贵司要做无人船智能平台，我参与过 Java 后端开发，"
            "能独立完成 Spring Boot 服务搭建。")
    g = _greet(profile, job, text)
    assert g.source == "ai", g.reject_reason

    认领 = ("我是孙文昆，看到贵司要做无人船智能平台，我参与过 Java 后端开发。"
            "主导过远程控船功能。")
    g2 = _greet(profile, job, 认领)
    assert g2.source == "template" and "远程控船" in g2.reject_reason, (g2.source, g2.reject_reason)


def test_microservice_not_done_is_contradiction(profile):
    """11-14 平台第 4 条：JD 要「微服务架构」，招呼写「我没做过这块，但在 Spring Cloud 上有经验」。

    「微服务」必须留在矛盾词表里（不能因为 戊 就把它放掉）：宾语写成具体技能时照常判死，
    只有含糊宾语「这块」才走切除。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    job = Job(platform="boss", job_id="m1", title="数字科技大厂｜Java 后端研发 12-36 万", company="奕绅")
    text = ("我是孙文昆，看到贵司要做微服务架构，我没做过这块，但在Spring Cloud和Spring Boot上有经验，"
            "参与了日本某大型银行手机银行「目标储蓄计划」核心模块开发。")
    g = _greet(profile, job, text)
    assert g.source == "ai" and g.self_negation == 1, g.reject_reason

    具体 = ("我是孙文昆，看到贵司要做微服务架构，我没做过微服务，但在Spring Cloud和Spring Boot上有经验，"
            "参与了日本某大型银行手机银行「目标储蓄计划」核心模块开发。")
    g2 = _greet(profile, job, 具体)
    assert g2.source == "template" and "自相矛盾" in g2.reject_reason, g2.reject_reason



# ---- 乙补：数字挂错来源（11-14 平台实发：Cursor 移行被挂上 Selenium 的 40%）----

def test_misattributed_number_falls_back(profile):
    """验证 misattributed number falls back 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    job = Job(platform="boss", job_id="x40", title="高级Java开发工程师", company="金千枝软件技术")
    text = ("我是孙文昆，看到贵司要做系统移行，我主导过使用 Cursor AI Agent 完成系统移行，"
            "减少测试工时约 40%。")
    g = _greet(profile, job, text)
    assert g.source == "template"
    assert "挂错来源" in g.reject_reason


def test_number_with_source_words_passes(profile):
    """负对照：40% 与来源词「回归测试/工时」同句出现＝真经历，不许拦。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    job = Job(platform="boss", job_id="x41", title="Java后端工程师", company="某公司")
    text = ("我是孙文昆，看到贵司要做Java后端开发，我主导 Selenium 脚本维护平台，"
            "减少回归测试约 40% 工时。")
    g = _greet(profile, job, text)
    assert g.source == "ai", g.reject_reason


def test_japanese_project_not_done_is_contradiction(profile):
    """11-16 平台第 3 条：对「对日软件开发项目」说「没做过这块」——档案里有对日经历（锚点词表）。

    戊 之后含糊宾语切掉成稿；把宾语换成「对日项目」这个档案里真有的经历 ⇒ 照常判死。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    job = Job(platform="boss", job_id="jp1", title="Java", company="上海网擎")
    text = ("我是孙文昆，看到贵司要做对日软件开发项目，我没有做过这块，但在Java后端开发上有经验，"
            "参与了日本某大型银行手机银行「目标储蓄计划」核心模块开发。")
    g = _greet(profile, job, text)
    assert g.source == "ai" and g.self_negation == 1, g.reject_reason
    assert "没做过" not in g.text, g.text

    具体 = ("我是孙文昆，看到贵司要做对日软件开发项目，我没做过对日项目，但在Java后端开发上有经验，"
            "参与了日本某大型银行手机银行「目标储蓄计划」核心模块开发。")
    g2 = _greet(profile, job, 具体)
    assert g2.source == "template" and "自相矛盾" in g2.reject_reason, g2.reject_reason



def test_new_domain_not_done_still_passes(profile):
    """负对照：档案里没有的域（IoT）说没做过不拦。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    job = Job(platform="boss", job_id="jp2", title="Java高级框架开发工程师", company="乔安")
    text = ("我是孙文昆，看到贵司要做物联网领域关键技术研究和技术预研，我没有做过这块，"
            "但在Java和Spring Cloud上有丰富经验，主导过Selenium脚本维护平台，减少回归测试约40%工时。")
    g = _greet(profile, job, text)
    assert g.source == "ai", g.reject_reason


def test_jd_term_after_another_clause_is_caught(profile):
    """11-16 平台第 2 条：「…主导过 Cursor AI Agent 完成系统移行，涉及 SMPP 协议对接」——JD 独有的
    「SMPP 协议对接」被挂到移行后面。丙必须扫到夹着英文的那个片段。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    job = Job(platform="boss", job_id="smpp", title="Java 后端开发（短信网关 / SMPP 方向）",
              company="上海海万信息科技", description="负责短信网关 / SMPP协议对接，Java 后端开发。")
    text = ("我是孙文昆，看到贵司要做SMPP协议相关功能开发，我没有做过这块，但在Java + Go的微服务开发上有经验，"
            "主导过Cursor AI Agent完成系统移行，涉及SMPP协议对接。")
    g = _greet(profile, job, text)
    assert g.source == "template"
    assert "JD" in g.reject_reason


# ---- B 档（11-17 用户选）：被拒后带原因重问一次，模板不发送 ----

class RetryAI:
    enabled = True

    def __init__(self, texts):
        """初始化测试替身或辅助对象。

        Args:
            self: 当前测试类实例。
            texts: 待解析或待校验的文本集合。
        """
        self.texts = list(texts)
        self.calls = []

    def write_greeting(self, job, match, extra_rules=""):
        """实现测试替身的 write_greeting 方法。

        Args:
            self: 当前测试类实例。
            job: 被测职位数据。
            match: 规则匹配得到的职位结果。
            extra_rules: 追加到提示词的规则文本。
        """
        self.calls.append(extra_rules)
        return self.texts.pop(0)


_BAD = "您好，我是孙文昆，看到这个岗位，方便聊聊吗？"  # 缺技能原词 ⇒ 被校验拒
_GOOD = "我是孙文昆，看到贵司要做Java后端开发，我有丰富经验，主导过日本某大型银行手机银行「目标储蓄计划」核心模块开发。"


def test_rejected_greeting_is_retried_once_with_reason(profile):
    """验证 rejected greeting is retried once with reason 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    ai = RetryAI([_BAD, _GOOD])
    g = build_greeting(ai, profile, make_job(), make_match(), 120)
    assert g.source == "ai"
    assert len(ai.calls) == 2, "被拒后必须重问一次"
    assert ai.calls[0] == "" and "上一稿被校验拒绝" in ai.calls[1], "重问要把拒绝原因带回去"


def test_retry_still_bad_falls_back_to_template(profile):
    """验证 retry still bad falls back to template 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    ai = RetryAI([_BAD, _BAD])
    g = build_greeting(ai, profile, make_job(), make_match(), 120)
    assert g.source == "template"
    assert len(ai.calls) == 2, "只重问一次，不无限重试"


def test_good_first_try_is_not_retried(profile):
    """验证 good first try is not retried 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    ai = RetryAI([_GOOD])
    g = build_greeting(ai, profile, make_job(), make_match(), 120)
    assert g.source == "ai" and len(ai.calls) == 1


def test_rescued_retry_records_the_first_rejection(profile):
    """重问救回来的那一次必须留下首探被拒的原因——否则 12 次拒绝在磁盘上等于没发生过。

    11-17 现读：桥 stdout 今天 12 次「带原因重问一次」，而流水里 `source=ai` 且带原因的＝0 条
    ⇒ 从流水算的"回退率 38.2%"只是模板最终率，守卫真实拒绝率是 73.5%。
    两格断言各挡一种谎：① 救回却不记（这一格的红）；② 记错地方——把原因塞进 `reject_reason`
    会让 `audit_run` H3 与 `preflight` P9 把"成功的岗"数成"回退的岗"。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    ai = RetryAI([_BAD, _GOOD])
    g = build_greeting(ai, profile, make_job(), make_match(), 120)
    assert g.source == "ai"
    assert g.retried_reason, "重问成功却不记首探原因 ⇒ 盲区还在"
    assert g.retried_head.startswith("您好，我是孙文昆"), repr(g.retried_head)
    assert g.reject_reason == "", "没回退模板就不许占用 `reject_reason`（H3/P9 按那格数模板回退）"


def test_first_try_success_leaves_retry_fields_empty(profile):
    """负对照：一次过的岗位这两格必须是空的——不是"只要走了招呼语腿就恒写"。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    ai = RetryAI([_GOOD])
    g = build_greeting(ai, profile, make_job(), make_match(), 120)
    assert g.source == "ai" and len(ai.calls) == 1
    assert g.retried_reason == "" and g.retried_head == ""


# ---- 第 6 号（11-17 夜监控 --send 查出）：首探之前就按岗说明"别写没做过" ----

class RecordAI:
    """记下每次调用收到的 `extra_rules`，用来验"提醒确实带上了"与"没提醒时确实没带"。"""
    enabled = True

    def __init__(self, texts):
        """初始化测试替身或辅助对象。

        Args:
            self: 当前测试类实例。
            texts: 待解析或待校验的文本集合。
        """
        self.texts = list(texts)
        self.rules = []

    def write_greeting(self, job, match, extra_rules=""):
        """实现测试替身的 write_greeting 方法。

        Args:
            self: 当前测试类实例。
            job: 被测职位数据。
            match: 规则匹配得到的职位结果。
            extra_rules: 追加到提示词的规则文本。
        """
        self.rules.append(extra_rules)
        return self.texts.pop(0)


def _job_with(desc: str) -> Job:
    """提供 _job_with 辅助逻辑。

    Args:
        desc: 待校验的描述文本。
    """
    return Job(platform="boss", job_id="pre-1", title="Java 后端开发工程师", company="示例科技",
               salary="25-35K", description=desc)


def test_pre_rules_injected_when_job_demands_a_profiled_skill(profile):
    """JD 要的正是档案里有的技能 ⇒ 首探就得带上"不许写没做过"（本场 3 条最终回退是这一类）。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    ai = RecordAI([_GOOD])
    g = build_greeting(ai, profile, _job_with("负责电商交易系统，要做 Java 微服务架构设计。"),
                       make_match(), 120)
    assert g.source == "ai"
    assert len(ai.rules) == 1, "不该多问一次"
    assert "不许出现" in ai.rules[0] and "Java" in ai.rules[0], ai.rules[0]


def test_pre_rules_not_injected_when_domain_absent(profile):
    """负对照：档案里确实没有的领域（Web3）不许被一刀切注入——那种岗位**应该**能说没做过。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    ai = RecordAI([_GOOD])
    build_greeting(ai, profile, _job_with("负责区块链方向后端，需要 Web3 钱包服务经验。"),
                   make_match(), 120)
    assert ai.rules == [""], f"不该注入却注入了：{ai.rules}"


def test_offtopic_draft_still_gets_its_retry(profile):
    """白名单的另一半：跑题档（历史 8 块重问救回 4 块）**照旧重问**，别把省时间省到能救回的那档上。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    跑题 = "我是孙文昆，看到贵司要做支付网关，我有 Java 后端经验，主导过 Oracle→PostgreSQL 数据库迁移。"
    ai = RecordAI([跑题, _GOOD])
    g = build_greeting(ai, profile, _job_with("负责支付渠道对接与网关建设。"), make_match(), 120)
    assert len(ai.rules) == 2, f"跑题档该重问一次，实际 {len(ai.rules)} 次"
    assert "数据库迁移亮点" in ai.rules[1], ai.rules[1][:80]
    assert g.source == "ai" and g.retried_reason.startswith("复用了与本岗无关"), g.retried_reason


def test_jd_only_claim_gets_targeted_retry(profile):
    """验证 jd only claim gets targeted retry 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    岗位 = _job_with("负责无人船智能平台，支撑 APP、遥控器、无人船通信和远程控船。")
    坏稿 = ("我是孙文昆，看到贵司要做无人船智能平台，我没做过这块，但在 Java 和 Spring Boot 上有经验，"
            "主导过使用 Spring Boot 搭建后端服务，支撑多端通信和远程控船功能。")
    好稿 = ("我是孙文昆，看到贵司要做无人船智能平台，我在 Java 和 Spring Boot 上有经验，"
            "主导过 Selenium 脚本维护平台，减少回归测试约 40% 工时。")
    ai = RetryAI([坏稿, 好稿])
    g = build_greeting(ai, profile, 岗位, make_match(), 120)
    assert len(ai.calls) == 2, "JD 独有业务档应定向重问一次"
    assert "第二句禁止出现任何 JD 业务词" in ai.calls[1], ai.calls[1]
    assert g.source == "ai" and g.retried_reason.startswith("把 JD 里的「"), (g.source, g.retried_reason)


def test_unsupported_number_gets_targeted_retry(profile):
    """验证 unsupported number gets targeted retry 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    坏稿 = "我是孙文昆，看到贵司要做 Java 后端，我有丰富经验，主导过 Spring Cloud 微服务，提升系统性能 20%。"
    好稿 = ("我是孙文昆，看到贵司要做 Java 后端，我有丰富经验，"
            "主导过日本某大型银行手机银行「目标储蓄计划」核心模块开发。")
    ai = RetryAI([坏稿, 好稿])
    g = build_greeting(ai, profile, make_job(), make_match(), 120)
    assert len(ai.calls) == 2, "档案外数字档应定向重问一次"
    assert "删掉所有数字" in ai.calls[1], ai.calls[1]
    assert g.source == "ai" and "档案里没有的数字" in g.retried_reason, (g.source, g.retried_reason)


def test_targeted_retry_still_bad_falls_back_without_relaxing_guard(profile):
    """验证 targeted retry still bad falls back without relaxing guard 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    坏稿 = "我是孙文昆，看到贵司要做 Java 后端，我有丰富经验，主导过 Spring Cloud 微服务，提升系统性能 20%。"
    ai = RetryAI([坏稿, 坏稿])
    g = build_greeting(ai, profile, make_job(), make_match(), 120)
    assert len(ai.calls) == 2, "只重问一次，不无限重试"
    assert g.source == "template" and "档案里没有的数字" in g.reject_reason, (g.source, g.reject_reason)


def test_pre_rules_do_not_weaken_the_contradiction_guard(profile):
    """带上提醒也**不放松守卫**：矛盾档照样先被判死——戊 是在判死之后切句子，不是把闸关掉。

    三件事一起断：① 提示词没把检查关掉（切除发生 ⇒ 证明守卫先响过）；
    ② **不重问**（历史 6 块 0 块救回，多问一次只是多烧 40-212 秒）⇒ 模型只被调用 1 次；
    ③ 发出去的正文里不再有自我否定。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    矛盾 = ("我是孙文昆，看到贵司要做 Java 微服务，我没做过这块，"
            "但在 Spring Cloud 上有经验，主导过统一 API 规范与技术文档。")
    ai = RecordAI([矛盾, _GOOD])
    g = build_greeting(ai, profile, _job_with("负责交易系统，要做 Java 微服务架构。"), make_match(), 120)
    assert g.source == "ai" and g.self_negation == 1, f"切除没生效：{g.reject_reason}"
    assert "没做过" not in g.text, g.text
    assert len(ai.rules) == 1, f"矛盾档不该再重问，实际调用 {len(ai.rules)} 次"



def test_demands_profile_skills_picks_only_present_terms(profile):
    """验证 demands profile skills picks only present terms 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    from jobbot.greeting import demands_profile_skills

    有 = demands_profile_skills(_job_with("要做 Java 微服务与 Selenium 自动化。"), profile)
    assert "Java" in 有 and "Selenium" in 有, 有
    无 = demands_profile_skills(_job_with("需要 Web3 与 Rust 经验。"), profile)
    assert 无 == [], 无
    # 「后端开发」这枚通用词仍在排除表里（11-14 那条裁定）：它命中得太宽，不能触发提醒
    assert demands_profile_skills(_job_with("负责后端开发工作。"), profile) == []


# ---- 丙（11-18 点档）：涉 AI 的岗，首探就把档案里那两条 AI 素材点名 ----

# 涉 AI 的岗要**过了 `_ai_project_missing`** 的正文才是一次成稿：`_GOOD` 没写 AI 项目，
# 拿它配 AI 岗会让夹具自己多问一轮（IndexError 长得像生产 bug，11-07 那把错尺的翻版）。
_GOOD_AI = ("我是孙文昆，看到贵司要做大模型应用后端，我用 Cursor AI Agent 完成过系统移行，"
            "在 Java 后端开发上有经验。")


def test_pre_ai_named_when_job_mentions_ai(profile):
    """JD 涉 AI ⇒ 首探就带上 Cursor/Qoder 那两条档案原词（本场这一档 9 行拒绝、最大单档）。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    ai = RecordAI([_GOOD_AI])
    g = build_greeting(ai, profile, _job_with("负责大模型应用的后端服务，需要 Spring Boot 与接口设计。"),
                       make_match(), 120)
    assert g.source == "ai" and len(ai.rules) == 1, f"不该多问一次：{len(ai.rules)} 次"
    assert "Cursor" in ai.rules[0] and "Qoder" in ai.rules[0], ai.rules[0]


def test_pre_ai_absent_when_job_has_no_ai(profile):
    """负对照：不涉 AI 的岗不许被塞 AI 素材（否则每条招呼语都在讲 AI＝跑题制造机）。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    # 这一句既要**不含 AI 字样**、也要**不点名任何档案技能**（否则第 6 号那段会正当注入，
    # 负对照就变成在判"两段都不许出现"——11-06 那把"动了别的臂"的错尺的同类）
    ai = RecordAI([_GOOD])
    build_greeting(ai, profile, _job_with("负责团队日常事务协调，要求沟通能力强、能抗压。"), make_match(), 120)
    assert ai.rules == [""], f"这岗既没提 AI、也没要档案里的技能，却带上了按岗说明：{ai.rules}"


def test_pre_ai_missing_project_gets_targeted_retry_without_weakening_guard(profile):
    """带上提醒也不放松守卫：首探没写 AI 项目照样判死，二稿定向重问通过后才收。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    ai = RecordAI([_GOOD, _GOOD_AI])
    g = build_greeting(ai, profile, _job_with("负责大模型应用的后端服务，需要 Spring Boot。"),
                       make_match(), 120)
    assert "Cursor" in ai.rules[0], "首探那段没带 AI 素材点名"
    assert len(ai.rules) == 2, f"缺 AI 项目档应定向重问一次，实际调用 {len(ai.rules)} 次"
    assert "正文第二句必须原样写" in ai.rules[1], ai.rules[1]
    assert g.source == "ai" and "AI 项目" in g.retried_reason, (g.source, g.retried_reason)
    assert g.reject_reason == "", "救回后不许再占最终回退原因"


def test_both_notes_compose(profile):
    """两条按岗说明同时命中（档案里有的技能＋涉 AI）时，两段都要在首探里，且不互相吃掉。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    ai = RecordAI([_GOOD_AI])
    build_greeting(ai, profile, _job_with("要做 Java 微服务架构，并参与大模型应用的后端服务。"),
                   make_match(), 120)
    首探 = ai.rules[0]
    assert "不许出现" in 首探 and "Java" in 首探, 首探[:120]
    assert "Cursor" in 首探 and "Qoder" in 首探, 首探[:120]


# ---- 第 24 号（#80 之后剩下的那一小步）：档案词带空格、正文不带空格 ⇒ 比较前要归一化 ----

def test_alias_skill_with_space_is_still_a_contradiction(profile):
    """11-18 平台原句（途游游戏）：档案已写「AI 辅助编程」，正文写「AI辅助编程」⇒ 旧比较器看不见。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    from jobbot.greeting import _contradictory_not_done

    真句 = ("我是孙文昆，看到贵司要做AI辅助编程，我没做过这块，"
            "但在Cursor AI Agent上做过系统移行，优化了部分性能。")
    assert _contradictory_not_done(真句, profile) is True, "带空格的档案词应当仍算命中"
    带空格 = 真句.replace("AI辅助编程", "AI 辅助编程")
    assert _contradictory_not_done(带空格, profile) is True, "两种写法都要拦，不许只认一种"


def test_alias_skill_negative_control_unlisted_domain(profile):
    """负对照：档案真没有的域（区块链智能合约）说「没做过」是诚实，不许被归一化顺手扩大成误杀。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    from jobbot.greeting import _contradictory_not_done
    assert _contradictory_not_done(
        "我是孙文昆，看到贵司要做区块链智能合约，我没做过这块，但在 Java 后端上有经验，主导过 Selenium 平台。",
        profile) is False


def test_skill_membership_ignores_spaces(profile):
    """`未包含任何简历技能` 也吃这一步：正文写「AI辅助编程」而档案是「AI 辅助编程」时该算命中。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    from jobbot.greeting import validate_greeting
    from jobbot.models import Job
    正文 = "我是孙文昆，看到贵司要做结算清分，我在AI辅助编程上有实践经验，用 Spring Boot 做过订单服务。"
    ok, _文, 原因 = validate_greeting(正文, profile, Job(platform="boss", job_id="k1",
                                                      title="Java后端", company="某司"), 140, 30)
    assert ok is True, f"含档案技能（只差一个空格）却被判不含：{原因}"


def test_should_retry_whitelist_is_the_link_to_the_length_bucket(profile):
    """白名单必须接住生产校验器给出的前缀，且只放行可定向重问的档位。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    from jobbot.greeting import RETRY_WHITELIST, _too_long_reason, should_retry, validate_greeting
    from jobbot.models import Job

    assert should_retry(_too_long_reason(131, 120, 120)), \
        "长度档接不上白名单 ⇒ 超窗稿从此不重问、只剩回退模板（第 20 号的甲就白做了）"

    岗 = Job(platform="boss", job_id="link-1", title="Java后端", company="某司",
             description="负责 Java 后端与 Spring Boot 微服务开发")
    # 一句档案技能原词都不提（"后端开发"本身是档案技能 ⇒ 第一版写「看到贵司要做后端开发」被它抢先命中，
    # 校验放过、这一格就恒假；现读 29 枚技能逐个避开）
    没技能 = "我是孙文昆，看到贵司在招人，我学习速度快，能和同事配合把交付做好。"
    ok, _文, 原因 = validate_greeting(没技能, profile, 岗, 120, 30)
    assert ok is False, f"夹具没能触发拒绝：{原因}"
    assert 原因 == "未包含任何简历技能", f"触发的不是那一档：{原因}"
    assert should_retry(原因), f"生产给的这句拒绝接不上白名单，重问会静默停：{原因}"

    for 可重问 in ("把 JD 里的「远程控船」写成自己的经历",
                   "第一人称职责主张没有档案依据（把 JD 职责写成自己的经历）",
                   "正文含档案里没有的数字「20%」",
                   "数字「40%」没跟档案里的来源词一起出现",
                   "JD 涉 AI 但没体现 AI 项目（回退带 AI 项目的模板）"):
        assert should_retry(可重问), f"这一类最近实跑高频回退，应定向重问一次：{可重问[:28]}"
    for 不救 in ("说「没做过」但 JD 要的正是档案里有的技能（自相矛盾）",
                 "禁止把应聘公司写成雇主", ""):
        assert not should_retry(不救), f"这一档不应重问：{不救[:28]}"
    assert "超过" not in "".join(RETRY_WHITELIST), "别用裸「超过」去匹配，它会抢到别的档"


def test_self_negation_strip_rescues_only_the_rejected_draft(profile):
    """第 28 号（戊，11-19 用户点）：被"自相矛盾"判死的稿切掉那半句再走同一套闸；**能过的稿一个字都不改**。

    三臂各挡一种说谎：
    ① 判死的稿 ⇒ 必须救回成 `source=ai`、`self_negation=1`，且**没有多问一次模型**
       （乙 的历史救回率 0/6，重问＝白烧 200 秒；切除不花模型时间）；
    ② 本来能过的稿（档案确实没有的领域，`PRE_RULES` 自己也允许说"没做过"）⇒ 必须**原样不动**、切=0。
       这一臂挡的是"无条件改写产出"——那等于把诚实的免责声明也一并删掉；
    ③ 宾语是档案里的**具体技能**（「我没做过微服务」）⇒ 矛盾守卫必须照常判死、照常回退模板。
       这一臂挡的是"借切除把缺陷藏起来"，也是这把刀与丁（放宽守卫）的分界。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    被拒 = ("我是孙文昆，看到贵司需要Java和Python开发，我没有做过这块，但在Java后端开发上有经验，"
            "主导过使用Cursor AI Agent完成系统移行，优化了性能。")
    g1 = build_greeting(FakeAI(被拒), profile, make_job(), make_match(), 120)
    assert g1.source == "ai", f"切除后仍回退：{g1.reject_reason}"
    assert g1.self_negation == 1, "动了刀却没留痕 ⇒ 事后分不清是模型变好还是我们改了句子"
    assert "没做过这块" not in g1.text, f"正文里还留着自我否定：{g1.text}"

    能过 = ("我是孙文昆，看到贵司要做鸿蒙原生开发，我没做过这块，但我在Java后端开发上有经验，"
            "主导过使用 Spring Boot 开发功能模块。")
    ai2 = FakeAI(能过)
    g2 = build_greeting(ai2, profile, make_job(), make_match(), 120)
    assert g2.source == "ai" and g2.self_negation == 0, f"不该动的稿被动了：切={g2.self_negation}"
    assert g2.text == 能过, f"本来能过的正文被改写了：{g2.text}"

    g3 = build_greeting(
        FakeAI("我是孙文昆，看到贵司要做微服务治理，我没做过微服务，但在Java后端开发上有经验，"
               "主导过使用Cursor AI Agent完成系统移行。"),
        profile, make_job(), make_match(), 120)
    assert g3.source == "template", "宾语是档案具体技能时不该切，切了＝把缺陷藏起来"
    assert g3.self_negation == 0 and "自相矛盾" in g3.reject_reason, g3.reject_reason


def test_ai_material_tokens_are_generic(tmp_path):
    """第 6 号的直接度量：**取词必须从档案文本现推，既不写死品牌名，也不许把技能表当素材**。

    两臂都是真踩过的形状：
    ① 合成档案写「使用 Blorp AI Agent」⇒ 必须取到 `Blorp`（证明用户以后加一个工具不用改代码）；
    ② 技能表里有「Docker」与「AI Agent」两枚 ⇒ 取词**不许**出现 `Docker`。
       第一版我把 `all_skills` 拼进语料，`… Docker AI Agent AI辅助编程` 这种拼接让 Docker 混了进来，
       于是"正文提了任何英文词"都算点名素材 ⇒ 这枚度量恒真（11-06 那一族）。

    Args:
        tmp_path: pytest 提供的临时目录路径。
    """
    from jobbot.config import load_profile
    from jobbot.greeting import ai_material_named, ai_material_tokens

    档 = tmp_path / "profile.yaml"
    档.write_text(
        "name: 测试\ngender: 男\nage: 40\nyears_experience: 21\nlocation: 大连\nemail: a@b.c\n"
        "target_title: Java后端工程师\nexpected_salary_k: [13, 26]\n"
        "summary: 熟悉 Blorp AI Agent 完成系统移行。\n"
        "highlights:\n  - 熟悉 Blorp AI Agent 的使用方式\n"
        "skills:\n  core: [Java, Spring Boot]\n  familiar: [Docker, AI Agent]\n"
        "experiences: []\neducation: {}\nweaknesses: []\n", encoding="utf-8")
    p = load_profile(档)
    词 = ai_material_tokens(p)
    assert 词 == ("Blorp",), f"取词应当只有 Blorp，实得：{词}"
    assert ai_material_named("我用 Blorp 做过移行，也用 Docker 打过包。", p) == "Blorp"
    assert ai_material_named("我在Java后端开发上有经验。", p) == "", "没点名却报有 ⇒ 分母白涨"
