"""验证应用配置、搜索条件、AI 提供方与简历加载及校验规则。"""

from __future__ import annotations

import re

import pytest
import yaml

from jobbot.config import ConfigError, load_config, load_profile
from jobbot.profile_sync import render_profile_js


def _goal_section(text: str, heading: str) -> str:
    """取目标文档里某一节的正文。

    `AGENTS.md` 把「地区／数量」降到了 `###` 三级（上一版目标文档是 `##` 二级），
    切标题必须同时认 `##` 和 `###`——只按 `\n## ` 切会把后面几个 `###` 小节一起吃进来，
    于是城市集合里混进 `BOSS`、`3` 这种噪声，`⊆` 断言会绿着变松（等于没守）。

    Args:
        text: 待解析或待校验的文本。
        heading: 配置小节标题。
    """
    body = re.split(r"\n#{2,3} ", text.split(heading, 1)[1], maxsplit=1)[0]
    return re.sub(r"<!--.*?-->", "", body, flags=re.S)


def test_goal_alignment(cfg, profile):
    """验证 goal alignment 的预期行为。

    Args:
        cfg: 已加载的应用配置。
        profile: 用于匹配与提示词生成的候选人简历。
    """
    goal = (cfg.root / "AGENTS.md").read_text(encoding="utf-8")
    goal_cities = {
        match.group(1).strip()
        for match in re.finditer(r"^-\s*(\S+)\s*$", _goal_section(goal, "### 地区"), re.M)
    }
    goal_limit = int(
        re.search(
            r"^-\s*(\d+)\s*$",
            _goal_section(goal, "### 每个轮次简历发送的数量"),
            re.M,
        ).group(1)
    )
    assert goal_cities

    pc = cfg.platform("boss")
    assert isinstance(pc.enabled, bool)
    assert {city.name for city in pc.search_cities} <= goal_cities
    assert 0 < pc.limit_per_run <= goal_limit
    zhaopin = cfg.platform("zhaopin")
    assert zhaopin.enabled
    assert {city.name for city in zhaopin.search_cities} <= goal_cities
    assert 0 < zhaopin.limit_per_run <= goal_limit
    job51 = cfg.platform("51job")
    assert job51.enabled
    assert {city.name for city in job51.search_cities} <= goal_cities
    assert 0 < job51.limit_per_run <= goal_limit
    assert "通过限速与随机间隔运行减少平台访问限制的发生" in goal
    assert "绕过平台的反爬虫机制" not in goal
    assert cfg.defaults.dedupe_window_days == 7
    assert profile.name == "孙文昆"
    assert profile.years_experience == 21
    assert profile.expected_salary_k == (13, 26)


def test_navigation_interval_defaults_and_validation(cfg, mutate_cfg):
    """验证 navigation interval defaults and validation 的预期行为。

    Args:
        cfg: 已加载的应用配置。
        mutate_cfg: 修改临时配置并返回重新加载结果的函数。
    """
    assert cfg.defaults.min_navigation_interval_seconds == 2
    assert cfg.defaults.max_navigation_interval_seconds == 5

    def invalid(data):
        """提供 invalid 辅助逻辑。

        Args:
            data: 待处理或待修改的数据对象。
        """
        data["defaults"]["min_navigation_interval_seconds"] = 6
        data["defaults"]["max_navigation_interval_seconds"] = 5

    with pytest.raises(ConfigError, match="min_navigation_interval_seconds"):
        mutate_cfg(invalid)


def test_single_city_backward_compat(project):
    """验证 single city backward compat 的预期行为。

    Args:
        project: 复制配置与示例后得到的临时项目目录。
    """
    path = project / "config" / "config.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["platforms"]["boss"].pop("cities", None)
    data["platforms"]["boss"]["city"] = "大连"
    data["platforms"]["boss"]["city_code"] = "101070200"
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    cfg = load_config(path)
    pc = cfg.platform("boss")
    assert [(c.name, c.code) for c in pc.search_cities] == [("大连", "101070200")]


def test_reject_empty_cities(mutate_cfg):
    """验证 reject empty cities 的预期行为。

    Args:
        mutate_cfg: 修改临时配置并返回重新加载结果的函数。
    """
    with pytest.raises(ConfigError, match="cities"):
        mutate_cfg(lambda d: d["platforms"]["boss"].__setitem__("cities", []))


def test_ai_ships_only_local_provider(cfg):
    """验证 ai ships only local provider 的预期行为。

    Args:
        cfg: 已加载的应用配置。
    """
    ai = cfg.ai
    assert ai.enabled
    assert ai.provider == "local"
    assert ai.fallback is None
    # 第二十二批：其余模型整段注释，生效配置里只剩 local（qwen2.5:7b）一个 provider。
    assert set(ai.providers) == {"local"}
    local = ai.providers["local"]
    assert local.enabled is True
    assert local.type == "ollama"
    assert local.model == "qwen2.5:7b"
    assert local.base_url == "http://127.0.0.1:11434"
    assert local.thinking_budget == 0
    assert local.num_ctx == 6144
    assert local.timeout_seconds == 300
    assert ai.scoring_provider is None
    assert ai.scoring_provider_name == "local"
    assert ai.use_for_scoring is True
    assert ai.max_greeting_chars == 120 and ai.min_greeting_chars == 30
    assert local.score_prompt == "" and local.greeting_prompt == ""
    # 精排与招呼统一一个模型：deepseek 不允许出现在生效配置里（只允许留在注释里）。
    assert not [p for p in ai.providers.values() if p.enabled and "deepseek" in p.model]
    assert ai.provider == ai.scoring_provider_name
    assert ai.provider_config("local") is local


def test_commented_providers_parse_when_put_back(mutate_cfg):
    """注释只是从生效配置里撤下；解析器仍要能按老合同读回 online 与带专用提示词的第二个 provider。

    Args:
        mutate_cfg: 修改临时配置并返回重新加载结果的函数。
    """

    def mutate(data):
        """提供 mutate 辅助逻辑。

        Args:
            data: 待处理或待修改的数据对象。
        """
        data["ai"]["providers"]["online"] = {
            "enabled": False,
            "type": "openai",
            "base_url": "https://api.openai.com/v1",
            "model": "gpt-4o-mini",
            "api_key_env": "OPENAI_API_KEY",
            "timeout_seconds": 60,
        }
        data["ai"]["providers"]["local_fast"] = {
            "enabled": False,
            "type": "ollama",
            "model": "qwen3.5:9b",
            "score_prompt": "打分标尺示例：fit=95",
            "greeting_prompt": "只写两句话，第一句以「我是孙文昆，」开头",
        }

    cfg = mutate_cfg(mutate)
    assert cfg.ai.provider == "local"
    online = cfg.ai.providers["online"]
    assert online.enabled is False
    assert online.type == "openai"
    assert online.api_key_env == "OPENAI_API_KEY"
    fast = cfg.ai.providers["local_fast"]
    assert fast.enabled is False and fast.model == "qwen3.5:9b"
    assert "打分标尺示例" in fast.score_prompt and "我是孙文昆，" in fast.greeting_prompt


def test_search_salary_floor_k_shipped(cfg):
    """验证 search salary floor k shipped 的预期行为。

    Args:
        cfg: 已加载的应用配置。
    """
    assert cfg.search.salary_range_k == (13, 26)
    assert cfg.search.salary_floor_k == 12


def test_search_salary_floor_k_absent_keeps_old_behaviour(project):
    """验证 search salary floor k absent keeps old behaviour 的预期行为。

    Args:
        project: 复制配置与示例后得到的临时项目目录。
    """
    path = project / "config" / "config.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["search"].pop("salary_floor_k", None)
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    assert load_config(path).search.salary_floor_k is None


def test_reject_salary_floor_below_one(mutate_cfg):
    """验证 reject salary floor below one 的预期行为。

    Args:
        mutate_cfg: 修改临时配置并返回重新加载结果的函数。
    """
    with pytest.raises(ConfigError, match="salary_floor_k"):
        mutate_cfg(lambda d: d["search"].__setitem__("salary_floor_k", 0))


def test_ai_defaults_when_flags_omitted(project):
    """验证 ai defaults when flags omitted 的预期行为。

    Args:
        project: 复制配置与示例后得到的临时项目目录。
    """
    path = project / "config" / "config.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["ai"].pop("provider", None)
    data["ai"].pop("fallback", None)
    data["ai"]["providers"]["local"].pop("enabled", None)
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    cfg = load_config(path)
    assert cfg.ai.provider == "local"
    assert cfg.ai.fallback is None
    assert cfg.ai.providers["local"].enabled is True


ONLINE_BLOCK = {
    "enabled": False,
    "type": "openai",
    "base_url": "https://api.openai.com/v1",
    "model": "gpt-4o-mini",
    "api_key_env": "OPENAI_API_KEY",
    "timeout_seconds": 60,
}


def test_reject_fallback_to_disabled_provider(mutate_cfg):
    """验证 reject fallback to disabled provider 的预期行为。

    Args:
        mutate_cfg: 修改临时配置并返回重新加载结果的函数。
    """
    def mutate(data):
        """提供 mutate 辅助逻辑。

        Args:
            data: 待处理或待修改的数据对象。
        """
        data["ai"]["providers"]["online"] = dict(ONLINE_BLOCK)
        data["ai"]["fallback"] = "online"

    with pytest.raises(ConfigError, match="fallback"):
        mutate_cfg(mutate)


def test_reject_unknown_ai_provider(mutate_cfg):
    """验证 reject unknown ai provider 的预期行为。

    Args:
        mutate_cfg: 修改临时配置并返回重新加载结果的函数。
    """
    with pytest.raises(ConfigError, match="provider"):
        mutate_cfg(lambda d: d["ai"].__setitem__("provider", "nope"))


def test_reject_unknown_ai_fallback(mutate_cfg):
    """验证 reject unknown ai fallback 的预期行为。

    Args:
        mutate_cfg: 修改临时配置并返回重新加载结果的函数。
    """
    with pytest.raises(ConfigError, match="fallback"):
        mutate_cfg(lambda d: d["ai"].__setitem__("fallback", "nope"))


def test_reject_online_provider_without_key_env(mutate_cfg):
    """验证 reject online provider without key env 的预期行为。

    Args:
        mutate_cfg: 修改临时配置并返回重新加载结果的函数。
    """
    def mutate(data):
        """提供 mutate 辅助逻辑。

        Args:
            data: 待处理或待修改的数据对象。
        """
        data["ai"]["providers"]["online"] = dict(ONLINE_BLOCK, api_key_env="")

    with pytest.raises(ConfigError, match="api_key_env"):
        mutate_cfg(mutate)


def test_reject_bad_ai_provider_type(mutate_cfg):
    """验证 reject bad ai provider type 的预期行为。

    Args:
        mutate_cfg: 修改临时配置并返回重新加载结果的函数。
    """
    def mutate(data):
        """提供 mutate 辅助逻辑。

        Args:
            data: 待处理或待修改的数据对象。
        """
        data["ai"]["providers"]["local"]["type"] = "foo"

    with pytest.raises(ConfigError, match="type"):
        mutate_cfg(mutate)


def test_legacy_flat_ai_config_still_loads(project):
    """验证 legacy flat ai config still loads 的预期行为。

    Args:
        project: 复制配置与示例后得到的临时项目目录。
    """
    path = project / "config" / "config.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["ai"] = {
        "enabled": True,
        "base_url": "https://legacy.test/v1",
        "model": "legacy-model",
        "api_key_env": "LEGACY_KEY",
        "timeout_seconds": 12,
    }
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    cfg = load_config(path)
    provider = cfg.ai.providers["online"]
    assert cfg.ai.provider == "online"
    assert provider.enabled is True
    assert provider.model == "legacy-model"
    assert provider.base_url == "https://legacy.test/v1"
    assert provider.api_key_env == "LEGACY_KEY"
    assert provider.timeout_seconds == 12


def test_relative_paths_resolve_against_project_root(tmp_cfg, project):
    """验证 relative paths resolve against project root 的预期行为。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
        project: 复制配置与示例后得到的临时项目目录。
    """
    assert tmp_cfg.storage.db == (project / "data" / "jobbot.sqlite3").resolve()
    assert tmp_cfg.platform("boss").selectors == (
        project / "config" / "selectors.boss.yaml"
    ).resolve()


def test_reject_zero_run_limit(mutate_cfg):
    """验证 reject zero run limit 的预期行为。

    Args:
        mutate_cfg: 修改临时配置并返回重新加载结果的函数。
    """
    with pytest.raises(ConfigError, match="limit_per_run"):
        mutate_cfg(lambda d: d["platforms"]["boss"].__setitem__("limit_per_run", 0))


def test_reject_unimplemented_platform(mutate_cfg):
    """验证 reject unimplemented platform 的预期行为。

    Args:
        mutate_cfg: 修改临时配置并返回重新加载结果的函数。
    """
    def mutate(data):
        """提供 mutate 辅助逻辑。

        Args:
            data: 待处理或待修改的数据对象。
        """
        data["platforms"]["futurejob"] = {"enabled": True, "city": "大连", "city_code": "1"}

    with pytest.raises(ConfigError, match="尚未实现"):
        mutate_cfg(mutate)


def test_disabled_reserved_platform_is_allowed(mutate_cfg):
    """验证 disabled reserved platform is allowed 的预期行为。

    Args:
        mutate_cfg: 修改临时配置并返回重新加载结果的函数。
    """
    def mutate(data):
        """提供 mutate 辅助逻辑。

        Args:
            data: 待处理或待修改的数据对象。
        """
        data["platforms"]["51job"] = {"enabled": False, "city": "大连", "city_code": "1"}

    cfg = mutate_cfg(mutate)
    assert "51job" in cfg.platforms
    assert not cfg.platforms["51job"].enabled


def test_reject_empty_keywords(mutate_cfg):
    """验证 reject empty keywords 的预期行为。

    Args:
        mutate_cfg: 修改临时配置并返回重新加载结果的函数。
    """
    with pytest.raises(ConfigError, match="keywords"):
        mutate_cfg(lambda d: d["search"].__setitem__("keywords", []))


def test_reject_interval_order(mutate_cfg):
    """验证 reject interval order 的预期行为。

    Args:
        mutate_cfg: 修改临时配置并返回重新加载结果的函数。
    """
    def mutate(data):
        """提供 mutate 辅助逻辑。

        Args:
            data: 待处理或待修改的数据对象。
        """
        data["defaults"]["min_interval_seconds"] = 60
        data["defaults"]["max_interval_seconds"] = 10

    with pytest.raises(ConfigError, match="min_interval_seconds"):
        mutate_cfg(mutate)


def test_reject_score_above_100(mutate_cfg):
    """验证 reject score above 100 的预期行为。

    Args:
        mutate_cfg: 修改临时配置并返回重新加载结果的函数。
    """
    with pytest.raises(ConfigError, match="min_score"):
        mutate_cfg(lambda d: d["defaults"].__setitem__("min_score", 101))


def test_reject_enabled_platform_without_city(mutate_cfg):
    """验证 reject enabled platform without city 的预期行为。

    Args:
        mutate_cfg: 修改临时配置并返回重新加载结果的函数。
    """
    def mutate(data):
        """提供 mutate 辅助逻辑。

        Args:
            data: 待处理或待修改的数据对象。
        """
        boss = data["platforms"]["boss"]
        boss.pop("cities", None)
        boss["city"] = ""
        boss["city_code"] = ""

    with pytest.raises(ConfigError, match="city"):
        mutate_cfg(mutate)


def test_profile_requires_core_skills(project, tmp_cfg):
    """验证 profile requires core skills 的预期行为。

    Args:
        project: 复制配置与示例后得到的临时项目目录。
        tmp_cfg: 临时项目加载出的应用配置。
    """
    path = project / "config" / "profile.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["skills"]["core"] = []
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    with pytest.raises(ConfigError, match="skills.core"):
        load_profile(tmp_cfg.profile_path)


def test_profile_supplement_is_loaded(profile):
    """验证 profile supplement is loaded 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    assert profile.education["note"] == (
        "非全日制专科/本科，学信网可查，有毕业证无学位证。"
        "学历有要求时硬拦，全日制/统招 不投递简历"
    )
    assert any("日语 N3" in item for item in profile.raw["languages"])
    assert any("英语" in item for item in profile.raw["languages"])


def test_profile_weaknesses_is_loaded(profile):
    """验证 profile weaknesses is loaded 的预期行为。

    Args:
        profile: 用于匹配与提示词生成的候选人简历。
    """
    assert len(profile.weaknesses) == 3
    joined = "".join(profile.weaknesses)
    for axis in ("年龄", "学历", "外语"):
        assert axis in joined


def test_weaknesses_match_the_supplement_doc(root, profile):
    """assets/简历补充.md「## 劣势」每加一条，profile.weaknesses 必须同步加一条。

    Args:
        root: 仓库根目录或测试指定的根路径。
        profile: 用于匹配与提示词生成的候选人简历。
    """
    text = (root / "assets" / "简历补充.md").read_text(encoding="utf-8")
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if line.strip() == "## 劣势"), None)
    bullets: list[str] = []
    if start is not None:
        for line in lines[start + 1 :]:
            if line.startswith("## "):
                break
            if line.strip().startswith("- "):
                bullets.append(line.strip())
    assert len(bullets) == len(profile.weaknesses)


def test_extension_profile_carries_the_same_weaknesses(root, profile):
    """验证扩展档案由当前 YAML 生成且仓库模板不携带个人事实。

    Args:
        root: 仓库根目录或测试指定的根路径。
        profile: 用于匹配与提示词生成的候选人简历。
    """
    js = render_profile_js(profile)
    assert '"weaknesses":' in js
    assert f'"note": "{profile.education["note"]}"' in js
    block = js.split('"weaknesses":', 1)[1].split("]", 1)[0]
    assert re.findall(r'"([^"]+)"', block) == list(profile.weaknesses)
    placeholder = (root / "src/jobbot/resources/extension/profile.js").read_text(encoding="utf-8")
    assert "configured: false" in placeholder
    assert profile.name not in placeholder


def test_missing_config_file(tmp_path):
    """验证 missing config file 的预期行为。

    Args:
        tmp_path: pytest 提供的临时目录路径。
    """
    with pytest.raises(ConfigError, match="不存在"):
        load_config(tmp_path / "nope.yaml")


def test_reject_greeting_floor_not_below_ceiling(mutate_cfg):
    """验证 reject greeting floor not below ceiling 的预期行为。

    Args:
        mutate_cfg: 修改临时配置并返回重新加载结果的函数。
    """
    with pytest.raises(ConfigError, match="min_greeting_chars"):
        mutate_cfg(lambda d: d["ai"].__setitem__("min_greeting_chars", 200))


def test_plan_filters_come_from_yaml(cfg):
    """这两条以前只写在扩展里、配置管不到；现在必须能从 YAML 读到。

    Args:
        cfg: 已加载的应用配置。
    """
    assert cfg.search.exclude_title
    assert cfg.search.title_keywords
    assert "大模型" in cfg.search.exclude_title


def test_plan_filter_defaults_come_from_config(mutate_cfg):
    """YAML 删掉这两条时由配置层补默认，并由 plan-url 显式传给扩展。

    Args:
        mutate_cfg: 修改临时配置并返回重新加载结果的函数。
    """
    from urllib.parse import parse_qs, unquote

    from jobbot.cli import build_plan_url

    cfg = mutate_cfg(
        lambda d: (d["search"].pop("exclude_title", None), d["search"].pop("title_keywords", None))
    )
    assert list(cfg.search.exclude_title) == ["大模型", "算法", "AI"]
    assert list(cfg.search.title_keywords) == ["Java", "后端", "服务端"]
    url = build_plan_url(cfg, "boss", "defaults-run")
    parsed = parse_qs(url.split("#", 1)[1], keep_blank_values=True)
    assert unquote(parsed["jobbot_exclude_title"][0]) == "大模型,算法,AI"
    assert unquote(parsed["jobbot_title_keywords"][0]) == "Java,后端,服务端"


def test_exclude_keywords_in_jd_ships_and_parses(cfg):
    """生产配置现读：工作地/身份那六个词进了正文匹配档，岗位/行业类词（销售、保险…）没有。

    Args:
        cfg: 已加载的应用配置。
    """
    got = set(cfg.search.exclude_keywords_in_jd)
    assert {"长期驻外", "驻日本", "赴日", "实习", "在校", "应届"} <= got
    assert not ({"销售", "保险", "教育", "培训讲师", "房产中介"} & got)
    assert got <= set(cfg.search.exclude_keywords)


def test_exclude_keywords_in_jd_can_be_narrowed(mutate_cfg):
    """验证 exclude keywords in jd can be narrowed 的预期行为。

    Args:
        mutate_cfg: 修改临时配置并返回重新加载结果的函数。
    """
    cfg = mutate_cfg(lambda d: d["search"].__setitem__("exclude_keywords_in_jd", ["长期驻外"]))
    assert cfg.search.exclude_keywords_in_jd == ("长期驻外",)


def test_excluded_companies_ship_and_parse(cfg):
    """验证 excluded companies ship and parse 的预期行为。

    Args:
        cfg: 已加载的应用配置。
    """
    assert "科锐国际" in cfg.search.exclude_companies


def test_excluded_companies_default_empty_and_strip_values(mutate_cfg):
    """验证 excluded companies default empty and strip values 的预期行为。

    Args:
        mutate_cfg: 修改临时配置并返回重新加载结果的函数。
    """
    missing = mutate_cfg(lambda d: d["search"].pop("exclude_companies", None))
    assert missing.search.exclude_companies == ()
    configured = mutate_cfg(
        lambda d: d["search"].__setitem__("exclude_companies", [" 科悦国际 ", ""])
    )
    assert configured.search.exclude_companies == ("科悦国际",)
