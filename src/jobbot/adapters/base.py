"""定义招聘平台适配器接口、公共异常和发送结果模型。"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass

from ..config import DefaultsConfig, PlatformConfig, Profile, SearchConfig
from ..models import Job


class AdapterError(Exception):
    """平台适配器错误。"""


class LoginRequired(AdapterError):
    """需要人工登录。"""


class SelectorError(AdapterError):
    """页面结构变化导致元素缺失，已保存调试现场。"""


class RiskControlDetected(AdapterError):
    """触发验证码或风控，必须人工处理。"""


@dataclass
class SendResult:
    """描述一次招呼语发送的结果、证据、错误和后续人工操作需求。

    Attributes:
        ok: 是否成功或可用。
        evidence: 发送或补账证据。
        error: 错误或状态说明。
        uncertain: 发送动作可能已执行但未获得确认。
        requires_action: 是否需要人工介入。"""
    ok: bool
    evidence: str = ""
    error: str = ""
    uncertain: bool = False
    requires_action: bool = False


class BaseAdapter(ABC):
    """定义所有招聘平台适配器必须实现的统一接口。"""
    name = "base"

    def __init__(
        self,
        platform: PlatformConfig,
        search: SearchConfig,
        defaults: DefaultsConfig,
        profile: Profile,
        logger: logging.Logger | None = None,
    ):
        """保存平台、搜索、默认值、简历和日志配置。

        Args:
            platform: 平台配置对象或平台标识。
            search: 职位搜索配置。
            defaults: 默认行为与限额配置。
            profile: 候选人简历档案。
            logger: 日志记录器；为 None 时使用模块默认记录器。"""
        self.platform = platform
        self.search = search
        self.defaults = defaults
        self.profile = profile
        self.log = logger or logging.getLogger(__name__)

    def __enter__(self) -> BaseAdapter:
        """进入上下文并返回当前适配器。

        Returns:
            当前适配器实例。"""
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        """退出上下文时关闭适配器资源。

        Args:
            exc_type: 退出上下文时捕获的异常类型。
            exc: 退出上下文时捕获的异常实例。
            tb: 退出上下文时捕获的异常回溯。"""
        self.close()

    @abstractmethod
    def check_login(self) -> bool:
        """检查当前平台是否已经登录。

        Returns:
            True 表示已登录，False 表示未登录。

        Raises:
            NotImplementedError: 子类尚未实现登录检查。"""
        raise NotImplementedError

    def login(self, timeout_s: int = 180) -> bool:
        """执行交互式登录；默认实现不支持平台登录。

        Args:
            timeout_s: 等待登录完成的最长秒数。

        Returns:
            True 表示登录成功。

        Raises:
            AdapterError: 平台不支持默认交互式登录。"""
        raise AdapterError(f"平台 {self.name} 不支持交互登录")

    @abstractmethod
    def search_jobs(self) -> list[Job]:
        """按配置搜索并返回去重后的职位列表。

        Returns:
            归一化后的职位列表。

        Raises:
            NotImplementedError: 子类尚未实现职位搜索。"""
        raise NotImplementedError

    @abstractmethod
    def fetch_detail(self, job: Job) -> Job:
        """打开职位详情并补充职位描述等字段。

        Args:
            job: 待搜索、补充或发送的职位。

        Returns:
            补充详情后的职位。

        Raises:
            NotImplementedError: 子类尚未实现详情读取。"""
        raise NotImplementedError

    @abstractmethod
    def send_greeting(self, job: Job, greeting: str) -> SendResult:
        """向指定职位发送招呼语并返回可核验结果。

        Args:
            job: 待搜索、补充或发送的职位。
            greeting: 准备发送的招呼语正文。

        Returns:
            包含发送状态和证据的 SendResult。

        Raises:
            NotImplementedError: 子类尚未实现招呼语发送。"""
        raise NotImplementedError

    def close(self) -> None:
        """释放适配器持有的浏览器或驱动资源。"""
        return None
