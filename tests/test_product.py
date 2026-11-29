"""验证版本命令、工作区初始化与打包运行时资源。"""

from __future__ import annotations

import importlib.resources
import subprocess
import sys
from pathlib import Path

import pytest

from jobbot import __version__
from jobbot.cli import cmd_init, main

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
        if source.is_file()
    )
    for source, packaged in pairs:
        assert source.read_bytes() == packaged.read_bytes(), source
