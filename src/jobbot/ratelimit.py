"""提供带随机间隔的动作与发送限速器。"""

from __future__ import annotations

import random
import time
from collections.abc import Callable


class RateLimiter:
    """在动作前施加可注入的随机睡眠间隔。"""
    def __init__(
        self,
        min_seconds: float,
        max_seconds: float,
        sleeper: Callable[[float], None] = time.sleep,
        rng: random.Random | None = None,
    ):
        """设置限速区间、睡眠函数、随机源和动作计数。

        Args:
            min_seconds: 随机间隔的最小秒数。
            max_seconds: 随机间隔的最大秒数。
            sleeper: 可注入的睡眠函数。
            rng: 可注入的随机数生成器。"""
        self.min_seconds = max(0.0, float(min_seconds))
        self.max_seconds = max(self.min_seconds, float(max_seconds))
        self._sleeper = sleeper
        self._rng = rng or random.Random()
        self.count = 0

    def before_action(self) -> None:
        """首次动作立即执行，后续动作先随机等待再计数。"""
        if self.count > 0:
            self._sleeper(self._rng.uniform(self.min_seconds, self.max_seconds))
        self.count += 1

    def before_send(self) -> None:
        """按与普通动作相同的随机间隔规则执行发送限速。"""
        self.before_action()
