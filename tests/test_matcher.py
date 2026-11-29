"""验证职位匹配、薪资解码、技能评分与各类硬闸规则。"""

from __future__ import annotations

from dataclasses import replace

import pytest

from jobbot.config import SearchConfig
from jobbot.matcher import (
    AGE_PENALTY,
    EDUCATION_PENALTY,
    LANGUAGE_PENALTY,
    contains_term,
    decode_salary_font,
    merge_ai_score,
    parse_age_cap,
    parse_experience_requirement,
    parse_salary,
    salary_font_conflict,
    salary_is_obfuscated,
    score_job,
    weakness_axes,
)
from jobbot.models import Job


@pytest.fixture
def search():
    """提供 search 测试夹具。"""
    return SearchConfig(
        keywords=("Java",),
        exclude_keywords=("销售", "保险", "实习"),
        salary_range_k=(13, 26),
    )


def make_job(**kwargs) -> Job:
    """提供 make_job 辅助逻辑。

    Args:
        **kwargs: 可变关键字参数。
    """
    data = {
        "platform": "boss",
        "job_id": "j1",
        "title": "Java后端开发工程师",
        "company": "示例科技",
        "salary": "15-25K",
        "location": "大连·高新园区",
        "tags": ["Java", "Spring Boot", "PostgreSQL", "5-10年"],
        "description": "负责 Java 后端开发，使用 Spring Boot 与 PostgreSQL，参与微服务架构设计。",
    }
    data.update(kwargs)
    return Job(**data)


@pytest.mark.parametrize(
    "text, expected",
    [
        ("15-25K", (15, 25)),
        ("15-25K·13薪", (15, 25)),
        ("8千-1.2万", (8, 12)),
        ("8000-12000", (8, 12)),
        ("1.5-2万", (15, 20)),
        ("20K以上", (20, 20)),
        ("\ue032\ue035-\ue033\ue036K", (14, 25)),  # BOSS 字体：1 4 - 2 5 K
        ("\ue038-\ue039K", (7, 8)),                # BOSS 字体：7 - 8 K
        ("面议", None),
        ("", None),
    ],
)
def test_parse_salary(text, expected):
    """验证 parse salary 的预期行为。

    Args:
        text: 待解析或待校验的文本。
        expected: 期望的解析或匹配结果。
    """
    assert parse_salary(text) == expected


@pytest.mark.parametrize(
    "tags, expected",
    [
        (["3-5年"], 5),
        (["5-10年"], 10),
        (["10年以上"], 10),
        (["经验不限"], 0),
        (["应届"], 0),
        ([], None),
    ],
)
def test_parse_experience(tags, expected):
    """验证 parse experience 的预期行为。

    Args:
        tags: 职位标签集合。
        expected: 期望的解析或匹配结果。
    """
    assert parse_experience_requirement(tags, "无") == expected


def test_short_ascii_terms_use_word_boundaries():
    """验证 short ascii terms use word boundaries 的预期行为。"""
    assert contains_term("谷歌 Google 后端", "Go") is False
    assert contains_term("Go 语言后端", "Go") is True
    assert contains_term("JavaScript 前端", "Java") is False
    assert contains_term("Java 后端", "Java") is True


def test_strong_job_scores_high(profile, search):
    """验证 strong job scores high 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    result = score_job(make_job(), profile, search, "大连")
    assert result.score >= 85
    assert not result.skipped
    assert "Java" in result.matched_skills
    assert "PostgreSQL" in result.matched_skills
    assert any("薪资" in reason for reason in result.reasons)


def test_excluded_keyword_is_skipped(profile, search):
    """验证 excluded keyword is skipped 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    result = score_job(make_job(title="销售代表", description="销售岗位"), profile, search, "大连")
    assert result.skipped
    assert result.score == 0
    assert "排除词" in result.reasons[0]


def test_exclude_keyword_lives_in_identity_fields_not_the_jd(profile, search):
    """排除词只看标题/公司名/标签，不看职位正文（11-04 平台实跑那两条福利条款的凭据）。

    两半各挡一种错：
      - 正文里写「保险齐全/健康保险」的纯 Java 岗**不许**被跳过（否则一场白丢两条真岗位）；
      - 标题或公司名真含排除词的**仍要**被跳过（否则这条闸被悄悄关掉）。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    welfare = make_job(
        title="cobol/Java开发工程师",
        company="大连连英弘计算机技术",
        salary="18-22K",
        description="福利： 1、交通费用实销 2、保险齐全 3、每年免费社员旅行 5、首次赴日机票报销",
    )
    kept = score_job(welfare, profile, search, "大连")
    assert not kept.skipped
    assert kept.score == 61  # 夹具岗位（标签比平台那条少）抹掉正文后现算的分数；真 payload 那档是 77
    assert kept.score >= 60  # 60 = defaults.min_score 那一档，福利条款写「保险」不该把纯 Java 岗打成 0

    for bad in (make_job(title="保险理赔专员"), make_job(company="某保险经纪有限公司")):
        hit = score_job(bad, profile, search, "大连")
        assert hit.skipped
        assert hit.score == 0
        assert "排除词" in hit.reasons[0]


def test_excluded_company_name_blocks_exact_and_suffixed_names(profile, search):
    """验证 excluded company name blocks exact and suffixed names 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    configured = replace(search, exclude_companies=("科悦国际",))
    for company in ("科悦国际", "上海科悦国际科技有限公司"):
        result = score_job(make_job(company=company), profile, configured, "大连")
        assert result.skipped
        assert result.score == 0
        assert result.reasons == ["公司名命中排除词「科悦国际」，主动跳过"]


def test_excluded_company_name_does_not_match_title_jd_or_similar_company(profile, search):
    """验证 excluded company name does not match title jd or similar company 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    configured = replace(search, exclude_companies=("科悦国际",))
    kept = [
        make_job(company="科悦科技"),
        make_job(company="示例科技", title="科悦国际 Java后端开发工程师"),
        make_job(company="示例科技", description="客户是科悦国际，负责 Java 后端开发。"),
    ]
    for job in kept:
        result = score_job(job, profile, configured, "大连")
        assert not result.skipped
        assert not any("公司名命中排除词" in reason for reason in result.reasons)


def test_low_salary_adds_risk(profile, search):
    """验证 low salary adds risk 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    result = score_job(make_job(salary="5-8K"), profile, search, "大连")
    assert any("低于可接受下限" in risk for risk in result.risks)
    assert any("期望 13-26K" in risk for risk in result.risks)


def test_experience_over_candidate_adds_risk(profile, search):
    """验证 experience over candidate adds risk 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    result = score_job(make_job(tags=["25年以上"]), profile, search, "大连")
    assert any("超过候选人" in risk for risk in result.risks)


def test_other_city_is_a_risk(profile, search):
    """验证 other city is a risk 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    result = score_job(make_job(location="北京·朝阳区"), profile, search, "大连")
    assert any("目标城市" in risk for risk in result.risks)


def test_merge_ai_score():
    """验证 merge ai score 的预期行为。"""
    assert merge_ai_score(80, 100) == 92
    assert merge_ai_score(0, 100) == 60
    assert merge_ai_score(100, 0) == 40


@pytest.mark.parametrize(
    "tags, expected",
    [
        (["35岁以下"], 35),
        (["25-35岁"], 35),
        (["年龄不超过40岁"], 40),
        (["45岁以内"], 45),
        (["5-10年"], None),
        ([], None),
    ],
)
def test_parse_age_cap(tags, expected):
    """验证 parse age cap 的预期行为。

    Args:
        tags: 职位标签集合。
        expected: 期望的解析或匹配结果。
    """
    assert parse_age_cap(tags, "无") == expected


def test_weakness_axes_cover_the_three_supplement_items(profile):
    """验证 weakness axes cover the three supplement items 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    assert weakness_axes(profile.weaknesses) == {"age", "education", "language"}


def scored(job, profile, search, weaknesses):
    """提供 scored 辅助逻辑。

    Args:
        job: 被测职位数据。
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
        weaknesses: 候选人弱点列表。
    """
    from dataclasses import replace

    return score_job(job, replace(profile, weaknesses=weaknesses), search, "大连")


def test_clean_job_gets_no_weakness_risk(profile, search):
    """验证 clean job gets no weakness risk 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    result = score_job(make_job(), profile, search, "大连")
    assert not [risk for risk in result.risks if "劣势" in risk]


def test_age_cap_below_candidate_is_penalized(profile, search):
    """验证 age cap below candidate is penalized 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    job = make_job(tags=["Java", "35岁以下"])
    off = scored(job, profile, search, ())
    on = scored(job, profile, search, profile.weaknesses)
    assert on.score == off.score - AGE_PENALTY
    assert any("劣势：年龄" in risk and "42" in risk for risk in on.risks)


def test_age_cap_at_or_above_candidate_costs_nothing(profile, search):
    """验证 age cap at or above candidate costs nothing 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    job = make_job(tags=["Java", "45岁以下"])
    on = scored(job, profile, search, profile.weaknesses)
    assert not [risk for risk in on.risks if "劣势：年龄" in risk]


def test_fulltime_or_degree_requirement_is_penalized(profile, search):
    """验证 fulltime or degree requirement is penalized 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    job = make_job(description="全日制本科及以上学历并持有学位证，负责 Java 后端与 PostgreSQL 优化工作。")
    off = scored(job, profile, search, ())
    on = scored(job, profile, search, profile.weaknesses)
    assert on.score == off.score - EDUCATION_PENALTY
    assert any("劣势：学历" in risk for risk in on.risks)


def test_fluent_language_requirement_is_penalized(profile, search):
    """验证 fluent language requirement is penalized 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    job = make_job(description="英语流利，需与海外团队电话会议，负责 Java 后端开发与 SQL 优化。")
    off = scored(job, profile, search, ())
    on = scored(job, profile, search, profile.weaknesses)
    assert on.score == off.score - LANGUAGE_PENALTY
    assert any("劣势：外语" in risk for risk in on.risks)


def test_softened_or_accepted_requirement_is_not_penalized(profile, search):
    """验证 softened or accepted requirement is not penalized 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    cases = [
        make_job(description="负责 Java 后端开发，有日语 N2 者优先，可参与对日项目协作。"),
        make_job(description="非全日制学历也可投递，只要 Java 与数据库经验扎实，能读英文文档。"),
    ]
    for job in cases:
        on = scored(job, profile, search, profile.weaknesses)
        assert not [risk for risk in on.risks if "劣势" in risk], job.description


def test_dropping_an_axis_from_the_doc_stops_the_check(profile, search):
    """验证 dropping an axis from the doc stops the check 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    job = make_job(tags=["Java", "35岁以下"])
    age_only = scored(job, profile, search, ("年龄：42 岁",))
    education_only = scored(job, profile, search, ("学历：非全日制",))
    assert any("劣势：年龄" in risk for risk in age_only.risks)
    assert not [risk for risk in education_only.risks if "劣势" in risk]


@pytest.mark.parametrize(
    "text, expected",
    [
        ("\ue038-\ue039K", True),          # BOSS 平台抓到加密字形
        ("15-25K", False),                 # 正常数字
        ("面议", False),                    # 真的是面议
        ("", False),
        (None, False),
    ],
)
def test_salary_is_obfuscated_detects_private_use_area(text, expected):
    """验证 salary is obfuscated detects private use area 的预期行为。

    Args:
        text: 待解析或待校验的文本。
        expected: 期望的解析或匹配结果。
    """
    assert salary_is_obfuscated(text) is expected


def test_decode_salary_font_maps_pua_glyphs_to_digits():
    """验证 decode salary font maps pua glyphs to digits 的预期行为。"""
    pua = "".join(chr(0xE031 + i) for i in range(10))
    assert decode_salary_font(pua) == "0123456789"
    assert decode_salary_font("\ue032\ue035-\ue033\ue036K") == "14-25K"
    assert decode_salary_font("15-25K") == "15-25K"


def test_decoded_salary_participates_in_scoring(profile, search):
    """验证 decoded salary participates in scoring 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    job = make_job(salary="\ue038-\ue039K")
    result = score_job(job, profile, search, "大连")
    assert parse_salary(job.salary) == (7, 8)
    assert any("薪资上限 8K 低于可接受下限 13K" in risk for risk in result.risks)
    assert not [risk for risk in result.risks if "字体加密" in risk]


def test_unknown_pua_salary_still_reported_as_unreadable(profile, search):
    """验证 unknown pua salary still reported as unreadable 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    job = make_job(salary="\ue050-\ue051K")
    result = score_job(job, profile, search, "大连")
    assert parse_salary(job.salary) is None
    assert any("字体加密" in risk for risk in result.risks)


def test_negotiated_salary_keeps_the_original_wording(profile, search):
    """验证 negotiated salary keeps the original wording 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    job = make_job(salary="面议")
    result = score_job(job, profile, search, "大连")
    assert any("薪资未明确（面议）" in risk for risk in result.risks)
    assert not [risk for risk in result.risks if "字体加密" in risk]


def test_decoded_salary_scores_like_plain_salary(profile, search):
    """验证 decoded salary scores like plain salary 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    decoded = score_job(make_job(salary="\ue032\ue035-\ue033\ue036K"), profile, search, "大连")
    plain = score_job(make_job(salary="14-25K"), profile, search, "大连")
    negotiated = score_job(make_job(salary="面议"), profile, search, "大连")
    assert decoded.score == plain.score > negotiated.score


def test_salary_floor_makes_edge_jobs_a_hit(profile, search):
    """上线贴边算命中：8-12K 在 floor=12 时算命中（+20）；不设 floor（退回期望下限 13K）则被硬拦。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    loose_search = replace(search, salary_floor_k=12)
    job = make_job(salary="8-12K")
    loose = score_job(job, profile, loose_search, "大连")
    strict = score_job(job, profile, search, "大连")
    assert loose.skipped is False
    assert not [risk for risk in loose.risks if "低于可接受下限" in risk]
    assert any("贴边" in reason and "+20" in reason for reason in loose.reasons)
    assert strict.skipped is True
    assert any("低于可接受下限 13K" in risk for risk in strict.risks)


def test_below_floor_salary_is_hard_blocked(profile, search):
    """2026-11-04 决定：上限低于可接受下限（8-10K 对 floor 12K）不进计划、不发送。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    raw = "\ue039-\ue032\ue031K"
    loose_search = replace(search, salary_floor_k=12)
    result = score_job(make_job(salary=raw, salary_raw=raw), profile, loose_search, "大连")
    assert result.skipped is True
    assert result.passed(60) is False
    assert any("薪资上限 10K 低于可接受下限 12K" in risk for risk in result.risks)
    assert result.reasons[0].startswith("薪资上限 10K 低于可接受下限 12K")
    assert 0 < result.score < 60      # 分数照算，只是拦下：事后能看出差多少


def test_salary_floor_only_loosens_never_tightens(profile, search):
    """验证 salary floor only loosens never tightens 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    weird = score_job(make_job(salary="14-18K"), profile, replace(search, salary_floor_k=20), "大连")
    base = score_job(make_job(salary="14-18K"), profile, search, "大连")
    assert weird.score == base.score
    assert any("有交集" in reason for reason in weird.reasons)


def test_salary_font_two_sources_agree_passes(profile, search):
    """验证 salary font two sources agree passes 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    job = make_job(salary="12-18K", salary_raw="\ue032\ue033-\ue032\ue039K")
    assert salary_font_conflict(job) == ""
    result = score_job(job, profile, search, "大连")
    assert not result.skipped
    assert any("有交集" in reason for reason in result.reasons)


def test_salary_font_conflict_is_blocked(profile, search):
    """验证 salary font conflict is blocked 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    job = make_job(salary="56-59K", salary_raw="\ue032\ue033-\ue032\ue039K")
    assert "两套解码不一致" in salary_font_conflict(job)
    result = score_job(job, profile, search, "大连")
    assert result.skipped is True
    assert result.score == 0
    assert any("两套解码不一致" in risk for risk in result.risks)
    assert result.passed(0) is False


def test_salary_font_conflict_inert_without_raw(profile, search):
    """验证 salary font conflict inert without raw 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    with_raw = score_job(make_job(salary="12-18K"), profile, search, "大连")
    empty_raw = score_job(make_job(salary="12-18K", salary_raw=""), profile, search, "大连")
    ascii_raw = score_job(make_job(salary="12-18K", salary_raw="12-18K"), profile, search, "大连")
    assert with_raw.score == empty_raw.score == ascii_raw.score
    assert not (with_raw.skipped or empty_raw.skipped or ascii_raw.skipped)


def test_undecoded_salary_is_not_a_conflict(profile, search):
    """平台实跑形状（2026-11-04）：扩展没解出来时 salary 就是原串，不能当成两套不一致。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    raw = "\ue039-\ue032\ue031K"
    job = make_job(salary=raw, salary_raw=raw)
    assert salary_font_conflict(job) == ""
    result = score_job(job, profile, search, "大连")
    # 本机表能解这版字体：8-10K ⇒ 拦它的是「低于可接受下限」那道硬闸，不是对表冲突。
    assert not [risk for risk in result.risks if "两套解码不一致" in risk]
    assert result.skipped is True
    assert any("低于可接受下限" in risk for risk in result.risks)


def test_shifted_font_base_is_blocked(profile, search):
    """基码平移后本机表会静默给出错区间（真值 12-18K 被表解成 56-5…）；扩展按形状解对了 ⇒ 数字序列不等就该拦。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    job = make_job(salary="12-18K·13薪", salary_raw="\ue036\ue037-\ue036\ue03dK·\ue036\ue038薪")
    conflict = salary_font_conflict(job)
    assert "两套解码不一致" in conflict
    assert "['56', '5', '57']" in conflict and "['12', '18', '13']" in conflict
    assert score_job(job, profile, search, "大连").skipped is True


def test_conflict_ignores_non_digit_differences(profile, search):
    """只比数字序列：空白、`K`、`·13薪` 这类非数字部分两侧渲染不同，不算冲突。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    job = make_job(salary="12-18K", salary_raw="\ue032\ue033 - \ue032\ue039 K")
    assert salary_font_conflict(job) == ""
    assert score_job(job, profile, search, "大连").skipped is False


def test_table_with_no_digits_at_all_is_inert(profile, search):
    """整串都在表的范围外（e050 起）⇒ 本机表没意见，走「未取到」那一档，不报两套不一致。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    job = make_job(salary="12-24K", salary_raw="\ue050\ue051-\ue052\ue053K")
    assert salary_font_conflict(job) == ""


def test_exclude_keywords_in_jd_gates_the_description_hit(profile, search):
    """新那档的三臂：列进来的词连正文一起拦；没列的词仍然不看正文；默认空名单等于全部不看正文。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    import dataclasses

    jd_search = dataclasses.replace(search, exclude_keywords_in_jd=("实习",))
    hit = score_job(
        make_job(title="Java开发工程师", description="团队氛围好，可接受实习期转正，负责核心后端模块"),
        profile,
        jd_search,
        "大连",
    )
    assert hit.skipped
    assert hit.score == 0
    assert "岗位正文命中排除词「实习」" in hit.reasons[0]

    clean = score_job(
        make_job(title="Java开发工程师", description="负责核心交易系统的后端开发与性能优化"),
        profile,
        jd_search,
        "大连",
    )
    assert not clean.skipped

    off = score_job(
        make_job(title="Java开发工程师", description="可接受实习期转正"),
        profile,
        search,  # 夹具里 exclude_keywords_in_jd 是空 ⇒ 同一个词也不该拦
        "大连",
    )
    assert not off.skipped


def test_zero_skill_overlap_with_jd_is_hard_blocked(profile, search):
    """2026-11-04 裁定「要。职位匹配，技能匹配」：JD 已到手却一条技能都不沾 ⇒ 硬拦，不进计划也不发送。

    夹具形状是算出来的，不是随手写的：`_skill_hits` 连标题一起扫，所以标题含 "Java/后端开发" 的岗
    必然至少命中一枚技能、永远到不了这一档。要让它可达，标题必须「过配置方向词闸但不含简历技能词」，
    这里用「服务端工程师」（命中配置里的 `服务端` ⇒ 标题 +15，无一枚技能）。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    job = make_job(
        title="服务端工程师",
        tags=["3-5年", "本科"],
        description=(
            "负责业务系统的日常巡检与故障处置，编写运维脚本与值班手册，"
            "配合项目组完成发布窗口值守，并输出月度可用率报表。"
        ),
    )
    result = score_job(job, profile, search, "大连")
    assert result.matched_skills == []
    assert result.skipped is True
    assert any("一条都没重合" in reason and "硬拦" in reason for reason in result.reasons)
    # 这一档规则分最高 56（15+20+10+8+3），单看 60 分闸本来就拦得住；但 60/40 合并分会把它抬到 64——
    # 「精排抬不抬得动」取决于 `make_ai_score` 那句早退与合并层的 `and not match.skipped`（第四十九批补的），
    # 所以这里断言的是「这条岗在判据层必须靠硬闸被否」，不是靠分数刚好不够。
    assert result.score < 60
    assert merge_ai_score(result.score, 75) >= 60
    assert result.passed(60) is False
    assert result.reasons[0].startswith("本岗位 JD 已到手")


def test_zero_skill_overlap_without_jd_is_not_blocked(profile, search):
    """没拿到 JD 不算「重合度低」：当日真样本 19 条里 14 条压根没正文，那 0 命中是取不到，不是不匹配。

    不看正文就拦，详情面板没换过来的那一场会被整场清空（11-04 下午那场 `stale=8` 正是这个形状）。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    job = make_job(title="服务端工程师", tags=["3-5年", "本科"], description="")
    result = score_job(job, profile, search, "大连")
    assert result.skipped is False
    assert result.matched_skills == []
    assert any("判不了技能重合度" in risk for risk in result.risks)
    assert not any("一条都没重合" in reason for reason in result.reasons)


def test_off_direction_title_is_hard_blocked(profile, search):
    """「职位匹配」那一半：标题既不含目标方向词、也不是工程师序列 ⇒ 硬拦（不需要 JD 也能判，标题一直在）。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    job = make_job(
        title="实施顾问",
        tags=["ERP", "3-5年"],
        description="负责制造业客户的 ERP 上线实施、培训与验收，接受长期在项目现场。",
    )
    result = score_job(job, profile, search, "大连")
    assert result.skipped is True
    assert any("既不含目标方向词也不是工程师序列" in reason and "硬拦" in reason for reason in result.reasons)


def test_title_direction_uses_configured_keywords(profile, search):
    """验证 title direction uses configured keywords 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    from dataclasses import replace

    configured = replace(search, title_keywords=("Go",))
    hit = score_job(make_job(title="Go工程师", tags=["Go"], description="负责 Go 服务开发。"),
                    profile, configured, "大连")
    assert any("配置方向「Go」" in reason for reason in hit.reasons)

    old_hardcoded = score_job(make_job(title="Java开发", tags=["Java"], description="负责 Java 开发。"),
                              profile, configured, "大连")
    assert old_hardcoded.skipped is True
    assert any("既不含目标方向词也不是工程师序列" in reason for reason in old_hardcoded.reasons)


def test_salary_range_uses_search_config(profile, search):
    """验证 salary range uses search config 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    from dataclasses import replace

    configured = replace(search, salary_range_k=(30, 40), salary_floor_k=None,
                         salary_floor_non_local_k=None)
    result = score_job(make_job(title="Java开发", salary="20-29K"),
                       profile, configured, "大连")
    assert result.skipped is True
    assert any("低于可接受下限 30K" in reason for reason in result.reasons)


def test_engineer_series_title_is_not_blocked(profile, search):
    """中间那一档（同序列但偏方向，如「实施工程师」+8）不拦——拦下去的代价与收益不对等。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    job = make_job(
        title="实施工程师",
        tags=["3-5年", "本科"],
        description="负责客户侧系统部署与联调，参与 PostgreSQL 库初始化、接口排障与上线值守。",
    )
    result = score_job(job, profile, search, "大连")
    assert result.skipped is False
    assert any("工程师序列" in reason and "+8" in reason for reason in result.reasons)
    assert any("PostgreSQL" in skill for skill in result.matched_skills)


def test_job_types_blocks_short_term_title(profile, search):
    """2026-11-07 平台日志形状：千壹「Java开发（短期4-6个月）」过闸被发——job_types 声明全职却没接线。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    job = make_job(title="Java开发（短期4-6个月）")
    result = score_job(job, profile, search, "大连")
    assert result.skipped is True
    assert result.score == 0
    assert "短期" in result.reasons[0]
    assert "job_types" in result.reasons[0]


def test_job_types_blocks_part_time_in_tags(profile, search):
    """验证 job types blocks part time in tags 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    job = make_job(tags=["Java", "Spring Boot", "兼职"])
    result = score_job(job, profile, search, "大连")
    assert result.skipped is True
    assert "兼职" in result.reasons[0]


def test_job_types_whitelist_allows_listed_marker(profile, search):
    """验证 job types whitelist allows listed marker 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    allow_short = replace(search, job_types=("全职", "短期"))
    job = make_job(title="Java开发（短期4-6个月）")
    result = score_job(job, profile, allow_short, "大连")
    assert result.skipped is False
    assert result.score > 0


def test_non_local_salary_floor_blocks_below_threshold(profile, search):
    """AGENTS.md：大连以外地区薪资 25K 起。同一份 12-14K 岗位，上海应被 25K 下限硬拦。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    s = replace(search, salary_floor_k=12, salary_floor_non_local_k=25, local_city="大连")
    job = make_job(salary="12-14K")
    result = score_job(job, profile, s, "上海")
    assert result.skipped is True
    assert any("25K" in r for r in result.reasons)


def test_non_local_salary_floor_allows_range_containing_threshold(profile, search):
    """验证 non local salary floor allows range containing threshold 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    s = replace(search, salary_floor_k=12, salary_floor_non_local_k=25, local_city="大连")
    for salary in ("15-25K", "20-30K", "24-40K"):
        result = score_job(make_job(salary=salary, location="上海·浦东新区"), profile, s, "上海")
        assert result.skipped is False
        assert result.passed(60) is True


def test_local_city_exempt_from_non_local_floor(profile, search):
    """同一份 12-14K 岗位，大连（本城）只按基础下限 12K，不被 25K 拦。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    s = replace(search, salary_floor_k=12, salary_floor_non_local_k=25, local_city="大连")
    job = make_job(salary="12-14K")
    result = score_job(job, profile, s, "大连")
    assert result.skipped is False


def test_non_local_salary_floor_allows_above_threshold(profile, search):
    """验证 non local salary floor allows above threshold 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    s = replace(search, salary_floor_k=12, salary_floor_non_local_k=25, local_city="大连")
    job = make_job(salary="25-30K", location="上海·浦东新区")
    result = score_job(job, profile, s, "上海")
    assert result.skipped is False


def test_education_hard_requirement_blocks(profile, search):
    """验证 education hard requirement blocks 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    job = make_job(description="负责Java后端开发，要求统招全日制本科及以上学历，熟练Java、Spring Boot。")
    result = score_job(job, profile, search, "大连")
    assert result.skipped is True
    assert any("学历" in r and "硬拦" in r for r in result.reasons)


def test_education_non_fulltime_accepted_passes(profile, search):
    """验证 education non fulltime accepted passes 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    job = make_job(description="负责Java后端开发，学历不限，非全日制本科也可，熟练Java、Spring Boot。")
    result = score_job(job, profile, search, "大连")
    assert not any("学历" in r and "硬拦" in r for r in result.reasons)


@pytest.mark.parametrize("level", ["N1", "N2"])
def test_language_hard_requirement_blocks(profile, search, level):
    """验证 language hard requirement blocks 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
        level: 日志级别。
    """
    job = make_job(description=f"负责Java后端开发，要求日语{level}及以上，熟练Java、Spring Boot。")
    result = score_job(job, profile, search, "大连")
    assert result.skipped is True
    assert any("外语" in r and "硬拦" in r for r in result.reasons)


def test_language_softened_passes(profile, search):
    """验证 language softened passes 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    job = make_job(description="负责Java后端开发，日语优先，熟练Java、Spring Boot。")
    result = score_job(job, profile, search, "大连")
    assert not any("外语" in r and "硬拦" in r for r in result.reasons)


def test_english_communication_in_title_blocks(profile, search):
    """11-11 平台真实漏发：标题「（英语可沟通）」必须硬拦（候选人听说不流利）。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    job = make_job(title="JAVA开发工程师（英语可沟通）")
    result = score_job(job, profile, search, "大连")
    assert result.skipped is True
    assert any("外语" in r and "硬拦" in r for r in result.reasons)


def test_english_fluent_jd_blocks_despite_adjacent_preference(profile, search):
    """11-11 平台真实漏发：JD「英语读写流利，（口语可沟通者优先）」——隔壁括号的「优先」不许软化同句硬要求。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    job = make_job(description="负责Java后端，要求英语读写流利，（口语可沟通者优先），熟练Java、Spring Boot。")
    result = score_job(job, profile, search, "大连")
    assert result.skipped is True
    assert any("外语" in r and "硬拦" in r for r in result.reasons)


def test_english_communication_is_preference_does_not_block(profile, search):
    """「英语沟通良好者优先」是偏好、不是硬要求：同小句内的「优先」仍算软化，不硬拦。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    job = make_job(description="英语沟通良好者优先，负责Java后端，熟练Java、Spring Boot。")
    result = score_job(job, profile, search, "大连")
    assert not any("外语" in r and "硬拦" in r for r in result.reasons)


def test_location_mismatch_blocks(profile, search):
    """验证 location mismatch blocks 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    job = make_job(location="成都·高新区")
    result = score_job(job, profile, search, "大连")
    assert result.skipped is True
    assert any("成都" in r and "硬拦" in r for r in result.reasons)


def test_location_match_not_blocked(profile, search):
    """验证 location match not blocked 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    job = make_job(location="大连·甘井子区")
    result = score_job(job, profile, search, "大连")
    assert not any("不在目标城市" in r for r in result.reasons)


@pytest.mark.parametrize(
    "location",
    ["日本·东京", "日本东京", "美国·纽约", "英国·伦敦", "新加坡", "澳大利亚·悉尼", "海外", "境外"],
)
def test_foreign_work_location_hard_blocks(profile, search, location):
    """验证 foreign work location hard blocks 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
        location: 工作地点。
    """
    job = make_job(location=location)
    result = score_job(job, profile, search, "大连")
    assert result.skipped is True
    assert any("地区硬闸" in reason and location in reason for reason in result.reasons)


@pytest.mark.parametrize(
    "description",
    [
        "负责Java后端开发，工作地点：日本东京，熟练Spring Boot。",
        "负责Java后端开发，工作地点：美国纽约，熟练Spring Boot。",
        "负责Java后端开发，办公地点在英国伦敦，熟练Spring Boot。",
        "负责Java后端开发，工作地点：新加坡，熟练Spring Boot。",
        "负责Java后端开发，办公地点在海外，熟练Spring Boot。",
        "负责Java后端开发，需赴日本工作，熟练Spring Boot。",
    ],
)
def test_foreign_work_location_in_description_hard_blocks(profile, search, description):
    """验证 foreign work location in description hard blocks 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
        description: 待校验的职位描述。
    """
    job = make_job(description=description)
    result = score_job(job, profile, search, "大连")
    assert result.skipped is True
    assert any("地区硬闸" in reason for reason in result.reasons)


def test_foreign_assignment_in_title_hard_blocks(profile, search):
    """验证 foreign assignment in title hard blocks 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    job = make_job(title="Java（驻外罗马尼亚-布加勒斯特）", location="北京")
    result = score_job(job, profile, search, "北京")
    assert result.skipped is True
    assert any("地区硬闸" in reason and "驻外" in reason for reason in result.reasons)


def test_foreign_client_or_overseas_team_is_not_work_location(profile, search):
    """验证 foreign client or overseas team is not work location 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    job = make_job(
        location="大连·高新区",
        description="负责Java后端开发，服务日本客户和美国客户，与海外团队协作，熟练Spring Boot。",
    )
    result = score_job(job, profile, search, "大连")
    assert not any("地区硬闸" in reason for reason in result.reasons)


def test_age_cap_hard_blocks(profile, search):
    """验证 age cap hard blocks 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    job = make_job(description="负责Java后端开发，要求35岁以下，熟练Java、Spring Boot。")
    result = score_job(job, profile, search, "大连")
    assert result.skipped is True
    assert any("年龄" in r and "硬拦" in r for r in result.reasons)


def test_education_master_and_first_tier_block(profile, search):
    """11-13：硕士/一本/全日制本科 等门槛，候选人（非全日制、无学位）达不到，硬拦。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    for req in ("要求硕士及以上学历", "统招一本院校本科", "全日制本科及以上"):
        job = make_job(description=f"负责Java后端开发，{req}，熟练Java、Spring Boot。")
        result = score_job(job, profile, search, "大连")
        assert result.skipped is True, req
        assert any("学历" in r and "硬拦" in r for r in result.reasons), req


# ---- 11-13 用户补充的两条漏拦口径 ----

def test_japanese_oral_fluency_blocks(profile, search):
    """「日语口语流利，能与日方客户流畅沟通」必须硬拦（候选人日语仅 N3 可读写、听说困难）。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    job = make_job(description="负责Java后端开发，日语口语流利，能与日方客户流畅沟通，熟练Java、Spring Boot。")
    result = score_job(job, profile, search, "大连")
    assert result.skipped is True
    assert any("外语" in r and "硬拦" in r for r in result.reasons)


def test_japan_client_smooth_talk_blocks_without_japanese_word(profile, search):
    """JD 不出现「日语」二字，只写「能与日方客户流畅沟通」，也要拦。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    job = make_job(description="负责Java后端开发，能与日方客户流畅沟通，熟练Java、Spring Boot。")
    result = score_job(job, profile, search, "大连")
    assert result.skipped is True
    assert any("外语" in r and "硬拦" in r for r in result.reasons)


def test_japanese_readwrite_only_passes(profile, search):
    """负对照：日语仅读写、沟通用中文——这是档案里真能做到的程度，不许误杀。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    job = make_job(description="负责Java后端开发，有对日项目经验，日语仅读写，沟通用中文，熟练Java。")
    result = score_job(job, profile, search, "大连")
    assert not any("外语" in r and "硬拦" in r for r in result.reasons)


def test_zhaosheng_bachelor_blocks(profile, search):
    """「统招本科」必须硬拦（候选人非全日制、无学位证）。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    job = make_job(description="负责Java后端开发，统招本科及以上学历，熟练Java、Spring Boot。")
    result = score_job(job, profile, search, "大连")
    assert result.skipped is True
    assert any("学历" in r and "硬拦" in r for r in result.reasons)


def test_master_degree_hard_blocks_through_score_job(profile, search):
    """用户点名「硕士」：不只正则命中，score_job 必须真判 skipped。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    job = make_job(description="负责Java后端开发，要求硕士及以上学历，熟练Java、Spring Boot。")
    result = score_job(job, profile, search, "大连")
    assert result.skipped is True
    assert any("学历" in r and "硬拦" in r for r in result.reasons)


def test_first_tier_university_hard_blocks_through_score_job(profile, search):
    """用户点名「一本院校以上学历」：score_job 必须真判 skipped。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
        search: 职位搜索与筛选配置。
    """
    job = make_job(description="负责Java后端开发，要求一本院校以上学历，熟练Java、Spring Boot。")
    result = score_job(job, profile, search, "大连")
    assert result.skipped is True
    assert any("学历" in r and "硬拦" in r for r in result.reasons)
