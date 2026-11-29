"""共享 pytest 夹具：加载配置与简历，并构造可修改的临时项目。"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
import yaml

from jobbot.config import load_config, load_profile

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def root() -> Path:
    """提供 root 测试夹具。"""
    return ROOT


@pytest.fixture
def cfg():
    """提供 cfg 测试夹具。"""
    return load_config(ROOT / "config" / "config.yaml")


@pytest.fixture
def profile(cfg):
    """提供 profile 测试夹具。

    Args:
        cfg: 已加载的应用配置。
    """
    return load_profile(cfg.profile_path)


@pytest.fixture
def project(tmp_path):
    """提供 project 测试夹具。

    Args:
        tmp_path: pytest 提供的临时目录路径。
    """
    dst = tmp_path / "project"
    shutil.copytree(ROOT / "config", dst / "config")
    shutil.copytree(ROOT / "examples", dst / "examples")
    path = dst / "config" / "config.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["defaults"]["min_interval_seconds"] = 0
    data["defaults"]["max_interval_seconds"] = 0
    data["defaults"]["min_navigation_interval_seconds"] = 0
    data["defaults"]["max_navigation_interval_seconds"] = 0
    data["defaults"]["limit_per_run"] = 5
    data["defaults"]["limit_per_day"] = 5
    data["platforms"]["boss"]["limit_per_run"] = 5
    data["platforms"]["boss"]["limit_per_day"] = 5
    data["platforms"]["boss"]["enabled"] = True
    data["ai"]["enabled"] = False
    data["search"]["exclude_keywords"] = ["销售", "保险", "房产中介", "培训讲师", "实习"]
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return dst


@pytest.fixture
def tmp_cfg(project):
    """提供 tmp_cfg 测试夹具。

    Args:
        project: 复制配置与示例后得到的临时项目目录。
    """
    return load_config(project / "config" / "config.yaml")


@pytest.fixture
def tmp_profile(tmp_cfg):
    """提供 tmp_profile 测试夹具。

    Args:
        tmp_cfg: 临时项目加载出的应用配置。
    """
    return load_profile(tmp_cfg.profile_path)


@pytest.fixture
def mutate_cfg(project):
    """提供 mutate_cfg 测试夹具。

    Args:
        project: 复制配置与示例后得到的临时项目目录。
    """
    def _mutate(fn):
        """提供 _mutate 辅助逻辑。

        Args:
            fn: 对配置数据执行修改的回调函数。
        """
        path = project / "config" / "config.yaml"
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        fn(data)
        path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
        return load_config(path)

    return _mutate
