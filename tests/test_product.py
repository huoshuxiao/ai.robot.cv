"""验证版本命令、工作区初始化与打包运行时资源。"""

from __future__ import annotations

import importlib.resources
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from jobbot import __version__
from jobbot.cli import cmd_init, main
from jobbot.config import ConfigError, load_profile
from jobbot.profile_sync import sync_extension_profile

ROOT = Path(__file__).resolve().parents[1]


def test_version_flag_works_without_config(capsys):
    """验证 version flag works without config 的预期行为。

    Args:
        capsys: pytest 提供的标准输出与标准错误捕获夹具。
    """
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert f"jobbot {__version__}" in capsys.readouterr().out


def test_init_creates_independent_workspace(tmp_path):
    """验证 init creates independent workspace 的预期行为。

    Args:
        tmp_path: pytest 提供的临时目录路径。
    """
    target = tmp_path / "workspace"
    args = type("Args", (), {"path": str(target), "force": False})()
    assert cmd_init(args) == 0
    assert (target / "config/config.yaml").is_file()
    assert (target / "config/profile.yaml").is_file()
    assert (target / "extension/manifest.json").is_file()
    assert (target / "start_jobbot.py").is_file()
    assert (target / "data/verify-20261104/audit_run.py").is_file()
    assert "孙文昆" not in (target / "config/profile.yaml").read_text(encoding="utf-8")
    assert "孙文昆" not in (target / "extension/profile.js").read_text(encoding="utf-8")
    assert "configured: false" in (target / "extension/profile.js").read_text(encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(target / "start_jobbot.py"), "--help"],
        cwd=target,
        text=True,
        capture_output=True,
        timeout=20,
    )
    assert result.returncode == 0, result.stderr
    assert "--send" in result.stdout


def test_init_refuses_nonempty_target_without_force(tmp_path):
    """验证 init refuses nonempty target without force 的预期行为。

    Args:
        tmp_path: pytest 提供的临时目录路径。
    """
    target = tmp_path / "workspace"
    target.mkdir()
    (target / "keep.txt").write_text("keep", encoding="utf-8")
    args = type("Args", (), {"path": str(target), "force": False})()
    assert cmd_init(args) == 2
    assert (target / "keep.txt").read_text(encoding="utf-8") == "keep"


def test_sync_profile_uses_current_workspace_user(tmp_cfg, tmp_profile):
    """验证同步扩展档案使用当前工作区的使用者信息。

    Args:
        tmp_cfg: pytest 提供的临时项目配置。
        tmp_profile: pytest 提供的临时简历档案。
    """
    profile = replace(
        tmp_profile,
        name="测试使用者",
        email="tester@example.com",
        location="上海",
        years_experience=7,
    )
    path = sync_extension_profile(tmp_cfg, profile)
    text = path.read_text(encoding="utf-8")
    assert "测试使用者" in text
    assert "tester@example.com" not in text
    assert "孙文昆" not in text
    assert '"configured": true' in text


def test_template_profile_is_rejected():
    """验证未填写的产品模板不能直接用于投递。"""
    template = ROOT / "src/jobbot/resources/config/profile.example.yaml"
    with pytest.raises(ConfigError, match="模板占位值"):
        load_profile(template)


def test_packaged_runtime_resources_match_source():
    """验证 packaged runtime resources match source 的预期行为。"""
    resources = importlib.resources.files("jobbot").joinpath("resources")
    pairs = [
        (ROOT / "start_jobbot.py", resources.joinpath("start_jobbot.py")),
        (ROOT / "data/verify-20261104/audit_run.py", resources.joinpath("data/verify-20261104/audit_run.py")),
        (ROOT / "data/verify-20261104/store_watch.py", resources.joinpath("data/verify-20261104/store_watch.py")),
    ]
    pairs.extend(
        (source, resources.joinpath("extension", source.name))
        for source in (ROOT / "extension").iterdir()
        if source.is_file() and source.name != "profile.js"
    )
    for source, packaged in pairs:
        assert source.read_bytes() == packaged.read_bytes(), source
    packaged_profile = resources.joinpath("extension/profile.js").read_text(encoding="utf-8")
    assert "configured: false" in packaged_profile
    assert "孙文昆" not in packaged_profile
