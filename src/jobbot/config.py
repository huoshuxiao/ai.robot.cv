"""定义配置与简历数据模型，并负责 YAML 加载、校验和路径解析。"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

SUPPORTED_PLATFORMS = {"boss", "zhaopin", "51job"}


class ConfigError(Exception):
    """配置缺失或非法。"""


@dataclass(frozen=True)
class StorageConfig:
    """保存数据库、计划、日报、调试目录和判定流水路径。

    Attributes:
        db: SQLite 数据库路径。
        plans_dir: 投递计划目录。
        reports_dir: 日报目录。
        debug_dir: 调试现场目录。
        verdicts: 判定流水 JSONL 路径。"""
    db: Path
    plans_dir: Path
    reports_dir: Path
    debug_dir: Path
    # 桥每次判定追加一行，平台跑时即使标签页被 BOSS 弄掉也能事后对账。
    verdicts: Path = Path("data/verdicts.jsonl")


@dataclass(frozen=True)
class DefaultsConfig:
    """保存投递限额、评分阈值、随机间隔、浏览器和去重默认值。

    Attributes:
        limit_per_run: 每轮最大投递数量。
        limit_per_day: 每日最大投递数量。
        min_score: 最低通过分数。
        min_interval_seconds: 动作随机间隔最小秒数。
        max_interval_seconds: 动作随机间隔最大秒数。
        min_navigation_interval_seconds: 导航随机间隔最小秒数。
        max_navigation_interval_seconds: 导航随机间隔最大秒数。
        headless: 是否无头运行浏览器。
        page_timeout_seconds: 页面操作超时秒数。
        dedupe_window_days: 同公司同职位去重天数。"""
    limit_per_run: int = 5
    limit_per_day: int = 5
    min_score: int = 60
    min_interval_seconds: float = 20.0
    max_interval_seconds: float = 45.0
    min_navigation_interval_seconds: float = 2.0
    max_navigation_interval_seconds: float = 5.0
    headless: bool = False
    page_timeout_seconds: float = 30.0
    dedupe_window_days: int = 7


@dataclass(frozen=True)
class SearchConfig:
    """保存搜索关键词、薪资、地区、标题及排除规则。

    Attributes:
        keywords: 搜索关键词。
        exclude_keywords: 岗位身份字段排除词。
        salary_range_k: 期望薪资范围，单位 K。
        max_pages: 每个城市和关键词的最大搜索页数。
        job_types: 允许的岗位类型。
        salary_floor_k: 可接受薪资下限调整值。
        salary_floor_non_local_k: 非本地城市的最低薪资 K。
        local_city: 本地城市名称。
        exclude_title: 标题排除词。
        title_keywords: 目标岗位标题关键词。
        exclude_keywords_in_jd: 额外在职位正文中匹配的排除词。
        exclude_companies: 公司排除词。"""
    keywords: tuple[str, ...]
    exclude_keywords: tuple[str, ...]
    salary_range_k: tuple[int, int]
    max_pages: int = 5
    job_types: tuple[str, ...] = ("全职",)
    salary_floor_k: int | None = None
    salary_floor_non_local_k: int | None = None
    local_city: str = "大连"
    exclude_title: tuple[str, ...] = ("大模型", "算法", "AI")
    title_keywords: tuple[str, ...] = ("Java", "后端", "服务端")
    # `exclude_keywords` 的子集：只有列在这里的词才**额外**匹配职位正文（工作地/身份/岗位类，正文里出现即无歧义）
    exclude_keywords_in_jd: tuple[str, ...] = ()
    exclude_companies: tuple[str, ...] = ()


@dataclass(frozen=True)
class AIProviderConfig:
    """保存单个 AI provider 的协议、模型、认证和生成参数。

    Attributes:
        name: provider 名称。
        type: provider 协议类型。
        enabled: 是否启用。
        base_url: 模型服务基础 URL。
        model: 模型名称。
        api_key_env: 保存 API Key 的环境变量名。
        timeout_seconds: 请求超时秒数。
        keep_alive: Ollama 模型驻留时长。
        num_ctx: Ollama 上下文窗口大小。
        thinking_budget: Ollama 思考 token 预算。
        think: 是否启用模型思考。
        score_prompt: 替换默认精排系统提示词的文本。
        greeting_prompt: 替换默认招呼语系统提示词的文本。"""
    name: str
    type: str = "openai"
    enabled: bool = True
    base_url: str = ""
    model: str = ""
    api_key_env: str = ""
    timeout_seconds: float = 30.0
    keep_alive: str = "5m"
    num_ctx: int = 4096
    thinking_budget: int = 512
    think: bool = False
    # 非空则整段替换默认系统提示词：不同模型适合的提示词不一样（实测见 CHANGELOG）
    score_prompt: str = ""
    greeting_prompt: str = ""


def _default_ai_providers() -> dict[str, AIProviderConfig]:
    """创建默认在线 AI provider 配置。

    Returns:
        默认 provider 名称到配置的映射。"""
    return {
        "online": AIProviderConfig(
            name="online",
            type="openai",
            base_url="https://api.openai.com/v1",
            model="gpt-4o-mini",
            api_key_env="OPENAI_API_KEY",
            timeout_seconds=30.0,
        )
    }


@dataclass(frozen=True)
class AIConfig:
    """保存 AI 总开关、provider 选择、回退和招呼语字数配置。

    Attributes:
        enabled: 是否启用。
        provider: provider 名称。
        scoring_provider: 单独使用的精排 provider 名称。
        fallback: 主 provider 不可用时使用的回退 provider。
        providers: provider 名称到配置的映射。
        max_greeting_chars: 招呼语最大字符数。
        min_greeting_chars: 招呼语最小字符数。
        use_for_scoring: 是否启用 AI 精排。"""
    enabled: bool = True
    provider: str = "online"
    scoring_provider: str | None = None
    fallback: str | None = None
    providers: dict[str, AIProviderConfig] = field(default_factory=_default_ai_providers)
    max_greeting_chars: int = 120
    min_greeting_chars: int = 30
    use_for_scoring: bool = True

    def provider_config(self, name: str | None = None) -> AIProviderConfig:
        """按名称返回 provider 配置，未配置时抛出配置错误。

        Args:
            name: provider 名称；为 None 时使用当前选择。

        Returns:
            指定 provider 的配置对象。

        Raises:
            ConfigError: provider 名称不存在。"""
        target = name or self.provider
        if target not in self.providers:
            raise ConfigError(f"未知 AI provider：{target}；已配置：{', '.join(self.providers) or '无'}")
        return self.providers[target]

    @property
    def scoring_provider_name(self) -> str:
        """返回精排 provider 名称，未单独配置时沿用主 provider。

        Returns:
            精排 provider 名称。"""
        return self.scoring_provider or self.provider

    def scoring_provider_config(self) -> AIProviderConfig:
        """返回精排 provider 的配置对象。

        Returns:
            精排 provider 配置对象。"""
        return self.provider_config(self.scoring_provider_name)

    @property
    def selected_provider(self) -> AIProviderConfig:
        """返回当前主 provider 的配置对象。

        Returns:
            主 provider 配置对象。"""
        return self.provider_config()


@dataclass(frozen=True)
class CityConfig:
    """保存平台搜索使用的城市名称和平台代码。

    Attributes:
        name: 城市名称。
        code: 平台城市代码。"""
    name: str
    code: str


@dataclass(frozen=True)
class PlatformConfig:
    """保存单个招聘平台的启用状态、城市、限额和浏览器配置。

    Attributes:
        name: 平台名称。
        enabled: 是否启用。
        city: 默认城市名称。
        city_code: 默认城市平台代码。
        cities: 显式搜索城市列表。
        limit_per_run: 每轮最大投递数量。
        limit_per_day: 每日最大投递数量。
        selectors: 平台选择器 YAML 路径。
        user_data_dir: 浏览器持久化用户目录。
        locale: 浏览器页面语言。
        extra: 平台原始扩展配置。"""
    name: str
    enabled: bool
    city: str = ""
    city_code: str = ""
    cities: tuple[CityConfig, ...] = ()
    limit_per_run: int = 5
    limit_per_day: int = 5
    selectors: Path | None = None
    user_data_dir: Path | None = None
    locale: str = "zh-CN"
    resume_local_name: str = ""
    resume_non_local_name: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def search_cities(self) -> tuple[CityConfig, ...]:
        """返回显式城市列表，或由单城市配置构造的列表。

        Returns:
            平台搜索城市元组，可能为空。"""
        if self.cities:
            return self.cities
        if self.city and self.city_code:
            return (CityConfig(self.city, self.city_code),)
        return ()


@dataclass(frozen=True)
class Profile:
    """保存候选人简历档案及其评分和招呼语所需字段。

    Attributes:
        name: 候选人姓名。
        gender: 性别。
        age: 年龄。
        location: 所在城市。
        email: 联系邮箱。
        years_experience: 从业年限。
        target_title: 目标岗位名称。
        expected_salary_k: 期望薪资范围，单位 K。
        skills_core: 核心技能。
        skills_familiar: 熟悉技能。
        summary: 个人简介。
        highlights: 档案亮点。
        education: 教育经历字典。
        experiences: 工作经历字典序列。
        greeting_style: 招呼语写作风格。
        raw: 原始简历 YAML 数据。
        weaknesses: 年龄、学历或外语等劣势说明。"""
    name: str
    gender: str
    age: int
    location: str
    email: str
    years_experience: int
    target_title: str
    expected_salary_k: tuple[int, int]
    skills_core: tuple[str, ...]
    skills_familiar: tuple[str, ...]
    summary: str
    highlights: tuple[str, ...]
    education: dict[str, Any]
    experiences: tuple[dict[str, Any], ...]
    greeting_style: str
    raw: dict[str, Any]
    # 简历补充.md「## 劣势」：年龄 / 学历 / 外语三类硬短板，评分与招呼语据此收敛。
    weaknesses: tuple[str, ...] = field(default_factory=tuple)

    @property
    def all_skills(self) -> tuple[str, ...]:
        """返回按顺序去重的核心与熟悉技能列表。

        Returns:
            去重后的技能元组。"""
        return tuple(dict.fromkeys((*self.skills_core, *self.skills_familiar)))


@dataclass(frozen=True)
class Config:
    """聚合配置路径、存储、搜索、AI、平台和原始 YAML 数据。

    Attributes:
        path: 主配置文件路径。
        root: 项目根目录。
        profile_path: 简历档案路径。
        storage: 存储路径配置。
        defaults: 默认行为配置。
        search: 职位搜索配置。
        ai: AI 配置。
        platforms: 平台名称到配置的映射。
        raw: 原始主配置 YAML 数据。"""
    path: Path
    root: Path
    profile_path: Path
    storage: StorageConfig
    defaults: DefaultsConfig
    search: SearchConfig
    ai: AIConfig
    platforms: dict[str, PlatformConfig]
    raw: dict[str, Any]

    def enabled_platforms(self) -> list[str]:
        """按配置顺序返回已启用平台名称。

        Returns:
            已启用平台名称列表。"""
        return [name for name, p in self.platforms.items() if p.enabled]

    def platform(self, name: str | None = None) -> PlatformConfig:
        """返回指定平台；未指定时返回首个启用平台。

        Args:
            name: 平台名称；为 None 时返回首个启用平台。

        Returns:
            指定或首个启用的 PlatformConfig。

        Raises:
            ConfigError: 平台不存在或没有任何启用平台。"""
        if name:
            if name not in self.platforms:
                raise ConfigError(f"未知平台：{name}；已配置：{', '.join(self.platforms) or '无'}")
            return self.platforms[name]
        enabled = self.enabled_platforms()
        if not enabled:
            raise ConfigError("没有启用的平台，请在 config.yaml 的 platforms 中开启至少一个")
        return self.platforms[enabled[0]]


def _mapping(value: Any, label: str) -> dict[str, Any]:
    """校验并返回一个映射类型配置值。

    Args:
        value: 待校验或转换的原始值。
        label: 用于错误提示的配置路径标签。

    Returns:
        原映射对象。

    Raises:
        ConfigError: 值不是映射。"""
    if not isinstance(value, dict):
        raise ConfigError(f"{label} 必须是映射（键值对）")
    return value


def _list(value: Any, label: str) -> list[Any]:
    """校验并返回一个列表类型配置值。

    Args:
        value: 待校验或转换的原始值。
        label: 用于错误提示的配置路径标签。

    Returns:
        原列表对象。

    Raises:
        ConfigError: 值不是列表。"""
    if not isinstance(value, list):
        raise ConfigError(f"{label} 必须是列表")
    return value


def _str(data: dict[str, Any], key: str, label: str, default: str | None = None) -> str:
    """读取并校验非空字符串配置项。

    Args:
        data: 待校验、转换或保存的字典数据。
        key: 配置字典中的键名。
        label: 用于错误提示的配置路径标签。
        default: 配置缺失时使用的默认值。

    Returns:
        去除首尾空白后的字符串。

    Raises:
        ConfigError: 值不是非空字符串。"""
    value = data.get(key, default)
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{label}.{key} 必须是非空字符串")
    return value.strip()


def _int(data: dict[str, Any], key: str, label: str, default: int | None = None, minimum: int | None = None) -> int:
    """读取并校验整数配置项及可选最小值。

    Args:
        data: 待校验、转换或保存的字典数据。
        key: 配置字典中的键名。
        label: 用于错误提示的配置路径标签。
        default: 配置缺失时使用的默认值。
        minimum: 配置允许的最小值。

    Returns:
        校验后的整数。

    Raises:
        ConfigError: 值不是整数或低于最小值。"""
    value = data.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{label}.{key} 必须是整数")
    if minimum is not None and value < minimum:
        raise ConfigError(f"{label}.{key} 不能小于 {minimum}")
    return value


def _float(data: dict[str, Any], key: str, label: str, default: float, minimum: float | None = None) -> float:
    """读取并校验数值配置项及可选最小值。

    Args:
        data: 待校验、转换或保存的字典数据。
        key: 配置字典中的键名。
        label: 用于错误提示的配置路径标签。
        default: 配置缺失时使用的默认值。
        minimum: 配置允许的最小值。

    Returns:
        校验后的浮点数。

    Raises:
        ConfigError: 值不是数字或低于最小值。"""
    value = data.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{label}.{key} 必须是数字")
    value = float(value)
    if minimum is not None and value < minimum:
        raise ConfigError(f"{label}.{key} 不能小于 {minimum}")
    return value


def _bool(data: dict[str, Any], key: str, label: str, default: bool) -> bool:
    """读取并校验布尔配置项。

    Args:
        data: 待校验、转换或保存的字典数据。
        key: 配置字典中的键名。
        label: 用于错误提示的配置路径标签。
        default: 配置缺失时使用的默认值。

    Returns:
        校验后的布尔值。

    Raises:
        ConfigError: 值不是布尔值。"""
    value = data.get(key, default)
    if not isinstance(value, bool):
        raise ConfigError(f"{label}.{key} 必须是 true/false")
    return value


def _resolve(base: Path, value: str) -> Path:
    """展开用户目录并将相对路径解析到指定根目录。

    Args:
        base: 相对路径的解析根目录。
        value: 待校验或转换的原始值。

    Returns:
        展开并绝对化后的 Path。"""
    p = Path(os.path.expanduser(value))
    return p if p.is_absolute() else (base / p).resolve()


def _project_root(config_path: Path) -> Path:
    """根据配置文件位置推断项目根目录。

    Args:
        config_path: 主配置文件路径。

    Returns:
        推断出的项目根目录。"""
    return config_path.parent.parent if config_path.parent.name == "config" else config_path.parent


def _load_yaml(path: Path, label: str) -> dict[str, Any]:
    """读取 YAML 文件并校验其顶层内容为非空映射。

    Args:
        path: 文件或目录路径。
        label: 用于错误提示的配置路径标签。

    Returns:
        YAML 顶层映射。

    Raises:
        ConfigError: 文件不存在、为空、YAML 非法或顶层不是映射。"""
    if not path.exists():
        raise ConfigError(f"{label} 不存在：{path}")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigError(f"{label} YAML 解析失败：{exc}") from exc
    if data is None:
        raise ConfigError(f"{label} 为空：{path}")
    return _mapping(data, label)


def load_profile(path: Path) -> Profile:
    """加载并校验候选人简历 YAML，返回档案模型。

    Args:
        path: 文件或目录路径。

    Returns:
        校验后的 Profile。

    Raises:
        ConfigError: 简历字段缺失、类型错误或取值不合法。"""
    data = _load_yaml(path, "简历档案")
    for key in ("name", "location", "email", "target_title", "summary"):
        _str(data, key, "profile")
    years = _int(data, "years_experience", "profile", minimum=0)
    age = _int(data, "age", "profile", minimum=0)
    salary = data.get("expected_salary_k")
    if not isinstance(salary, list) or len(salary) != 2 or not all(isinstance(x, int) for x in salary):
        raise ConfigError("profile.expected_salary_k 必须是 [下限, 上限] 两个整数（单位 K）")
    if salary[0] > salary[1]:
        raise ConfigError("profile.expected_salary_k 下限不能大于上限")
    skills = _mapping(data.get("skills"), "profile.skills")
    core = tuple(
        str(x).strip() for x in _list(skills.get("core"), "profile.skills.core") if str(x).strip()
    )
    if not core:
        raise ConfigError("profile.skills.core 至少填写一项")
    familiar = tuple(
        str(x).strip()
        for x in _list(skills.get("familiar", []), "profile.skills.familiar")
        if str(x).strip()
    )
    highlights = tuple(
        str(x).strip() for x in _list(data.get("highlights", []), "profile.highlights")
    )
    experiences = tuple(
        _mapping(x, "profile.experiences[]")
        for x in _list(data.get("experiences", []), "profile.experiences")
    )
    education = _mapping(data.get("education", {}), "profile.education")
    weaknesses = tuple(
        str(x).strip()
        for x in _list(data.get("weaknesses", []), "profile.weaknesses")
        if str(x).strip()
    )
    if (
        data["name"].strip() in {"求职者", "请填写姓名"}
        or data["email"].strip().casefold() == "candidate@example.com"
        or str(education.get("school") or "").startswith("请填写")
        or any(str(item.get("company") or "").startswith("请填写") for item in experiences)
    ):
        raise ConfigError(
            "profile 仍是模板占位值；请先填写使用者自己的姓名、邮箱、学历与工作经历"
        )
    return Profile(
        name=data["name"].strip(),
        gender=str(data.get("gender", "")),
        age=age,
        location=data["location"].strip(),
        email=data["email"].strip(),
        years_experience=years,
        target_title=data["target_title"].strip(),
        expected_salary_k=(int(salary[0]), int(salary[1])),
        skills_core=core,
        skills_familiar=familiar,
        summary=data["summary"].strip(),
        highlights=highlights,
        education=education,
        experiences=experiences,
        greeting_style=str(data.get("greeting_style", "")).strip(),
        raw=data,
        weaknesses=weaknesses,
    )


def _parse_search(data: dict[str, Any]) -> SearchConfig:
    """解析搜索配置并构造 SearchConfig。

    Args:
        data: 待校验、转换或保存的字典数据。

    Returns:
        SearchConfig 对象。

    Raises:
        ConfigError: 搜索字段缺失或取值不合法。"""
    raw = _mapping(data.get("search"), "config.search")
    keywords = tuple(str(x).strip() for x in _list(raw.get("keywords"), "config.search.keywords") if str(x).strip())
    if not keywords:
        raise ConfigError("config.search.keywords 至少填写一个关键词")
    excludes = tuple(
        str(x).strip()
        for x in _list(raw.get("exclude_keywords", []), "config.search.exclude_keywords")
        if str(x).strip()
    )
    salary = raw.get("salary_range_k")
    if not isinstance(salary, list) or len(salary) != 2 or not all(isinstance(x, int) for x in salary):
        raise ConfigError("config.search.salary_range_k 必须是 [下限, 上限] 两个整数")
    if salary[0] > salary[1]:
        raise ConfigError("config.search.salary_range_k 下限不能大于上限")
    pages = _int(raw, "max_pages", "config.search", default=5, minimum=1)
    floor_raw = raw.get("salary_floor_k")
    salary_floor_k = None if floor_raw is None else _int(
        raw, "salary_floor_k", "config.search", default=salary[0], minimum=1
    )
    non_local_raw = raw.get("salary_floor_non_local_k")
    salary_floor_non_local_k = None if non_local_raw is None else _int(
        raw, "salary_floor_non_local_k", "config.search", default=25, minimum=1
    )
    local_city = str(raw.get("local_city", "大连")).strip() or "大连"
    job_types = tuple(
        str(x).strip()
        for x in _list(raw.get("job_types", ["全职"]), "config.search.job_types")
        if str(x).strip()
    )
    return SearchConfig(
        keywords=keywords,
        exclude_keywords=excludes,
        salary_range_k=(int(salary[0]), int(salary[1])),
        max_pages=pages,
        job_types=job_types,
        salary_floor_k=salary_floor_k,
        salary_floor_non_local_k=salary_floor_non_local_k,
        local_city=local_city,
        exclude_title=tuple(
            str(x).strip()
            for x in _list(
                raw.get("exclude_title", ["大模型", "算法", "AI"]), "config.search.exclude_title"
            )
            if str(x).strip()
        ),
        title_keywords=tuple(
            str(x).strip()
            for x in _list(
                raw.get("title_keywords", ["Java", "后端", "服务端"]), "config.search.title_keywords"
            )
            if str(x).strip()
        ),
        exclude_keywords_in_jd=tuple(
            str(x).strip()
            for x in _list(
                raw.get("exclude_keywords_in_jd", []), "config.search.exclude_keywords_in_jd"
            )
            if str(x).strip()
        ),
        exclude_companies=tuple(
            str(x).strip()
            for x in _list(raw.get("exclude_companies", []), "config.search.exclude_companies")
            if str(x).strip()
        ),
    )


def _parse_ai_provider(name: str, value: Any) -> AIProviderConfig:
    """解析单个 AI provider 配置并校验协议与认证要求。

    Args:
        name: provider 名称；为 None 时使用当前选择。
        value: 待校验或转换的原始值。

    Returns:
        AIProviderConfig 对象。

    Raises:
        ConfigError: provider 协议、认证或参数不合法。"""
    label = f"config.ai.providers.{name}"
    raw = _mapping(value, label)
    kind = str(raw.get("type", "openai")).strip().lower()
    if kind not in ("ollama", "openai"):
        raise ConfigError(f"{label}.type 只支持 ollama/openai")
    default_base = "http://127.0.0.1:11434" if kind == "ollama" else "https://api.openai.com/v1"
    default_model = "qwen2.5:7b" if kind == "ollama" else "gpt-4o-mini"
    base_url = _str(raw, "base_url", label, default_base).rstrip("/")
    model = _str(raw, "model", label, default_model)
    key_env = str(raw.get("api_key_env", "")).strip()
    if kind == "openai" and not key_env:
        raise ConfigError(f"{label}.api_key_env 必须填写在线服务的 Key 环境变量")
    return AIProviderConfig(
        name=name,
        type=kind,
        enabled=_bool(raw, "enabled", label, kind == "ollama"),
        base_url=base_url,
        model=model,
        api_key_env=key_env,
        timeout_seconds=_float(
            raw, "timeout_seconds", label, 300.0 if kind == "ollama" else 30.0, minimum=1
        ),
        keep_alive=str(raw.get("keep_alive", "5m")).strip() or "5m",
        num_ctx=_int(raw, "num_ctx", label, 4096, minimum=512),
        thinking_budget=_int(raw, "thinking_budget", label, 512, minimum=0),
        think=_bool(raw, "think", label, False),
        score_prompt=str(raw.get("score_prompt", "")).strip(),
        greeting_prompt=str(raw.get("greeting_prompt", "")).strip(),
    )


def _parse_ai(data: dict[str, Any]) -> AIConfig:
    """解析 AI 总配置、provider 列表、回退和精排选择。

    Args:
        data: 待校验、转换或保存的字典数据。

    Returns:
        AIConfig 对象。

    Raises:
        ConfigError: AI 总配置、字数关系或 provider 选择不合法。"""
    raw = _mapping(data.get("ai", {}), "config.ai")
    max_greeting = _int(raw, "max_greeting_chars", "config.ai", default=120, minimum=20)
    min_greeting = _int(raw, "min_greeting_chars", "config.ai", default=30, minimum=10)
    if min_greeting >= max_greeting:
        raise ConfigError(
            f"config.ai.min_greeting_chars（{min_greeting}）必须小于 max_greeting_chars（{max_greeting}）"
        )
    enabled = _bool(raw, "enabled", "config.ai", True)
    use_for_scoring = _bool(raw, "use_for_scoring", "config.ai", True)

    providers_raw = raw.get("providers")
    if providers_raw is not None:
        providers = {
            str(name): _parse_ai_provider(str(name), value)
            for name, value in _mapping(providers_raw, "config.ai.providers").items()
        }
    else:
        base_url = _str(raw, "base_url", "config.ai", "https://api.openai.com/v1")
        model = _str(raw, "model", "config.ai", "gpt-4o-mini")
        key_env = _str(raw, "api_key_env", "config.ai", "OPENAI_API_KEY")
        providers = {
            "online": AIProviderConfig(
                name="online",
                type="openai",
                base_url=base_url.rstrip("/"),
                model=model,
                api_key_env=key_env,
                timeout_seconds=_float(raw, "timeout_seconds", "config.ai", 30.0, minimum=1),
            )
        }
    if not providers:
        raise ConfigError("config.ai.providers 至少配置一个 provider")

    enabled_providers = [name for name, provider in providers.items() if provider.enabled]
    if "local" in enabled_providers:
        default_provider = "local"
    elif enabled_providers:
        default_provider = enabled_providers[0]
    elif "online" in providers:
        default_provider = "online"
    else:
        default_provider = next(iter(providers))
    provider = str(raw.get("provider", default_provider)).strip()
    if provider not in providers:
        raise ConfigError(
            f"config.ai.provider={provider} 未找到；已配置：{', '.join(providers)}"
        )

    fallback_value = raw.get("fallback")
    fallback: str | None = None
    if fallback_value not in (None, "", False):
        fallback = str(fallback_value).strip()
        if fallback not in providers:
            raise ConfigError(
                f"config.ai.fallback={fallback} 未找到；已配置：{', '.join(providers)}"
            )
        if not providers[fallback].enabled:
            raise ConfigError(
                f"config.ai.fallback={fallback} 已在配置中关闭（enabled: false）"
            )
        if fallback == provider:
            fallback = None

    scoring_value = raw.get("scoring_provider")
    scoring_provider: str | None = None
    if scoring_value not in (None, "", False):
        scoring_provider = str(scoring_value).strip()
        if scoring_provider not in providers:
            raise ConfigError(
                f"config.ai.scoring_provider={scoring_provider} 未找到；已配置：{', '.join(providers)}"
            )
        if not providers[scoring_provider].enabled:
            raise ConfigError(
                f"config.ai.scoring_provider={scoring_provider} 已在配置中关闭（enabled: false）"
            )
        if scoring_provider == provider:
            scoring_provider = None

    return AIConfig(
        enabled=enabled,
        provider=provider,
        scoring_provider=scoring_provider,
        fallback=fallback,
        providers=providers,
        max_greeting_chars=max_greeting,
        min_greeting_chars=min_greeting,
        use_for_scoring=use_for_scoring,
    )


def _parse_platforms(data: dict[str, Any], defaults: DefaultsConfig, root: Path) -> dict[str, PlatformConfig]:
    """解析全部平台配置并校验已启用平台的城市与实现状态。

    Args:
        data: 待校验、转换或保存的字典数据。
        defaults: 默认行为与限额配置。
        root: 执行选择器查询的根元素。

    Returns:
        平台名称到 PlatformConfig 的映射。

    Raises:
        ConfigError: 平台未实现、城市缺失或限额不合法。"""
    raw_platforms = _mapping(data.get("platforms"), "config.platforms")
    if not raw_platforms:
        raise ConfigError("config.platforms 至少配置一个平台")
    result: dict[str, PlatformConfig] = {}
    for name, value in raw_platforms.items():
        label = f"config.platforms.{name}"
        raw = _mapping(value, label)
        enabled = _bool(raw, "enabled", label, False)
        if enabled and name not in SUPPORTED_PLATFORMS:
            raise ConfigError(
                f"平台 {name} 尚未实现适配器（当前可用：{', '.join(sorted(SUPPORTED_PLATFORMS))}）。"
                f"请先实现适配器，或将 enabled 设为 false。"
            )
        city = str(raw.get("city", "")).strip()
        city_code = str(raw.get("city_code", "")).strip()
        cities_raw = raw.get("cities")
        cities: tuple[CityConfig, ...] = ()
        if cities_raw is not None:
            cities = tuple(
                CityConfig(
                    name=_str(_mapping(item, f"{label}.cities[]"), "name", f"{label}.cities[]"),
                    code=_str(_mapping(item, f"{label}.cities[]"), "code", f"{label}.cities[]"),
                )
                for item in _list(cities_raw, f"{label}.cities")
            )
            if not cities:
                raise ConfigError(f"{label}.cities 至少配置一个城市")
            city = cities[0].name
            city_code = cities[0].code
        if enabled:
            if not cities and not (city and city_code):
                raise ConfigError(f"{label} 必须配置 city/city_code 或 cities")
            if cities and any(not c.name or not c.code for c in cities):
                raise ConfigError(f"{label}.cities 的 name/code 不能为空")
        selectors = raw.get("selectors")
        user_data_dir = raw.get("user_data_dir")
        resume_names = _mapping(raw.get("resume_names", {}), f"{label}.resume_names")
        result[name] = PlatformConfig(
            name=name,
            enabled=enabled,
            city=city,
            city_code=city_code,
            cities=cities,
            limit_per_run=_int(raw, "limit_per_run", label, defaults.limit_per_run, minimum=1),
            limit_per_day=_int(raw, "limit_per_day", label, defaults.limit_per_day, minimum=1),
            selectors=_resolve(root, selectors) if isinstance(selectors, str) else None,
            user_data_dir=_resolve(root, user_data_dir) if isinstance(user_data_dir, str) else None,
            locale=str(raw.get("locale", "zh-CN")),
            resume_local_name=str(resume_names.get("local", "")).strip(),
            resume_non_local_name=str(resume_names.get("non_local", "")).strip(),
            extra=dict(raw),
        )
    return result


def load_config(path: str | Path = "config/config.yaml") -> Config:
    """加载主配置与简历路径，返回完整 Config 对象。

    Args:
        path: 文件或目录路径。

    Returns:
        完整 Config 对象。

    Raises:
        ConfigError: 主配置、平台、路径或简历校验失败。"""
    config_path = Path(path).expanduser().resolve()
    data = _load_yaml(config_path, "配置文件")
    root = _project_root(config_path)

    storage_raw = _mapping(data.get("storage", {}), "config.storage")
    storage = StorageConfig(
        db=_resolve(root, str(storage_raw.get("db", "data/jobbot.sqlite3"))),
        plans_dir=_resolve(root, str(storage_raw.get("plans_dir", "data/plans"))),
        reports_dir=_resolve(root, str(storage_raw.get("reports_dir", "reports"))),
        debug_dir=_resolve(root, str(storage_raw.get("debug_dir", "data/debug"))),
        verdicts=_resolve(root, str(storage_raw.get("verdicts", "data/verdicts.jsonl"))),
    )

    defaults_raw = _mapping(data.get("defaults", {}), "config.defaults")
    min_interval = _float(defaults_raw, "min_interval_seconds", "config.defaults", 20.0, minimum=0)
    max_interval = _float(defaults_raw, "max_interval_seconds", "config.defaults", 45.0, minimum=0)
    if min_interval > max_interval:
        raise ConfigError("config.defaults.min_interval_seconds 不能大于 max_interval_seconds")
    min_navigation = _float(
        defaults_raw, "min_navigation_interval_seconds", "config.defaults", 2.0, minimum=0
    )
    max_navigation = _float(
        defaults_raw, "max_navigation_interval_seconds", "config.defaults", 5.0, minimum=0
    )
    if min_navigation > max_navigation:
        raise ConfigError(
            "config.defaults.min_navigation_interval_seconds 不能大于 max_navigation_interval_seconds"
        )
    defaults = DefaultsConfig(
        limit_per_run=_int(defaults_raw, "limit_per_run", "config.defaults", 5, minimum=1),
        limit_per_day=_int(defaults_raw, "limit_per_day", "config.defaults", 5, minimum=1),
        min_score=_int(defaults_raw, "min_score", "config.defaults", 60, minimum=0),
        min_interval_seconds=min_interval,
        max_interval_seconds=max_interval,
        min_navigation_interval_seconds=min_navigation,
        max_navigation_interval_seconds=max_navigation,
        headless=_bool(defaults_raw, "headless", "config.defaults", False),
        page_timeout_seconds=_float(defaults_raw, "page_timeout_seconds", "config.defaults", 30.0, minimum=1),
        dedupe_window_days=_int(defaults_raw, "dedupe_window_days", "config.defaults", 7, minimum=1),
    )
    if defaults.min_score > 100:
        raise ConfigError("config.defaults.min_score 不能大于 100")

    search = _parse_search(data)
    ai = _parse_ai(data)
    platforms = _parse_platforms(data, defaults, root)
    if not any(p.enabled for p in platforms.values()):
        raise ConfigError("config.platforms 中至少启用一个平台（enabled: true）")

    profile_relative = _str(data, "profile", "config", "config/profile.yaml")
    profile_path = _resolve(root, profile_relative)
    if not profile_path.exists():
        raise ConfigError(f"config.profile 指向的简历档案不存在：{profile_path}")

    return Config(
        path=config_path,
        root=root,
        profile_path=profile_path,
        storage=storage,
        defaults=defaults,
        search=search,
        ai=ai,
        platforms=platforms,
        raw=data,
    )
