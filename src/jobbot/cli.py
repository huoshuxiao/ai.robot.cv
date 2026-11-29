"""命令行入口：配置加载、平台适配、计划、发送、日报与桥服务。"""

from __future__ import annotations

import argparse
import importlib.resources
import json
import logging
import os
import random
import shutil
import sqlite3
import subprocess
import sys
import time
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from urllib.parse import quote

from . import __version__
from .adapters import (
    AdapterError,
    BossAdapter,
    FixtureAdapter,
    Job51Adapter,
    LoginRequired,
    RiskControlDetected,
    SelectorError,
    ZhaopinAdapter,
)
from .adapters.boss import LOGIN_COOKIES, load_selectors
from .ai import AIClient
from .browser import find_profile_instances, find_system_chromium
from .config import Config, ConfigError, Profile, load_config, load_profile
from .models import Plan
from .planner import Planner, load_plan_file
from .profile_sync import sync_extension_profile
from .ratelimit import RateLimiter
from .reporter import (
    format_counts,
    format_plan,
    refresh_daily_reports,
    write_daily_report,
)
from .storage import Storage, iso, now_local

EXIT_OK = 0
EXIT_CONFIG = 2
EXIT_LOGIN = 3
EXIT_ADAPTER = 4
EXIT_PARTIAL = 5
EXIT_RISK = 6


def _setup_logging(verbose: bool) -> None:
    """配置日志级别、格式与输出流。

    Args:
        verbose: 是否输出调试日志。

    Returns:
        处理结果。
    """
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%H:%M:%S",
        stream=sys.stderr,
    )


def _make_adapter(
    cfg: Config,
    profile: Profile,
    platform_name: str,
    fixture: str | None = None,
    headless: bool | None = None,
    logger: logging.Logger | None = None,
):
    """按平台配置创建对应的职位适配器。

    Args:
        cfg: 已加载的配置对象。
        profile: 已加载的简历档案。
        platform_name: 平台名称。
        fixture: 离线职位 JSON 路径；为空时使用真实平台。
        headless: 是否使用无头浏览器；为空时跟随配置。
        logger: 日志记录器。
    """
    pc = cfg.platform(platform_name)
    logger = logger or logging.getLogger("jobbot")
    common = (pc, cfg.search, cfg.defaults, profile, logger)
    if fixture:
        return FixtureAdapter(*common, jobs_path=fixture)
    if pc.name == "boss":
        return BossAdapter(*common, headless=headless, debug_dir=cfg.storage.debug_dir)
    if pc.name == "zhaopin":
        return ZhaopinAdapter(*common, headless=headless, debug_dir=cfg.storage.debug_dir)
    if pc.name == "51job":
        return Job51Adapter(*common, headless=headless, debug_dir=cfg.storage.debug_dir)
    raise ConfigError(f"平台 {pc.name} 尚未实现适配器")


def _apply_plan(
    cfg: Config,
    storage: Storage,
    adapter,
    plan: Plan,
    plan_path: Path,
    assume_yes: bool,
) -> int:
    """执行投递计划、记录发送结果并写出结果文件。

    Args:
        cfg: 已加载的配置对象。
        storage: storage 参数。
        adapter: adapter 参数。
        plan: 待执行计划。
        plan_path: 计划文件路径。
        assume_yes: 是否跳过逐条确认直接发送。

    Returns:
        处理结果。
    """
    pc = cfg.platform(plan.platform)
    if not assume_yes and not sys.stdin.isatty():
        print("非交互环境必须显式加 --yes 才会发送消息。", file=sys.stderr)
        return EXIT_CONFIG
    if not plan.items:
        print("计划中没有待投递条目。")
        return EXIT_OK

    day_remaining = max(0, pc.limit_per_day - storage.count_sent_today(pc.name))
    if day_remaining <= 0:
        print(f"今日配额已用完（上限 {pc.limit_per_day}），不再发送。")
        return EXIT_OK

    limiter = RateLimiter(
        cfg.defaults.min_interval_seconds,
        cfg.defaults.max_interval_seconds,
        rng=random.Random(),
    )
    all_yes = assume_yes
    sent = failed = skipped = 0
    requires_action = False
    stop_reason = ""
    records: list[dict] = []

    def record(item, status: str, error: str = "") -> None:
        """把单条计划的处理结果追加到结果列表。

        Args:
            item: 当前处理的计划条目。
            status: 本条处理状态。
            error: 本条处理错误信息。

        Returns:
            处理结果。
        """
        records.append(
            {
                "job_id": item.job.job_id,
                "title": item.job.title,
                "status": status,
                "error": error,
            }
        )

    print(f"开始投递：{plan.run_id}（今日剩余额度 {day_remaining}）")
    for idx, item in enumerate(plan.items, 1):
        if day_remaining <= 0:
            stop_reason = "今日配额已用完"
            break
        row = storage.get(plan.platform, item.job.job_id)
        if row is not None and row["status"] in ("sent", "unknown", "requires_action"):
            print(f"[{idx}] 跳过（台账状态 {row['status']}）：{item.job.title}")
            skipped += 1
            record(item, row["status"], "台账已存在")
            continue
        if row is not None and row["status"] == "planned" and row["run_id"] != plan.run_id:
            print(f"[{idx}] 跳过（已被其他计划占用）：{item.job.title}")
            skipped += 1
            continue

        if not all_yes:
            print(
                f"\n[{idx}] {item.job.title} · {item.job.company} · {item.job.salary} · "
                f"{item.match.score} 分"
            )
            print(f"招呼语：{item.greeting}")
            answer = input("发送？[y]发送 [n]跳过 [a]全部发送 [q]退出：").strip().lower()
            if answer == "q":
                stop_reason = "用户退出"
                break
            if answer == "a":
                all_yes = True
            elif answer != "y":
                print("  已跳过")
                skipped += 1
                continue

        limiter.before_send()
        print(f"[{idx}] 发送 → {item.job.company} · {item.job.title}")
        result = adapter.send_greeting(item.job, item.greeting)
        if result.ok:
            storage.mark_sent(plan.platform, item.job.job_id, result.evidence)
            sent += 1
            day_remaining -= 1
            print(f"  已投递（{result.evidence}）")
            record(item, "sent")
        elif result.requires_action:
            storage.mark_status(plan.platform, item.job.job_id, "requires_action", result.error)
            failed += 1
            requires_action = True
            stop_reason = "触发验证码/风控"
            print(f"  需人工处理，已停机：{result.error}")
            record(item, "requires_action", result.error)
            break
        elif result.uncertain:
            storage.mark_status(plan.platform, item.job.job_id, "unknown", result.error)
            failed += 1
            print(f"  发送结果未确认：{result.error}")
            record(item, "unknown", result.error)
        else:
            storage.mark_status(plan.platform, item.job.job_id, "failed", result.error)
            failed += 1
            print(f"  失败：{result.error}")
            record(item, "failed", result.error)

    status = "aborted" if requires_action else ("partial" if stop_reason else "completed")
    storage.finish_run(plan.run_id, sent, failed, status, stop_reason)

    result_path = plan_path.with_suffix(".result.json")
    result_path.write_text(
        json.dumps(
            {
                "run_id": plan.run_id,
                "platform": plan.platform,
                "finished_at": iso(now_local()),
                "sent": sent,
                "failed": failed,
                "skipped": skipped,
                "stop_reason": stop_reason,
                "items": records,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    print("")
    print(f"完成：已投递 {sent}，失败/待确认 {failed}，跳过 {skipped}")
    if stop_reason:
        print(f"停止原因：{stop_reason}")
    print(f"结果文件：{result_path}")
    if requires_action:
        return EXIT_RISK
    return EXIT_PARTIAL if failed else EXIT_OK


def _resolve_plan_path(cfg: Config, value: str) -> Path:
    """解析计划文件路径或 run id 对应的计划文件。

    Args:
        cfg: 已加载的配置对象。
        value: 日志级别或配置值。

    Returns:
        处理结果。
    """
    candidate = Path(value).expanduser()
    if candidate.is_file():
        return candidate.resolve()
    in_plans = cfg.storage.plans_dir / f"{value}.json"
    if in_plans.is_file():
        return in_plans
    raise ConfigError(f"找不到计划文件：{value}（可传绝对路径或 data/plans 下的 run_id）")


def _check_browser() -> tuple[bool, str]:
    """检查系统浏览器是否可用。

    Returns:
        处理结果。
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return False, "未安装 playwright"

    override = os.environ.get("JOBBOT_CHROMIUM", "").strip()
    if override:
        return Path(override).exists(), override
    pw = None
    try:
        pw = sync_playwright().start()
        executable = pw.chromium.executable_path
        if Path(executable).exists():
            return True, executable
        system = find_system_chromium()
        if system:
            return True, f"{system}（系统浏览器）"
        return False, executable
    except Exception as exc:
        return False, f"检查失败：{exc}"
    finally:
        if pw is not None:
            try:
                pw.stop()
            except Exception:
                pass


def cmd_init(args) -> int:
    """创建包含配置模板、扩展和验收工具的独立工作区。

    Args:
        args: 命名空间参数。

    Returns:
        处理结果。
    """
    target = Path(args.path).expanduser().resolve()
    if target.exists() and any(target.iterdir()) and not args.force:
        print(f"目标目录非空：{target}；确认覆盖请加 --force", file=sys.stderr)
        return EXIT_CONFIG
    target.mkdir(parents=True, exist_ok=True)
    resources = importlib.resources.files("jobbot").joinpath("resources")
    for name in ("config", "extension", "data"):
        source = resources.joinpath(name)
        if source.is_dir():
            shutil.copytree(source, target / name, dirs_exist_ok=True)
    config_dir = target / "config"
    shutil.copy2(
        resources.joinpath("config/config.example.yaml"), config_dir / "config.yaml"
    )
    shutil.copy2(
        resources.joinpath("config/profile.example.yaml"), config_dir / "profile.yaml"
    )
    launcher = resources.joinpath("start_jobbot.py")
    if launcher.is_file():
        shutil.copy2(launcher, target / "start_jobbot.py")
        (target / "start_jobbot.py").chmod(0o755)
    for name in ("data", "logs", "reports"):
        (target / name).mkdir(exist_ok=True)
    print(f"已创建工作区：{target}")
    print("下一步：编辑 config/profile.yaml，运行 jobbot --config config/config.yaml sync-profile，再运行 doctor")
    return EXIT_OK


def _packaged_resources_status() -> tuple[bool, str]:
    """检查安装包中的产品资源是否完整。

    Returns:
        元组第一项表示资源是否齐全，第二项为人类可读的检查说明。
    """
    resources = importlib.resources.files("jobbot").joinpath("resources")
    required = (
        "start_jobbot.py",
        "config/config.example.yaml",
        "config/profile.example.yaml",
        "extension/manifest.json",
        "data/verify-20261104/audit_run.py",
    )
    missing = [name for name in required if not resources.joinpath(name).is_file()]
    if missing:
        return False, "缺少：" + "、".join(missing)
    return True, f"完整（{len(required)} 项关键资源）"


def cmd_sync_profile(args, cfg: Config, profile: Profile) -> int:
    """从当前简历配置生成扩展使用的候选人档案。

    Args:
        args: 命名空间参数。
        cfg: 已加载的配置对象。
        profile: 已加载的简历档案。

    Returns:
        0 表示同步成功，2 表示配置错误。
    """
    path = sync_extension_profile(cfg, profile)
    print(f"扩展档案已同步：{path}")
    print(f"当前使用者：{profile.name} · {profile.target_title}")
    return EXIT_OK


def cmd_doctor(args, cfg: Config, profile: Profile) -> int:
    """执行配置、简历、浏览器、AI 与登录态自检。

    Args:
        args: 命名空间参数。
        cfg: 已加载的配置对象。
        profile: 已加载的简历档案。

    Returns:
        处理结果。
    """
    print("== 配置 ==")
    print(f"版本：{__version__}")
    resources_ok, resources_info = _packaged_resources_status()
    print(f"产品资源：{resources_info}")
    print(f"配置文件：{cfg.path}")
    print(f"项目根目录：{cfg.root}")
    for name, pc in cfg.platforms.items():
        if pc.enabled:
            cities = "、".join(city.name for city in pc.search_cities) or pc.city
            print(
                f"平台：{name} · {cities} · 每次 {pc.limit_per_run} · 每日 {pc.limit_per_day}"
            )
    print(f"关键词：{'、'.join(cfg.search.keywords)}")
    print(f"排除词：{'、'.join(cfg.search.exclude_keywords) or '无'}")
    print(f"排除公司：{'、'.join(cfg.search.exclude_companies) or '无'}")
    print(
        f"最低分：{cfg.defaults.min_score}　"
        f"发送间隔：{cfg.defaults.min_interval_seconds}-{cfg.defaults.max_interval_seconds}s"
    )

    print("\n== AI ==")
    if not cfg.ai.enabled:
        print("AI：已关闭（使用规则 + 模板）")
    else:
        print(
            f"选择：{cfg.ai.provider}　回退：{cfg.ai.fallback or '无'}"
            f"　AI 精排：{'开' if cfg.ai.use_for_scoring else '关'}"
        )
        ai_client = AIClient(cfg.ai, profile)
        statuses = ai_client.statuses()
        for name, provider in cfg.ai.providers.items():
            status = statuses[name]
            state = (
                f"可用（{status.detail}）"
                if status.ok
                else f"不可用：{status.detail}"
            )
            params = ""
            if provider.type == "ollama":
                params = (
                    f" [budget={provider.thinking_budget}"
                    f" ctx={provider.num_ctx}"
                    f" timeout={provider.timeout_seconds:g}s]"
                )
            print(
                f"  {name}: {provider.type}/{provider.model} @ {provider.base_url} · {state}{params}"
            )
        if args.ai_test:
            print("推理测试中（本地模型冷启动可能需要约 2 分钟）……")
            status = ai_client.prepare()
            print(f"生效 provider：{ai_client.last_provider or '无'} · {status.detail}")
            ai_ok = False
            if status.ok:
                ok, text, elapsed = ai_client.ping()
                ai_ok = ok
                print(
                    f"推理测试：{'成功' if ok else '失败'} · {elapsed:.1f}s · "
                    f"返回：{text[:80]!r}"
                )
                if not ok:
                    print("提示：本地模型思考过长，可增大 thinking_budget 或改用 --ai online。")
            unloaded = ai_client.unload_all_local()
            if unloaded:
                print(f"已卸载本地模型：{'、'.join(unloaded)}")
            if not ai_ok:
                return EXIT_CONFIG

    print("\n== 简历 ==")
    print(
        f"{profile.name} · {profile.age} 岁 · {profile.years_experience} 年经验 · "
        f"{profile.target_title} · {profile.location} · 期望 "
        f"{profile.expected_salary_k[0]}-{profile.expected_salary_k[1]}K"
    )

    print("\n== 台账 ==")
    storage = Storage(cfg.storage.db)
    print(f"{cfg.storage.db}")
    print(f"累计状态：{format_counts(storage.status_counts())}")

    print("\n== 浏览器 ==")
    browser_ok, info = _check_browser()
    print(f"{'可用' if browser_ok else '不可用'}：{info}")
    if not browser_ok:
        print("提示：运行 `playwright install chromium`，或设置 JOBBOT_CHROMIUM 指向本机 Chrome/Chromium")

    pc = cfg.platform(args.platform)
    if pc.user_data_dir:
        holders = find_profile_instances(pc.user_data_dir)
        if holders:
            since_min = int((datetime.now() - datetime.fromtimestamp(holders[0][1])).total_seconds() // 60)
            print(
                f"profile「{pc.user_data_dir}」正被 {len(holders)} 个浏览器进程占用，"
                f"最早的起于约 {since_min} 分钟前（pid {holders[0][0]}）"
            )
            print(
                "提示：改过 extension/ 之后要先关掉那个窗口再起浏览器 —— "
                "否则 --load-extension 只是把 URL 交给旧实例，跑的还是旧代码（缺 passed 字段会一律不发）"
            )
        else:
            print(f"profile 空闲，可直接起扩展浏览器：{pc.user_data_dir}")

    print("\n== 登录 ==")
    if args.live:
        pc = cfg.platform(args.platform)
        adapter = _make_adapter(cfg, profile, pc.name, headless=False)
        try:
            logged_in = adapter.check_login()
            print("已登录" if logged_in else "未登录，请运行 jobbot login")
        finally:
            adapter.close()
        if not logged_in:
            return EXIT_LOGIN
    else:
        print("未检查（加 --live 会打开浏览器读取登录态）")
    return EXIT_OK if browser_ok and resources_ok else EXIT_CONFIG


def _login_cookie_present(
    profile_dir: Path, platform_name: str = "boss", selectors_path: Path | None = None
) -> bool:
    """检查平台 profile 中是否存在有效登录 Cookie。

    Args:
        profile_dir: profile_dir 参数。
        platform_name: 平台名称。
        selectors_path: selectors_path 参数。

    Returns:
        处理结果。
    """
    host = "zhipin" if platform_name == "boss" else "zhaopin"
    names = set(LOGIN_COOKIES) if platform_name == "boss" else {"at", "uid"}
    if selectors_path:
        selectors = load_selectors(selectors_path)
        login = selectors.get("login") or {}
        host = str(login.get("host") or host)
        configured_names = login.get("cookie_names")
        if configured_names:
            names = set(configured_names)
    databases = (
        profile_dir / "Default" / "Cookies",
        profile_dir / "Default" / "Network" / "Cookies",
    )
    for db in databases:
        if not db.exists():
            continue
        try:
            conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=2)
            try:
                rows = conn.execute(
                    "SELECT name FROM cookies WHERE host_key LIKE ?", (f"%{host}%",)
                ).fetchall()
            finally:
                conn.close()
        except sqlite3.Error:
            continue
        if {row[0] for row in rows} & names:
            return True
    return False


def _manual_login(platform, timeout: int) -> int:
    """打开浏览器等待用户手工完成平台登录。

    Args:
        platform: 平台配置对象。
        timeout: 等待收官的超时秒数。

    Returns:
        处理结果。
    """
    profile_dir = platform.user_data_dir
    if profile_dir is None:
        print(f"{platform.name} 平台缺少 user_data_dir 配置", file=sys.stderr)
        return EXIT_CONFIG
    profile_dir.mkdir(parents=True, exist_ok=True)
    if _login_cookie_present(profile_dir, platform.name, platform.selectors):
        print("当前已是登录状态，无需重复登录。")
        return EXIT_OK

    login_url = "https://www.zhipin.com/web/user/?ka=header-login"
    if platform.selectors:
        login_url = load_selectors(platform.selectors).get("login_url", login_url)
    executable = os.environ.get("JOBBOT_CHROMIUM", "").strip() or find_system_chromium()
    if not executable:
        print("未找到 Chromium/Chrome，请设置 JOBBOT_CHROMIUM", file=sys.stderr)
        return EXIT_CONFIG

    command = [
        executable,
        f"--user-data-dir={profile_dir}",
        "--no-first-run",
        "--no-default-browser-check",
        login_url,
    ]
    print(f"已用系统 Chromium 打开 {platform.name} 登录页（不经 Playwright）。")
    print("请完成登录；若出现安全验证请人工处理。登录成功后关闭浏览器窗口。")
    subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _login_cookie_present(profile_dir, platform.name, platform.selectors):
            print("登录成功，登录态已保存。请关闭登录浏览器后再运行 jobbot plan。")
            return EXIT_OK
        time.sleep(2)
    print(f"登录超时（{timeout}s）：未检测到登录 Cookie。", file=sys.stderr)
    return EXIT_LOGIN


def cmd_login(args, cfg: Config, profile: Profile) -> int:
    """执行指定平台的手工登录流程。

    Args:
        args: 命名空间参数。
        cfg: 已加载的配置对象。
        profile: 已加载的简历档案。

    Returns:
        处理结果。
    """
    pc = cfg.platform(args.platform)
    return _manual_login(pc, args.timeout)


def _prepare_ai(cfg: Config, profile: Profile, logger: logging.Logger) -> AIClient:
    """按配置创建并检查 AI 客户端。

    Args:
        cfg: 已加载的配置对象。
        profile: 已加载的简历档案。
        logger: 日志记录器。

    Returns:
        处理结果。
    """
    client = AIClient(cfg.ai, profile, logger)
    if not cfg.ai.enabled:
        logger.info("AI 已关闭，使用规则评分 + 模板招呼语")
        return client
    status = client.prepare()
    if status.ok:
        logger.info("AI：%s · %s · %s", status.provider, status.model, status.detail)
    else:
        logger.warning("AI 不可用（%s），本次使用规则评分 + 模板招呼语", status.detail)
    return client


def cmd_plan(args, cfg: Config, profile: Profile) -> int:
    """生成不发送消息的投递计划。

    Args:
        args: 命名空间参数。
        cfg: 已加载的配置对象。
        profile: 已加载的简历档案。

    Returns:
        处理结果。
    """
    logger = logging.getLogger("jobbot")
    platform_name = cfg.platform(args.platform).name
    storage = Storage(cfg.storage.db)
    adapter = _make_adapter(cfg, profile, platform_name, fixture=args.fixture, logger=logger)
    try:
        if not adapter.check_login():
            print("未登录或登录态失效，请先运行：jobbot login", file=sys.stderr)
            return EXIT_LOGIN
        ai_client = _prepare_ai(cfg, profile, logger)
        planner = Planner(cfg, profile, storage, adapter, ai_client, logger)
        plan, path = planner.build_plan(platform_name, args.limit)
        print(format_plan(plan))
        print(f"\n计划文件：{path}")
        if not plan.items:
            print("没有入选职位：可检查关键词/城市/最低分，或查看上面的跳过原因。")
        return EXIT_OK
    finally:
        adapter.close()


def build_plan_url(
    cfg: Config, platform_name: str, run_id: str, limit: int | None = None, bridge_port: int = 8765
) -> str:
    """把配置里的搜索口径拼成扩展 auto_plan 的入口 URL；扩展侧缺省值与配置不一致时以配置为准。

    Args:
        cfg: 已加载的配置对象。
        platform_name: 目标平台名称。
        run_id: 本场 run 标识。
        limit: 本次入选数量覆盖值；为空时使用平台配置。
        bridge_port: 扩展连接本地桥的端口。

    Returns:
        带配置哈希参数的自动计划入口 URL。
    """
    if not 1 <= bridge_port <= 65535:
        raise ConfigError(f"桥端口必须是 1-65535：{bridge_port}")
    pc = cfg.platform(platform_name)
    cities = pc.search_cities
    if not cities:
        raise ConfigError(f"平台 {platform_name} 没有配置城市，无法生成交互入口 URL")
    keywords = list(cfg.search.keywords)
    if not keywords:
        raise ConfigError("config.search.keywords 为空，无法生成交互入口 URL")
    if pc.name == "51job" and (not pc.resume_local_name or not pc.resume_non_local_name):
        raise ConfigError("51job 需要配置 resume_names.local 与 resume_names.non_local")
    template = load_selectors(pc.selectors)["search_url"]
    params = {
        "jobbot_auto": "auto_plan",
        "jobbot_run": run_id,
        "jobbot_cities": ",".join(f"{c.code}:{c.name}" for c in cities),
        "jobbot_keywords": ",".join(keywords),
        "jobbot_limit": str(limit if limit is not None else pc.limit_per_run),
        "jobbot_max_pages": str(cfg.search.max_pages),
        "jobbot_exclude": ",".join(cfg.search.exclude_keywords),
        "jobbot_exclude_companies": ",".join(cfg.search.exclude_companies),
        "jobbot_exclude_title": ",".join(cfg.search.exclude_title),
        "jobbot_dedupe_days": str(cfg.defaults.dedupe_window_days),
        "jobbot_title_keywords": ",".join(cfg.search.title_keywords),
        "jobbot_min_interval_seconds": str(cfg.defaults.min_interval_seconds),
        "jobbot_max_interval_seconds": str(cfg.defaults.max_interval_seconds),
        "jobbot_min_navigation_interval_seconds": str(cfg.defaults.min_navigation_interval_seconds),
        "jobbot_max_navigation_interval_seconds": str(cfg.defaults.max_navigation_interval_seconds),
        "jobbot_resume_local": pc.resume_local_name,
        "jobbot_resume_non_local": pc.resume_non_local_name,
        "jobbot_bridge_port": str(bridge_port),
    }
    base = template.format(
        query=quote(keywords[0]), city_code=cities[0].code, city_name=quote(cities[0].name)
    )
    return f"{base}#" + "&".join(f"{k}={quote(v, safe=':,')}" for k, v in params.items())


def cmd_plan_url(args, cfg: Config, profile: Profile) -> int:
    """按当前配置生成扩展自动计划入口 URL。

    Args:
        args: 命名空间参数。
        cfg: 已加载的配置对象。
        profile: 已加载的简历档案。

    Returns:
        处理结果。
    """
    platform_name = cfg.platform(args.platform).name
    run_id = args.run or f"{platform_name}{int(time.time())}"
    url = build_plan_url(cfg, platform_name, run_id, limit=args.limit, bridge_port=args.port)
    print(url)
    if args.explain:
        pc = cfg.platform(platform_name)
        print(
            "\n参数来源（改 YAML 后重跑本命令即可，不用手拼）：",
            file=sys.stderr,
        )
        print(f"  jobbot_cities          ← platforms.{platform_name}.cities = "
              f"{'、'.join(c.name for c in pc.search_cities)}", file=sys.stderr)
        print(f"  jobbot_keywords        ← search.keywords = {'、'.join(cfg.search.keywords)}",
              file=sys.stderr)
        print(f"  jobbot_limit           ← platforms.{platform_name}.limit_per_run = {pc.limit_per_run}"
              + (f"（本次被 --limit {args.limit} 覆盖）" if args.limit is not None else ""),
              file=sys.stderr)
        print(f"  jobbot_max_pages       ← search.max_pages = {cfg.search.max_pages}",
              file=sys.stderr)
        print(f"  jobbot_exclude         ← search.exclude_keywords（{len(cfg.search.exclude_keywords)} 条）",
              file=sys.stderr)
        print(f"  jobbot_exclude_companies ← search.exclude_companies（{len(cfg.search.exclude_companies)} 条）",
              file=sys.stderr)
        print(f"  jobbot_exclude_title   ← search.exclude_title（{len(cfg.search.exclude_title)} 条）",
              file=sys.stderr)
        print(f"  jobbot_title_keywords  ← search.title_keywords（{len(cfg.search.title_keywords)} 条）",
              file=sys.stderr)
        print(f"  jobbot_dedupe_days     ← defaults.dedupe_window_days = {cfg.defaults.dedupe_window_days}",
              file=sys.stderr)
        print(f"  jobbot_min_interval_seconds ← defaults.min_interval_seconds = {cfg.defaults.min_interval_seconds}",
              file=sys.stderr)
        print(f"  jobbot_max_interval_seconds ← defaults.max_interval_seconds = {cfg.defaults.max_interval_seconds}",
              file=sys.stderr)
        print(f"  jobbot_min_navigation_interval_seconds ← defaults.min_navigation_interval_seconds = "
              f"{cfg.defaults.min_navigation_interval_seconds}", file=sys.stderr)
        print(f"  jobbot_max_navigation_interval_seconds ← defaults.max_navigation_interval_seconds = "
              f"{cfg.defaults.max_navigation_interval_seconds}", file=sys.stderr)
        print(f"  jobbot_resume_local     ← platforms.{platform_name}.resume_names.local", file=sys.stderr)
        print(f"  jobbot_resume_non_local ← platforms.{platform_name}.resume_names.non_local", file=sys.stderr)
        print(f"  jobbot_bridge_port     ← --port = {args.port}", file=sys.stderr)
        print(f"  jobbot_run             ← --run 或 {platform_name}<时间戳>（同 id 会续跑旧计划，换一批就换 id）",
              file=sys.stderr)
    return EXIT_OK


def cmd_apply(args, cfg: Config, profile: Profile) -> int:
    """执行已有投递计划，默认要求逐条确认。

    Args:
        args: 命名空间参数。
        cfg: 已加载的配置对象。
        profile: 已加载的简历档案。

    Returns:
        处理结果。
    """
    logger = logging.getLogger("jobbot")
    if not args.yes and not sys.stdin.isatty():
        print("非交互环境必须显式加 --yes 才会发送消息。", file=sys.stderr)
        return EXIT_CONFIG
    plan_path = _resolve_plan_path(cfg, args.plan)
    plan = load_plan_file(plan_path)
    pc = cfg.platform(plan.platform)
    storage = Storage(cfg.storage.db)
    adapter = _make_adapter(cfg, profile, pc.name, logger=logger)
    try:
        if not adapter.check_login():
            print("未登录或登录态失效，请先运行：jobbot login", file=sys.stderr)
            return EXIT_LOGIN
        return _apply_plan(cfg, storage, adapter, plan, plan_path, args.yes)
    finally:
        adapter.close()


def cmd_run(args, cfg: Config, profile: Profile) -> int:
    """连续执行计划和经确认的发送流程。

    Args:
        args: 命名空间参数。
        cfg: 已加载的配置对象。
        profile: 已加载的简历档案。

    Returns:
        处理结果。
    """
    logger = logging.getLogger("jobbot")
    platform_name = cfg.platform(args.platform).name
    storage = Storage(cfg.storage.db)
    adapter = _make_adapter(cfg, profile, platform_name, fixture=args.fixture, logger=logger)
    try:
        if not adapter.check_login():
            print("未登录或登录态失效，请先运行：jobbot login", file=sys.stderr)
            return EXIT_LOGIN
        ai_client = _prepare_ai(cfg, profile, logger)
        planner = Planner(cfg, profile, storage, adapter, ai_client, logger)
        plan, path = planner.build_plan(platform_name, args.limit)
        print(format_plan(plan))
        print(f"\n计划文件：{path}")
        if not args.yes:
            print("\n未发送（默认只读）。审阅后运行：")
            print(f"  jobbot apply --plan {path} --yes")
            return EXIT_OK
        if not plan.items:
            print("没有可投递条目，结束。")
            return EXIT_OK
        return _apply_plan(cfg, storage, adapter, plan, path, True)
    finally:
        adapter.close()


def cmd_report(args, cfg: Config, profile: Profile) -> int:
    """刷新并打印当前台账日报。

    Args:
        args: 命名空间参数。
        cfg: 已加载的配置对象。
        profile: 已加载的简历档案。

    Returns:
        处理结果。
    """
    try:
        day = date.fromisoformat(args.date) if args.date else date.today()
    except ValueError:
        print(f"日期格式应为 YYYY-MM-DD：{args.date}", file=sys.stderr)
        return EXIT_CONFIG
    platform = cfg.platform(args.platform).name if args.platform else None
    storage = Storage(cfg.storage.db)
    # 不带 `--platform` 时把"全部"与当天真出现过的每个平台各刷一遍：
    # 只刷其中一份会让另一份停在旧内容上，而文件名里的日期读的人默认它就是那天最新的事实。
    if platform:
        wrote = [write_daily_report(storage, cfg.storage.reports_dir, day, platform)]
    else:
        wrote = refresh_daily_reports(storage, cfg.storage.reports_dir, day, cfg.storage.verdicts)
    for path, counts in wrote:
        print(f"{day.isoformat()} 台账：{format_counts(counts)}")
        print(f"日报：{path}")
    return EXIT_OK


def _area_map(cfg: Config) -> dict[str, str]:
    """从判定流水 `data/verdicts.jsonl` 回推 `job_id → 地区`（扩展每条判定都带了 `area` 原文）。

    这是给"加列之前那批历史行"用的**唯一可信来源**：地区不许由城市配置或公司名猜出来。

    Args:
        cfg: 已加载的配置对象。

    Returns:
        job_id 到地区原文的映射。
    """
    mapping: dict[str, str] = {}
    流水 = cfg.storage.verdicts
    if not 流水.exists():
        return mapping
    for line in 流水.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        job_id, area = str(row.get("job_id") or ""), str(row.get("area") or "").strip()
        if job_id and area:
            mapping[job_id] = area
    return mapping


def cmd_backfill_area(args, cfg: Config, profile: Profile) -> int:
    """从现有记录回填地区字段。

    Args:
        args: 命名空间参数。
        cfg: 已加载的配置对象。
        profile: 已加载的简历档案。

    Returns:
        处理结果。
    """
    storage = Storage(cfg.storage.db)
    mapping = _area_map(cfg)
    待填 = storage.areas_missing()
    written, missing = storage.backfill_areas(mapping)
    print(f"流水可回推的地区={len(mapping)} 条｜台账空地区={待填} 行｜本次填上={written} 行｜"
          f"流水里也找不到={missing} 行（这些继续念「未记地区」，不猜）")
    if missing:
        print("  填不上的那些：", file=sys.stderr)
        for job_id, company, title in storage.missing_area_rows():
            print(f"    {company} / {title}（job_id={job_id}）", file=sys.stderr)
    if written:
        for path, _counts in refresh_daily_reports(
                storage, cfg.storage.reports_dir, date.today(), cfg.storage.verdicts):
            print(f"日报刷新：{path}")
    return EXIT_OK


def cmd_demo(args, cfg: Config, profile: Profile) -> int:
    """运行离线演示流水线。

    Args:
        args: 命名空间参数。
        cfg: 已加载的配置对象。
        profile: 已加载的简历档案。

    Returns:
        处理结果。
    """
    logger = logging.getLogger("jobbot")
    example = cfg.root / "examples" / "sample_jobs.json"
    if not example.exists():
        print(f"缺少离线示例数据：{example}", file=sys.stderr)
        return EXIT_CONFIG

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    demo_root = cfg.root / "data" / f"demo-{stamp}"
    storage_cfg = replace(
        cfg.storage,
        db=demo_root / "jobbot.sqlite3",
        plans_dir=demo_root / "plans",
        reports_dir=demo_root / "reports",
        debug_dir=demo_root / "debug",
    )
    demo_cfg = replace(
        cfg,
        storage=storage_cfg,
        defaults=replace(cfg.defaults, min_interval_seconds=0.0, max_interval_seconds=0.0),
        ai=replace(cfg.ai, enabled=False),
    )
    pc = demo_cfg.platform(args.platform)
    storage = Storage(storage_cfg.db)
    adapter = FixtureAdapter(
        pc, demo_cfg.search, demo_cfg.defaults, profile, logger, jobs_path=example
    )
    try:
        print("== 离线演示（不联网、不登录、不发送任何真实消息）==")
        planner = Planner(demo_cfg, profile, storage, adapter, None, logger)
        plan, path = planner.build_plan(pc.name)
        print(format_plan(plan))
        print(f"\n计划文件：{path}\n")
        if not plan.items:
            print("演示数据没有入选职位，请检查 examples/sample_jobs.json 与最低分设置。")
            return EXIT_CONFIG
        print("== 模拟投递（结果写入演示台账）==")
        code = _apply_plan(demo_cfg, storage, adapter, plan, path, True)
        duplicate_count = sum(
            # 这一行只是 demo 的复核读数，但口径必须与 planner／桥一致：
            # 只传 job_id 会漏掉「同公司同标题」那条支路，于是印出来的 N/M 比真拦的少。
            1 for job in adapter.all_jobs()
            if storage.is_duplicate(
                pc.name, job.job_id, job.company, job.title, demo_cfg.defaults.dedupe_window_days
            )[0]
        )
        print(
            f"\n== 去重复核 ==\n"
            f"{duplicate_count}/{len(adapter.all_jobs())} 个职位会被台账拦截，不会重复投递"
        )
        report_path, counts = write_daily_report(
            storage, storage_cfg.reports_dir, date.today(), pc.name
        )
        print(f"今日台账：{format_counts(counts)}")
        print(f"日报：{report_path}")
        print(f"演示目录：{demo_root}")
        return code
    finally:
        adapter.close()


def cmd_simulate(args, cfg: Config, profile: Profile) -> int:
    """使用离线职位数据模拟匹配与发送流程。

    Args:
        args: 命名空间参数。
        cfg: 已加载的配置对象。
        profile: 已加载的简历档案。

    Returns:
        处理结果。
    """
    from .models import Job
    from .simulation import simulate_jobs, write_simulation

    platform_name = args.platform or "boss"
    pc = cfg.platform(platform_name)
    path = Path(args.fixture).expanduser()
    if not path.is_file():
        print(f"模拟夹具不存在：{path}", file=sys.stderr)
        return EXIT_CONFIG
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, json.JSONDecodeError) as exc:
        print(f"模拟夹具解析失败：{exc}", file=sys.stderr)
        return EXIT_CONFIG
    items = data.get("jobs", []) if isinstance(data, dict) else data
    jobs = []
    for item in items:
        item = dict(item)
        item["platform"] = pc.name
        try:
            jobs.append(Job.from_dict(item))
        except TypeError:
            continue
    storage = Storage(cfg.storage.db)
    result = simulate_jobs(
        cfg,
        profile,
        storage,
        jobs,
        limit=args.limit,
        window_days=args.window_days,
        platform_name=platform_name,
    )
    print(
        f"模拟测试（不发送）：平台 {result['platform']}，城市 "
        f"{'、'.join(result['cities'])}，去重窗口 {result['window_days']} 天"
    )
    print(
        f"今日已投递 {result['sent_today']}，今日剩余额度 {result['day_remaining']}，"
        f"本次模拟入选 {len(result['selected'])}，实际现在会发送 {result['would_send_now']}"
    )
    if result["selected"]:
        print("\n入选（仅模拟，不会发送）：")
        for idx, item in enumerate(result["selected"], 1):
            job = item["job"]
            print(
                f"  {idx}. {item['score']}分 · {job['title']} · {job['company']} · "
                f"{job['salary']}"
            )
            print(f"     招呼语：{item['greeting']}")
    if result["skipped"]:
        print("\n跳过：")
        for item in result["skipped"]:
            print(f"  - {item['title']} / {item['company']}：{item['reason']}")
            for risk in item.get("risks") or []:
                print(f"      风险：{risk}")
    out = write_simulation(cfg, result)
    print(f"\n模拟报告：{out}")
    print("未写入投递台账、未向任何平台发送消息。")
    return EXIT_OK


def cmd_import_extension(args, cfg: Config, profile: Profile) -> int:
    """导入扩展导出的结果文件。

    Args:
        args: 命名空间参数。
        cfg: 已加载的配置对象。
        profile: 已加载的简历档案。

    Returns:
        处理结果。
    """
    from .extension_import import import_extension_file

    path = Path(args.file).expanduser()
    if not path.is_file():
        print(f"结果文件不存在：{path}", file=sys.stderr)
        return EXIT_CONFIG
    storage = Storage(cfg.storage.db)
    try:
        counts = import_extension_file(storage, path, args.platform)
    except (ValueError, json.JSONDecodeError) as exc:
        print(f"导入失败：{exc}", file=sys.stderr)
        return EXIT_CONFIG
    print(
        "导入完成："
        f"已发送 {counts['sent']}，待确认 {counts['unknown']}，"
        f"失败 {counts['failed']}，跳过 {counts['skipped']}"
    )
    print(f"台账：{cfg.storage.db}")
    return EXIT_OK


def cmd_bridge(args, cfg: Config, profile: Profile) -> int:
    """启动本地 AI 桥服务。

    Args:
        args: 命名空间参数。
        cfg: 已加载的配置对象。
        profile: 已加载的简历档案。

    Returns:
        处理结果。
    """
    from .bridge import serve_bridge

    serve_bridge(cfg, profile, args.port)
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    """构建命令行参数解析器。

    Returns:
        处理结果。
    """
    parser = argparse.ArgumentParser(
        prog="jobbot",
        description="AI 简历投递机器人：搜索职位 → 匹配评分 → 生成招呼语 → 人工确认投递。",
        epilog=(
            "退出码：0 成功；2 配置/参数错误；3 需要登录；4 页面结构/适配器错误；"
            "5 有条目失败；6 触发验证码或风控；130 中断。"
        ),
    )
    parser.add_argument("--config", default="config/config.yaml", help="配置文件路径")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--db", default=None, help="覆盖台账数据库路径")
    parser.add_argument(
        "--ai", default=None, metavar="PROVIDER", help="覆盖 AI provider：local / online / off"
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="输出调试日志")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("init", help="创建独立工作区（配置模板、扩展、启动器、验收工具）")
    p.add_argument("--path", default="jobbot-workspace", help="目标目录")
    p.add_argument("--force", action="store_true", help="允许覆盖目标目录中的同名文件")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("sync-profile", help="从 config/profile.yaml 生成扩展候选人档案")
    p.set_defaults(func=cmd_sync_profile)

    p = sub.add_parser("doctor", help="自检配置、浏览器、登录态")
    p.add_argument("--platform", default=None)
    p.add_argument("--live", action="store_true", help="打开浏览器检查登录态")
    p.add_argument("--ai-test", action="store_true", help="实际调用一次 AI 并报告延迟")
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("login", help="用系统 Chromium 手工扫码登录")
    p.add_argument("--platform", default=None)
    p.add_argument("--timeout", type=int, default=300, help="等待扫码秒数")
    p.set_defaults(func=cmd_login)

    p = sub.add_parser("plan", help="生成投递计划（不发送）")
    p.add_argument("--platform", default=None)
    p.add_argument("--limit", type=int, default=None, help="本次最多入选数量")
    p.add_argument("--fixture", default=None, help="离线职位 JSON（演示/测试）")
    p.set_defaults(func=cmd_plan)

    p = sub.add_parser(
        "plan-url",
        help="按配置生成浏览器扩展 auto_plan 的入口 URL（打印到 stdout，不联网不发送）",
    )
    p.add_argument("--platform", default=None)
    p.add_argument("--limit", type=int, default=None, help="覆盖 platforms.<平台>.limit_per_run")
    p.add_argument("--run", default=None, help="指定 jobbot_run（默认 <平台><时间戳>；同 id 会续跑旧计划）")
    p.add_argument("--port", type=int, default=8765, help="扩展连接本地桥的端口")
    p.add_argument("--explain", action="store_true", help="stderr 打印每个参数的配置来源")
    p.set_defaults(func=cmd_plan_url)

    p = sub.add_parser("apply", help="执行计划（默认逐条确认）")
    p.add_argument("--plan", required=True, help="计划文件路径或 run_id")
    p.add_argument("--yes", action="store_true", help="跳过逐条确认，全部发送")
    p.set_defaults(func=cmd_apply)

    p = sub.add_parser("run", help="plan + apply 一条命令")
    p.add_argument("--platform", default=None)
    p.add_argument("--limit", type=int, default=None)
    p.add_argument("--yes", action="store_true", help="生成计划后直接发送")
    p.add_argument("--fixture", default=None, help=argparse.SUPPRESS)
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("report", help="生成当日台账与日报")
    p.add_argument("--date", default=None, help="YYYY-MM-DD，默认今天")
    p.add_argument("--platform", default=None)
    p.set_defaults(func=cmd_report)

    p = sub.add_parser(
        "backfill-area",
        help="用判定流水回推台账里空着的地区（只填空、不改已有值），并刷新当天日报",
    )
    p.set_defaults(func=cmd_backfill_area)

    p = sub.add_parser("demo", help="离线跑通全流水线（不联网）")
    p.add_argument("--platform", default=None)
    p.set_defaults(func=cmd_demo)

    p = sub.add_parser("bridge", help="启动浏览器扩展的本地 AI 桥")
    p.add_argument("--port", type=int, default=8765)
    p.set_defaults(func=cmd_bridge)

    p = sub.add_parser("import-extension", help="导入扩展发送结果到主台账")
    p.add_argument("--platform", default="boss")
    p.add_argument("--file", required=True, help="jobbot-auto-send-result.json")
    p.set_defaults(func=cmd_import_extension)

    p = sub.add_parser("simulate", help="模拟投递（不发送、不写台账）")
    p.add_argument("--platform", default=None)
    p.add_argument(
        "--fixture",
        default="examples/simulation_jobs.json",
        help="模拟职位 JSON",
    )
    p.add_argument("--limit", type=int, default=None)
    p.add_argument("--window-days", type=int, default=None, help="同公司同职位去重天数")
    p.set_defaults(func=cmd_simulate)
    return parser


def main(argv: list[str] | None = None) -> int:
    """解析命令行、加载配置并分派命令。

    Args:
        argv: 命令行参数列表；为空时读取进程参数。

    Returns:
        处理结果。
    """
    parser = build_parser()
    args = parser.parse_args(argv)
    _setup_logging(args.verbose)
    if args.command == "init":
        return cmd_init(args)
    try:
        cfg = load_config(args.config)
        if args.db:
            cfg = replace(cfg, storage=replace(cfg.storage, db=Path(args.db).expanduser().resolve()))
        if args.ai:
            target = args.ai.strip()
            if target.lower() == "off":
                cfg = replace(cfg, ai=replace(cfg.ai, enabled=False))
            elif target not in cfg.ai.providers:
                print(
                    f"配置错误：未知 AI provider {target}；"
                    f"可用：{', '.join(cfg.ai.providers)}",
                    file=sys.stderr,
                )
                return EXIT_CONFIG
            else:
                providers = dict(cfg.ai.providers)
                providers[target] = replace(providers[target], enabled=True)
                cfg = replace(
                    cfg,
                    ai=replace(
                        cfg.ai,
                        enabled=True,
                        provider=target,
                        fallback=None,
                        providers=providers,
                    ),
                )
        profile = load_profile(cfg.profile_path)
    except ConfigError as exc:
        print(f"配置错误：{exc}", file=sys.stderr)
        return EXIT_CONFIG

    try:
        return args.func(args, cfg, profile)
    except KeyboardInterrupt:
        print("\n已中断。", file=sys.stderr)
        return 130
    except ConfigError as exc:
        print(f"配置错误：{exc}", file=sys.stderr)
        return EXIT_CONFIG
    except LoginRequired as exc:
        print(f"需要登录：{exc}", file=sys.stderr)
        return EXIT_LOGIN
    except RiskControlDetected as exc:
        print(f"已停机（风控/验证码）：{exc}", file=sys.stderr)
        return EXIT_RISK
    except (SelectorError, AdapterError) as exc:
        print(f"适配器错误：{exc}", file=sys.stderr)
        return EXIT_ADAPTER
