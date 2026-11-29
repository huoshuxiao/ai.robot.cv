"""验证浏览器配置文件的读取与实例目录发现逻辑。"""

from __future__ import annotations

from jobbot.browser import find_profile_instances, profile_flags


def test_profile_flags_reads_equals_and_space_forms():
    """验证 profile flags reads equals and space forms 的预期行为。"""
    assert profile_flags("/usr/bin/chrome --user-data-dir=/x/prof\0--load-extension=/e\0") == ["/x/prof"]
    assert profile_flags("chrome --user-data-dir /y/prof --no-first-run") == ["/y/prof"]
    assert profile_flags("chrome --no-user-data-dir --window-size=1440,1000") == []


def test_find_profile_instances_ignores_unknown_dir(tmp_path):
    """验证 find profile instances ignores unknown dir 的预期行为。

    Args:
        tmp_path: pytest 提供的临时目录路径。
    """
    assert find_profile_instances(tmp_path / "definitely-not-a-browser-profile") == []
