"""实现智联招聘页面解析、浏览器操作、登录检查和招呼语发送。"""

from __future__ import annotations

import os
import re
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote, urljoin

from bs4 import BeautifulSoup

from ..config import CityConfig
from ..models import Job
from .base import AdapterError
from .boss import BossAdapter, detect_guard


def _text(element) -> str:
    """提取元素文本并压缩连续空白。

    Args:
        element: BeautifulSoup 元素，允许为 None。

    Returns:
        压缩空白后的文本，元素为空时返回空串。"""
    if element is None:
        return ""
    return re.sub(r"\s+", " ", element.get_text(" ", strip=True)).strip()


def _select_text(root, selector: str | None) -> str:
    """按 CSS 选择器提取文本，选择器缺失时返回空串。

    Args:
        root: 执行选择器查询的根元素。
        selector: CSS 选择器；为空时不查询。

    Returns:
        选择器命中元素的文本，未命中时返回空串。"""
    return _text(root.select_one(selector)) if selector else ""


def parse_job_cards(
    html: str,
    platform: str,
    selectors: dict[str, Any],
    base_url: str = "https://www.zhaopin.com",
) -> list[Job]:
    """解析智联搜索页职位卡并转换为职位模型。

    Args:
        html: 页面 HTML 文本。
        platform: 平台配置对象或平台标识。
        selectors: 页面选择器与登录、风控标记配置。
        base_url: 用于拼接职位详情链接的平台基础 URL。

    Returns:
        按页面顺序排列且职位 ID 去重的职位列表。"""
    soup = BeautifulSoup(html, "html.parser")
    sel = selectors.get("search", {})
    jobs: list[Job] = []
    seen: set[str] = set()
    pattern = re.compile(str(selectors.get("job_id_regex", r"/jobdetail/([^/?#]+)\.htm")))
    for card in soup.select(sel.get("card", ".joblist-box__item")):
        link = card.select_one(sel["card_link"]) if sel.get("card_link") else None
        href = link.get("href") if link else ""
        if not href:
            continue
        url = urljoin(base_url, href)
        match = pattern.search(url)
        job_id = match.group(1) if match else ""
        if not job_id:
            job_id = str(link.get("data-job-id") or card.get("data-job-id") or "").strip()
        if not job_id or job_id in seen:
            continue
        title = _select_text(card, sel.get("title"))
        if not title:
            continue
        tags = [_text(li) for li in card.select(sel.get("tags", ""))] if sel.get("tags") else []
        card_text = _text(card)
        already = str(sel.get("already_chat_text", "已沟通"))
        jobs.append(
            Job(
                platform=platform,
                job_id=job_id,
                title=title,
                company=_select_text(card, sel.get("company")),
                salary=_select_text(card, sel.get("salary")),
                location=_select_text(card, sel.get("area")),
                url=url,
                tags=[tag for tag in tags if tag],
                recruiter=_select_text(card, sel.get("recruiter")),
                raw={"already_chat": bool(already and already in card_text)},
            )
        )
        seen.add(job_id)
    return jobs


def parse_job_detail(html: str, job: Job, selectors: dict[str, Any]) -> Job:
    """解析智联详情页并返回补充后的职位副本。

    Args:
        html: 页面 HTML 文本。
        job: 待搜索、补充或发送的职位。
        selectors: 页面选择器与登录、风控标记配置。

    Returns:
        保留原对象未更新字段的职位副本。"""
    soup = BeautifulSoup(html, "html.parser")
    sel = selectors.get("detail", {})
    desc_el = soup.select_one(sel["description"]) if sel.get("description") else None
    description = desc_el.get_text("\n", strip=True) if desc_el else ""
    tags = list(job.tags)
    if sel.get("tags"):
        for li in soup.select(sel["tags"]):
            tag = _text(li)
            if tag and tag not in tags:
                tags.append(tag)
    already = str(sel.get("already_chat_text", "已沟通"))
    raw = dict(job.raw)
    raw["already_chat"] = bool(already and already in soup.get_text())
    return replace(
        job,
        company=_select_text(soup, sel.get("company")) or job.company,
        salary=_select_text(soup, sel.get("salary")) or job.salary,
        location=_select_text(soup, sel.get("location")) or job.location,
        description=description[:6000] if description else job.description,
        tags=tags,
        recruiter=_select_text(soup, sel.get("recruiter")) or job.recruiter,
        raw=raw,
    )


class ZhaopinAdapter(BossAdapter):
    """使用浏览器操作智联招聘完成搜索、详情读取和招呼语发送。"""
    name = "zhaopin"

    def __init__(self, *args, **kwargs):
        """复用 BOSS 浏览器能力初始化智联适配器。

        Args:
            args: 透传给父类或标准处理器的位置参数。
            kwargs: 透传给父类初始化器的关键字参数。"""
        super().__init__(*args, **kwargs)

    def _cookies(self) -> set[str]:
        """读取智联域名下的 Cookie 名称集合。

        Returns:
            智联 Cookie 名称集合，读取失败时为空集合。"""
        assert self._ctx is not None
        try:
            return {c["name"] for c in self._ctx.cookies("https://www.zhaopin.com")}
        except Exception:
            return set()

    def _logged_in(self, html: str, cookies: set[str]) -> bool:
        """综合风控状态、Cookie 和页面文本判断智联登录态。

        Args:
            html: 页面 HTML 文本。
            cookies: 当前浏览器 Cookie 名称集合。

        Returns:
            True 表示登录态有效。"""
        if detect_guard(html, self._page.url if self._page else "", self.selectors) in {
            "login", "captcha", "risk"
        }:
            return False
        names = set((self.selectors.get("login") or {}).get("cookie_names") or [])
        if names & cookies:
            return True
        text = BeautifulSoup(html, "html.parser").get_text(" ", strip=True)
        login = self.selectors.get("login") or {}
        if any(marker in text for marker in login.get("logged_out_texts") or []):
            return False
        return any(marker in text for marker in login.get("logged_in_texts") or [])

    def check_login(self) -> bool:
        """打开智联首页并检查登录状态。

        Returns:
            True 表示已登录。"""
        self._start()
        assert self._page is not None
        cookies = self._cookies()
        try:
            self._page.goto(self.selectors.get("home_url", "https://www.zhaopin.com/"),
                            wait_until="domcontentloaded")
            self._page.wait_for_timeout(1200)
        except Exception as exc:
            self.log.warning("打开智联首页失败：%s", exc)
        html = self._content()
        state = detect_guard(html, self._page.url, self.selectors)
        if state in ("captcha", "risk"):
            self.log.warning("智联返回安全验证页（%s），请人工处理", self._page.url)
        return self._logged_in(html, cookies)

    def login(self, timeout_s: int = 180) -> bool:
        """打开登录页并等待用户完成智联登录。

        Args:
            timeout_s: 等待登录完成的最长秒数。

        Returns:
            True 表示登录成功。

        Raises:
            AdapterError: 浏览器关闭或登录超时。"""
        self._start()
        assert self._page is not None
        self._page.goto(self.selectors["login_url"], wait_until="domcontentloaded")
        print("请在弹出的浏览器中登录智联招聘，登录成功后会自动继续……")
        deadline = datetime.now().timestamp() + timeout_s
        while datetime.now().timestamp() < deadline:
            self._page.wait_for_timeout(2000)
            if self._page.is_closed():
                raise AdapterError("浏览器已关闭，登录未完成")
            if self.check_login():
                print("登录成功，登录态已保存到本地用户目录。")
                return True
        raise AdapterError(f"登录超时（{timeout_s}s），请重试")

    def _current_ids(self) -> set[str]:
        """读取当前智联搜索页可见职位的 ID 集合。

        Returns:
            当前页职位 ID 集合。"""
        assert self._page is not None
        return {job.job_id for job in parse_job_cards(
            self._content(), self.platform.name, self.selectors,
            self.selectors.get("base_url", "https://www.zhaopin.com"),
        )}

    def search_jobs(self) -> list[Job]:
        """遍历配置城市和关键词，分页搜索智联职位。

        Returns:
            跨城市、关键词和分页去重后的职位列表。"""
        self._start()
        assert self._page is not None
        jobs: list[Job] = []
        seen: set[str] = set()
        cities = self.platform.search_cities or (CityConfig(self.platform.city, self.platform.city_code),)
        for city in cities:
            for keyword in self.search.keywords:
                url = self.selectors["search_url"].format(
                    query=quote(keyword), city_code=quote(city.code)
                )
                self.log.info("智联搜索：%s / %s（%s）", city.name, keyword, url)
                self._goto(url)
                if not self._wait_for_cards():
                    continue
                for page_no in range(1, self.search.max_pages + 1):
                    for job in parse_job_cards(
                        self._content(), self.platform.name, self.selectors,
                        self.selectors.get("base_url", "https://www.zhaopin.com"),
                    ):
                        if job.job_id in seen:
                            continue
                        seen.add(job.job_id)
                        job.raw["keyword"] = keyword
                        job.raw["search_city"] = city.name
                        jobs.append(job)
                    self.log.info("智联「%s / %s」第 %d 页累计 %d 个职位",
                                  city.name, keyword, page_no, len(jobs))
                    if page_no >= self.search.max_pages or not self._goto_next_page():
                        break
        return jobs

    def fetch_detail(self, job: Job) -> Job:
        """打开智联职位详情页并解析补充字段。

        Args:
            job: 待搜索、补充或发送的职位。

        Returns:
            补充详情后的职位。

        Raises:
            AdapterError: 详情页缺少职位描述区域。"""
        self._start()
        assert self._page is not None
        self._goto(job.url)
        selector = self.selectors.get("detail", {}).get("description")
        if selector:
            try:
                self._page.wait_for_selector(selector)
            except Exception as exc:
                self._dump(f"detail-{job.job_id}")
                raise AdapterError(f"智联职位详情缺少描述区域：{job.url}") from exc
        self._guard()
        return parse_job_detail(self._content(), job, self.selectors)

    def _dump(self, tag: str) -> str:
        """保存智联当前页面截图和 HTML 调试现场。

        Args:
            tag: 调试现场文件名中的事件标签。

        Returns:
            调试现场文件名前缀；页面未启动时返回空串。"""
        if self._page is None:
            return ""
        debug_dir = Path(os.environ.get("JOBBOT_DEBUG_DIR", str(self._debug_dir)))
        debug_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        base = debug_dir / f"{stamp}-zhaopin-{tag}"
        try:
            self._page.screenshot(path=str(base.with_suffix(".png")), full_page=True)
            base.with_suffix(".html").write_text(self._content(), encoding="utf-8")
            self.log.error("智联调试现场已保存：%s.png / .html", base)
        except Exception as exc:
            self.log.warning("保存智联调试现场失败：%s", exc)
        return str(base)
