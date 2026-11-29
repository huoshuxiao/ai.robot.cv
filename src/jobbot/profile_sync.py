"""从当前工作区的简历配置生成扩展使用的候选人档案。"""
from __future__ import annotations

import json
from pathlib import Path

from .config import Config, Profile


def extension_profile(profile: Profile) -> dict:
    """把简历配置转换为扩展内容脚本需要的字段结构。

    Args:
        profile: 已加载的候选人档案。

    Returns:
        可序列化为 JSON 的扩展档案字典。
    """
    low, high = profile.expected_salary_k
    return {
        "configured": True,
        "name": profile.name,
        "age": profile.age,
        "city": profile.location,
        "years": profile.years_experience,
        "target": profile.target_title,
        "expected": f"{low}-{high}K",
        "skills": list(profile.all_skills),
        "education": profile.education,
        "languages": list(profile.raw.get("languages") or []),
        "weaknesses": list(profile.weaknesses),
        "summary": profile.summary,
        "highlights": list(profile.highlights),
        "style": profile.greeting_style,
    }


def render_profile_js(profile: Profile) -> str:
    """渲染包含当前候选人档案的扩展 JavaScript 文件。

    Args:
        profile: 已加载的候选人档案。

    Returns:
        可直接写入 `extension/profile.js` 的 JavaScript 源码。
    """
    payload = json.dumps(extension_profile(profile), ensure_ascii=False, indent=2)
    return (
        "/**\n"
        " * @file 当前工作区生成的候选人档案；由 jobbot sync-profile 从 config/profile.yaml 生成。\n"
        " */\n\n"
        "(function (root) {\n"
        "  root.JOBBOT_PROFILE = "
        + payload.replace("\n", "\n  ")
        + ";\n"
        "})(typeof self !== \"undefined\" ? self : window);\n"
    )


def sync_extension_profile(cfg: Config, profile: Profile) -> Path:
    """将当前简历配置同步到工作区扩展档案文件。

    Args:
        cfg: 已加载的工作区配置。
        profile: 已加载的候选人档案。

    Returns:
        已写入的 `extension/profile.js` 路径。
    """
    target = cfg.root / "extension" / "profile.js"
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(".js.tmp")
    temporary.write_text(render_profile_js(profile), encoding="utf-8")
    temporary.replace(target)
    return target
