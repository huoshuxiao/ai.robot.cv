"""提供不访问网络的离线职位夹具适配器，用于演示和测试。"""

from __future__ import annotations

import json
from pathlib import Path

from ..models import Job
from .base import BaseAdapter, SendResult


class FixtureAdapter(BaseAdapter):
    """离线夹具适配器：用于 demo 与测试，不访问任何网络。"""

    name = "fixture"

    def __init__(self, *args, jobs_path: str | Path, **kwargs):
        """加载离线职位夹具并初始化模拟发送日志。

        Args:
            jobs_path: 离线职位 JSON 夹具路径。
            args: 透传给 BaseAdapter 的位置参数。
            kwargs: 透传给 BaseAdapter 的关键字参数。"""
        super().__init__(*args, **kwargs)
        self.jobs_path = Path(jobs_path)
        self.jobs: list[Job] = self._load(self.jobs_path)
        self.send_log: list[tuple[str, str]] = []

    def _load(self, path: Path) -> list[Job]:
        """从 JSON 夹具读取职位并校验必需字段。

        Args:
            path: 文件或目录路径。

        Returns:
            从 JSON 构造的职位列表。

        Raises:
            ValueError: JSON 职位缺少 job_id 或 title。"""
        data = json.loads(path.read_text(encoding="utf-8"))
        items = data.get("jobs", []) if isinstance(data, dict) else data
        jobs: list[Job] = []
        for item in items:
            item = dict(item)
            item.setdefault("platform", self.platform.name)
            job = Job.from_dict(item)
            if not job.job_id or not job.title:
                raise ValueError(f"夹具职位缺少 job_id/title：{item}")
            jobs.append(job)
        return jobs

    def all_jobs(self) -> list[Job]:
        """返回夹具中全部职位的浅拷贝。

        Returns:
            全部夹具职位的浅拷贝。"""
        return list(self.jobs)

    def check_login(self) -> bool:
        """模拟已登录状态。

        Returns:
            始终为 True。"""
        return True

    def login(self, timeout_s: int = 180) -> bool:
        """模拟登录成功。

        Args:
            timeout_s: 等待登录完成的最长秒数。

        Returns:
            始终为 True。"""
        return True

    def search_jobs(self) -> list[Job]:
        """返回夹具职位列表的浅拷贝。

        Returns:
            夹具职位列表的浅拷贝。"""
        return list(self.jobs)

    def fetch_detail(self, job: Job) -> Job:
        """原样返回夹具职位，不访问网络。

        Args:
            job: 待搜索、补充或发送的职位。

        Returns:
            传入的同一职位对象。"""
        return job

    def send_greeting(self, job: Job, greeting: str) -> SendResult:
        """记录模拟招呼语，并按职位配置返回成功或失败结果。

        Args:
            job: 待搜索、补充或发送的职位。
            greeting: 准备发送的招呼语正文。

        Returns:
            由职位 raw.send 模式决定的模拟发送结果。"""
        self.send_log.append((job.job_id, greeting))
        mode = str(job.raw.get("send", "ok"))
        if mode == "captcha":
            return SendResult(ok=False, error="模拟验证码", requires_action=True)
        if mode == "fail":
            return SendResult(ok=False, error="模拟发送失败")
        if mode == "uncertain":
            return SendResult(ok=False, error="模拟发送未确认", uncertain=True)
        return SendResult(ok=True, evidence="fixture: message bubble matched")
