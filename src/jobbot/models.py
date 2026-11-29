"""定义职位、匹配结果、计划项和投递计划的数据模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

STATUSES = ("planned", "sent", "failed", "unknown", "requires_action", "skipped")


@dataclass
class Job:
    """表示跨平台归一化的职位信息及平台原始扩展字段。

    Attributes:
        platform: 平台标识。
        job_id: 职位唯一标识。
        title: 职位标题。
        company: 公司名称。
        salary: 展示薪资文本。
        salary_raw: 平台原始薪资文本。
        location: 所在城市。
        url: 职位详情 URL。
        description: 职位描述。
        tags: 职位标签。
        recruiter: 招聘者信息。
        raw: 平台返回的原始扩展字段。"""
    platform: str
    job_id: str
    title: str
    company: str = ""
    salary: str = ""
    salary_raw: str = ""
    location: str = ""
    url: str = ""
    description: str = ""
    tags: list[str] = field(default_factory=list)
    recruiter: str = ""
    raw: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Job:
        """从字典构造职位，忽略数据模型未定义的键。

        Args:
            data: 待校验、转换或保存的字典数据。

        Returns:
            从允许字段构造的 Job。"""
        allowed = {f.name for f in cls.__dataclass_fields__.values()}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in data.items() if k in allowed})


@dataclass
class MatchResult:
    """保存规则或 AI 增强后的评分、理由、风险和硬闸状态。

    Attributes:
        score: 匹配分数。
        reasons: 评分或跳过理由。
        risks: 风险提示。
        matched_skills: 命中的简历技能。
        skipped: 是否被硬闸跳过。
        rule_score: 规则评分。
        ai_score: AI 精排评分。"""
    score: int
    reasons: list[str] = field(default_factory=list)
    risks: list[str] = field(default_factory=list)
    matched_skills: list[str] = field(default_factory=list)
    skipped: bool = False
    rule_score: int = 0
    ai_score: int | None = None

    def passed(self, min_score: int) -> bool:
        """判断未硬拦且总分达到最低阈值。

        Args:
            min_score: 允许通过的最低分数。

        Returns:
            True 表示未硬拦且达到最低分。"""
        return not self.skipped and self.score >= min_score


@dataclass
class PlanItem:
    """将一个职位、匹配结果和招呼语组合为计划项。

    Attributes:
        job: 职位对象。
        match: 职位匹配结果。
        greeting: 招呼语正文。
        greeting_source: 招呼语来源，ai 或 template。"""
    job: Job
    match: MatchResult
    greeting: str = ""
    greeting_source: str = "template"

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PlanItem:
        """从字典构造计划项及其嵌套职位和匹配结果。

        Args:
            data: 待校验、转换或保存的字典数据。

        Returns:
            从字典恢复的 PlanItem。"""
        return cls(
            job=Job.from_dict(data.get("job", {})),
            match=MatchResult(**data.get("match", {})),
            greeting=data.get("greeting", ""),
            greeting_source=data.get("greeting_source", "template"),
        )


@dataclass
class Plan:
    """表示一次投递轮次的计划、跳过记录和元数据。

    Attributes:
        run_id: 投递轮次唯一标识。
        platform: 平台标识。
        city: 计划覆盖的城市名称。
        created_at: 创建时间。
        min_score: 本轮最低通过分数。
        limit: 本轮职位上限。
        items: 入选计划项。
        skipped: 被跳过职位的审计记录。
        meta: 轮次元数据。"""
    run_id: str
    platform: str
    city: str
    created_at: str
    min_score: int
    limit: int
    items: list[PlanItem] = field(default_factory=list)
    skipped: list[dict[str, Any]] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """将计划递归转换为可 JSON 序列化的字典。

        Returns:
            递归转换后的字典。"""
        from dataclasses import asdict

        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Plan:
        """从字典恢复计划及全部嵌套计划项。

        Args:
            data: 待校验、转换或保存的字典数据。

        Returns:
            从字典恢复的 Plan。

        Raises:
            KeyError: 数据缺少必需的 run_id 或 platform 键。"""
        return cls(
            run_id=data["run_id"],
            platform=data["platform"],
            city=data.get("city", ""),
            created_at=data.get("created_at", ""),
            min_score=int(data.get("min_score", 0)),
            limit=int(data.get("limit", 0)),
            items=[PlanItem.from_dict(i) for i in data.get("items", [])],
            skipped=list(data.get("skipped", [])),
            meta=dict(data.get("meta", {})),
        )
