"""验证打包技能文件的存在性、元数据与正文结构。"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / ".qoder" / "skills"
EXPECTED = {
    "jobbot-setup",
    "jobbot-plan",
    "jobbot-safe-send",
    "jobbot-monitor",
    "jobbot-accept",
}


def test_expected_skills_exist():
    """验证 expected skills exist 的预期行为。"""
    assert {path.name for path in SKILLS.iterdir() if path.is_dir()} == EXPECTED


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_skill_frontmatter_and_body(name):
    """验证 skill frontmatter and body 的预期行为。

    Args:
        name: 对象名称或平台名称。
    """
    path = SKILLS / name / "SKILL.md"
    text = path.read_text(encoding="utf-8")
    assert text.startswith("---\n")
    _, frontmatter, body = text.split("---", 2)
    data = yaml.safe_load(frontmatter)
    assert data["name"] == name
    assert re.fullmatch(r"[a-z0-9-]+", data["name"])
    assert isinstance(data["description"], str)
    assert 0 < len(data["description"]) <= 1024
    assert "\n" not in data["description"]
    assert len(body.splitlines()) < 500
    assert "TODO:" not in text
    assert not (path.parent / "README.md").exists()
    assert not (path.parent / "CHANGELOG.md").exists()
