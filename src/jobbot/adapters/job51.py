from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

from bs4 import BeautifulSoup

from ..config import CityConfig
from ..models import Job
from .base import AdapterError
from .boss import BossAdapter, detect_guard
from .zhaopin import _select_text, _text

CITY_SLUGS = {
    "大连": "dalian",
    "北京": "beijing",
    "上海": "shanghai",
    "广州": "guangzhou",
    "深圳": "shenzhen",
    "杭州": "hangzhou",
    "苏州": "suzhou",
    "南京": "nanjing",
    "厦门": "xiamen",
    "珠海": "zhuhai",
}


def parse_job_cards(
    html: str,
    platform: str,
    selectors: dict,
    base_url: str = "https://jobs.51job.com",
) -> list[Job]:
    soup = BeautifulSoup(html, "html.parser")
    sel = selectors.get("search", {})
    jobs: list[Job] = []
    seen: set[str] = set()
    for card in soup.select(sel.get("card", ".joblist-item")):
        node = card.select_one(sel.get("sensors", "[sensorsdata]"))
        try:
            data = json.loads(node.get("sensorsdata", "{}")) if node else {}
        except (TypeError, ValueError):
            continue
        job_id = str(data.get("jobId") or "").strip()
        if not job_id or job_id in seen:
            continue
        title = _select_text(card, sel.get("title"))
        if not title:
            continue
        area = _select_text(card, sel.get("area"))
        city = area.split("·", 1)[0].split(" ", 1)[0]
        slug = CITY_SLUGS.get(city, "all")
        url = f"{base_url.rstrip('/')}/{slug}/{job_id}.html"
        tags = [_text(tag) for tag in card.select(sel.get("tags", ""))] if sel.get("tags") else []
        jobs.append(
            Job(
                platform=platform,
                job_id=job_id,
                title=title,
                company=_select_text(card, sel.get("company")),
                salary=_select_text(card, sel.get("salary")),
                location=area,
                url=url,
                tags=[tag for tag in tags if tag],
                recruiter=_select_text(card, sel.get("recruiter")),
                raw={"sensors": data, "already_chat": "已申请" in _text(card)},
            )
        )
        seen.add(job_id)
    return jobs


def parse_job_detail(html: str, job: Job, selectors: dict) -> Job:
    soup = BeautifulSoup(html, "html.parser")
    sel = selectors.get("detail", {})
    desc_el = soup.select_one(sel["description"]) if sel.get("description") else None
    description = desc_el.get_text("\n", strip=True) if desc_el else ""
    raw = dict(job.raw)
    raw["already_chat"] = "已申请" in soup.get_text()
    return replace(
        job,
        company=_select_text(soup, sel.get("company")) or job.company,
        salary=_select_text(soup, sel.get("salary")) or job.salary,
        location=_select_text(soup, sel.get("location")) or job.location,
        description=description[:6000] if description else job.description,
        recruiter=_select_text(soup, sel.get("recruiter")) or job.recruiter,
        raw=raw,
    )


class Job51Adapter(BossAdapter):
    name = "51job"

    def _cookies(self) -> set[str]:
        assert self._ctx is not None
        try:
            return {cookie["name"] for cookie in self._ctx.cookies("https://www.51job.com")}
        except Exception:
            return set()

    def _logged_in(self, html: str, cookies: set[str]) -> bool:
        if detect_guard(html, self._page.url if self._page else "", self.selectors) in {
            "login", "captcha", "risk"
        }:
            return False
        login = self.selectors.get("login") or {}
        if set(login.get("cookie_names") or []) & cookies:
            return True
        text = BeautifulSoup(html, "html.parser").get_text(" ", strip=True)
        if any(marker in text for marker in login.get("logged_out_texts") or []):
            return False
        return any(marker in text for marker in login.get("logged_in_texts") or [])

    def check_login(self) -> bool:
        self._start()
        assert self._page is not None
        cookies = self._cookies()
        try:
            self._page.goto(self.selectors.get("home_url", "https://www.51job.com/"),
                            wait_until="domcontentloaded")
            self._page.wait_for_timeout(1200)
        except Exception as exc:
            self.log.warning("打开 51job 首页失败：%s", exc)
        html = self._content()
        state = detect_guard(html, self._page.url, self.selectors)
        if state in ("captcha", "risk"):
            self.log.warning("51job 返回安全验证页（%s），请人工处理", self._page.url)
        return self._logged_in(html, cookies)

    def login(self, timeout_s: int = 180) -> bool:
        self._start()
        assert self._page is not None
        self._page.goto(self.selectors["login_url"], wait_until="domcontentloaded")
        print("请在弹出的浏览器中登录 51job，登录成功后会自动继续……")
        deadline = datetime.now().timestamp() + timeout_s
        while datetime.now().timestamp() < deadline:
            self._page.wait_for_timeout(2000)
            if self._page.is_closed():
                raise AdapterError("浏览器已关闭，登录未完成")
            if self.check_login():
                print("登录成功，登录态已保存到本地用户目录。")
                return True
        raise AdapterError(f"登录超时（{timeout_s}s），请重试")

    def search_jobs(self) -> list[Job]:
        self._start()
        assert self._page is not None
        jobs: list[Job] = []
        seen: set[str] = set()
        cities = self.platform.search_cities or (CityConfig(self.platform.city, self.platform.city_code),)
        for city in cities:
            for keyword in self.search.keywords:
                url = self.selectors["search_url"].format(
                    query=quote(keyword), city_code=quote(city.code), city_name=quote(city.name)
                )
                self.log.info("51job 搜索：%s / %s（%s）", city.name, keyword, url)
                self._goto(url)
                if not self._wait_for_cards():
                    continue
                for page_no in range(1, self.search.max_pages + 1):
                    for job in parse_job_cards(
                        self._content(), self.platform.name, self.selectors,
                        self.selectors.get("base_url", "https://jobs.51job.com"),
                    ):
                        if job.job_id in seen:
                            continue
                        seen.add(job.job_id)
                        job.raw["keyword"] = keyword
                        job.raw["search_city"] = city.name
                        jobs.append(job)
                    self.log.info("51job「%s / %s」第 %d 页累计 %d 个职位",
                                  city.name, keyword, page_no, len(jobs))
                    if page_no >= self.search.max_pages or not self._goto_next_page():
                        break
        return jobs

    def _goto_next_page(self) -> bool:
        assert self._page is not None
        parts = urlsplit(self._page.url)
        query = dict(parse_qsl(parts.query, keep_blank_values=True))
        page = int(query.get("pageNum") or 1)
        query["pageNum"] = str(page + 1)
        self._goto(urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment)))
        return True

    def fetch_detail(self, job: Job) -> Job:
        self._start()
        assert self._page is not None
        self._goto(job.url)
        selector = self.selectors.get("detail", {}).get("description")
        if selector:
            try:
                self._page.wait_for_selector(selector)
            except Exception as exc:
                self._dump(f"detail-{job.job_id}")
                raise AdapterError(f"51job 职位详情缺少描述区域：{job.url}") from exc
        self._guard()
        return parse_job_detail(self._content(), job, self.selectors)

    def send_greeting(self, job: Job, greeting: str, resume_path: Path | None = None):
        raise AdapterError("51job PC 无网页聊天；请使用 start_jobbot 的自动投递链路")

    def _dump(self, tag: str) -> str:
        if self._page is None:
            return ""
        debug_dir = Path(self._debug_dir)
        debug_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        base = debug_dir / f"{stamp}-51job-{tag}"
        try:
            self._page.screenshot(path=str(base.with_suffix(".png")), full_page=True)
            base.with_suffix(".html").write_text(self._content(), encoding="utf-8")
            self.log.error("51job 调试现场已保存：%s.png / .html", base)
        except Exception as exc:
            self.log.warning("保存 51job 调试现场失败：%s", exc)
        return str(base)
