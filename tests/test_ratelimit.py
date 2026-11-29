"""验证操作限速、随机间隔与平台导航限速接入。"""

from __future__ import annotations

import random

import pytest

from jobbot.adapters.boss import BossAdapter
from jobbot.adapters.job51 import Job51Adapter
from jobbot.adapters.zhaopin import ZhaopinAdapter
from jobbot.ratelimit import RateLimiter


def test_rate_limiter_skips_first_and_randomizes_later_actions():
    """验证 rate limiter skips first and randomizes later actions 的预期行为。"""
    sleeps = []
    limiter = RateLimiter(2, 5, sleeper=sleeps.append, rng=random.Random(7))
    limiter.before_action()
    assert sleeps == []
    limiter.before_action()
    limiter.before_send()
    assert len(sleeps) == 2
    assert all(2 <= delay <= 5 for delay in sleeps)


@pytest.mark.parametrize("adapter_type", [BossAdapter, ZhaopinAdapter, Job51Adapter])
def test_all_platform_goto_paths_use_navigation_limiter(adapter_type):
    """验证 all platform goto paths use navigation limiter 的预期行为。

    Args:
        adapter_type: 平台适配器类型。
    """
    sleeps = []
    events = []

    class Page:
        url = ""

        def goto(self, url, wait_until):
            """实现测试替身的 goto 方法。

            Args:
                self: 当前测试类实例。
                url: 请求目标 URL。
                wait_until: 等待条件满足的回调函数。
            """
            events.append(("goto", url, wait_until))

        def wait_for_timeout(self, timeout):
            """实现测试替身的 wait_for_timeout 方法。

            Args:
                self: 当前测试类实例。
                timeout: 请求或等待的超时秒数。
            """
            events.append(("settle", timeout))

    adapter = adapter_type.__new__(adapter_type)
    adapter._page = Page()
    adapter._navigation_limiter = RateLimiter(
        2, 5, sleeper=sleeps.append, rng=random.Random(11)
    )
    adapter._guard = lambda: events.append(("guard",))
    adapter._goto("https://example.test/first")
    adapter._goto("https://example.test/second")

    assert len(sleeps) == 1
    assert 2 <= sleeps[0] <= 5
    assert [event[0] for event in events] == [
        "goto", "settle", "guard", "goto", "settle", "guard"
    ]
