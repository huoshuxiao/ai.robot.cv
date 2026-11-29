"""提供浏览器扩展使用的本地 HTTP 桥，处理评分、精排、招呼语和发送补账。"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .ai import AIClient
from .config import Config, Profile
from .greeting import build_greeting, tail_defect
from .matcher import merge_ai_score, score_job
from .models import Job
from .storage import Storage, now_local

_AI_LOCK = threading.Lock()

# 《职位描述》尾部混进**列表页其它岗位**时留下的形状：`城市 职位名 薪资`（11-18 第一百三十一批查到）。
# 定义只留这一份：`data/verify-20261104/jd_card_pollution_probe.py` 也 import 它，
# 两处各写一遍必然漂移（今晚刚在排除词那两层看到同一个毛病）。
CITY_CARD_RE = re.compile(
    "(?:北京|上海|广州|深圳|杭州|大连|苏州|南京|成都|武汉|西安|天津|重庆|宁波|厦门|合肥|长沙|青岛)"
    " [^，。；\\n]{2,30}? \\d{1,3}-\\d{1,3}K"
)


def card_scan(text: object) -> tuple[int, int | None]:
    """返回（列表卡命中枚数, 第一枚的起点）；起点 None＝这段正文看不出被并过列表卡。

    只报数、不改判定：第 12 号的截不截（甲／甲′）还没裁，先把度量落在**每一行**流水上，
    这样"这一场有多少岗的分数可能来自隔壁岗"不必再去翻快照帧。
    要求"城市＋一段职位名＋薪资"三段齐全才算卡片：本岗自己写「Base 深圳 20-30K」不算（11-18 实测 0 命中）。

    Args:
        text: 待处理文本。

    Returns:
        (列表卡命中数, 首个命中起点或 None) 元组。"""
    串 = str(text or "")
    中 = CITY_CARD_RE.findall(串)
    首 = CITY_CARD_RE.search(串)
    return len(中), (首.start() if 首 else None)


# 第 12 号（甲′，11-18 第一百六十六批落生产）：**在桥入口**把正文截到第一枚列表卡之前，
# 让规则评分、排除词、AI 精排、招呼语提示词吃到的都是同一份干净 JD——
# 上一版只在喂排除词那一层收窄（`haystack`），于是"误杀救回来了、分数仍掺隔壁岗"，
# 现场就是本场已投出去的两枚：`7f95767e` hits=34 首卡@531 score=76、`5b5090e7` hits=10 首卡@1572 score=68。
# 下界 120 字的理由：本岗正文**自己开头**就可能写「城市 岗位 薪资」那种三段式，
# 卡出现在前 120 字内时无法证明它是隔壁岗的 ⇒ 宁可不截（不截＝维持旧行为，截错＝把本岗要求砍掉）。
CARD_TRIM_FROM = 120


def clean_description(text: object) -> str:
    """《职位描述》里属于本岗的那一段：第一枚列表卡（且出现在 120 字之后）之后的内容丢掉。

    Args:
        text: 待处理文本。

    Returns:
        首个晚于阈值的列表卡之前的岗位描述。"""
    串 = str(text or "")
    _, 首 = card_scan(串)
    if 首 is None or 首 < CARD_TRIM_FROM:
        return 串
    return 串[:首].rstrip()


def verdict_row(stage: str, job: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
    """流水里的一行判定。stage 区分 score / ai_score / greeting：
    过去只有招呼语那一腿写盘，被规则闸或精排拦下的岗位在文件里查不到，只能翻终端日志。

    Args:
        stage: 判定阶段，例如 score、ai_score 或 greeting。
        job: 扩展请求中的职位字典。
        result: 构造流水行所需的判定结果字典。

    Returns:
        可直接写入 JSONL 的判定行字典。"""
    row: dict[str, Any] = {
        "time": now_local().isoformat(timespec="seconds"),
        "stage": stage,
        "platform": str(job.get("platform") or "boss"),
        "job_id": result.get("job_id", ""),
        "title": str(job.get("title", ""))[:80],
        "company": str(job.get("company", ""))[:60],
        "area": str(job.get("area", ""))[:40],
        "score": result.get("score"),
        "min_score": result.get("min_score"),
        "passed": result.get("passed"),
        "risks": result.get("risks") or [],
        "source": result.get("source", ""),
        "error": result.get("error", ""),
    }
    # 正文形状三格（第 12 号丙：只加度量，一条判定都不动）
    卡数, 卡起点 = card_scan(job.get("description"))
    row["desc_chars"] = len(str(job.get("description") or ""))
    row["desc_card_hits"] = 卡数
    row["desc_first_card"] = 卡起点
    # 甲′落地后的配对量：喂给评分/排除词/AI 的其实是**这一格**的长度。
    # 只留 `desc_chars`（原始）会让人以为"截了还数得到 2000 字"，两格并排才看得出截了多少。
    row["desc_kept_chars"] = len(clean_description(job.get("description")))
    if result.get("greeting") is not None:
        row["greeting_chars"] = len(result.get("greeting") or "")
        # 天生 120 字与被砍到 120 字，在磁盘上原本长得一模一样：这里补上"模型写了多少"与"是否被截"。
        row["greeting_raw_chars"] = result.get("raw_chars", 0)
        row["greeting_truncated"] = bool(result.get("truncated"))
        # 这一枚决定"这条流水是不是一次独立生成"：缓存命中的行与上一条逐字相同，
        # 数覆盖率/相似度时若不摘掉，同一次生成会被数两次（11-06 的重注入实测就是把双问当成两条产出过）。
        row["cached"] = bool(result.get("cached"))
        # 正文前 80 字也要进流水：只有字数的话，事后想数「招呼语到底提了档案里的哪几条」就只能去
        # 翻台账＋存储碎片＋快照帧（11-06 数覆盖率时能凑到正文的只有 18 条，就是这个原因），
        # 而 `.ldb` 一 compaction 那些正文再也取不回来。流水是纯追加的，留头 80 字最便宜。
        row["greeting_head"] = str(result.get("greeting") or "")[:80]
        # 尾 40 字也要留：`head` 只有前 80 字，而 11-06 实测那条以「错误率控制在。」收尾的正文是 117 字，
        # 缺陷正好落在 80 字之外 ⇒ 只有 head 的流水对这类残句是**盲的**（数出来永远是 0，那种 0 不算读数）。
        row["greeting_tail"] = str(result.get("greeting") or "")[-40:]
        # 只报不拦：把缺陷写进流水，平台真跑一场就能数出残句率；要拦投递得先裁"拦下之后走模板还是重问"。
        row["greeting_tail_defect"] = tail_defect(str(result.get("greeting") or ""))
        # 回退的那一次：原因＋被作废的原文头 120 字。没有这两格，磁盘上只剩「回退了」，
        # 想知道「模型到底写成了什么」只能重跑一遍去赌同一句话（11-06 就是这么卡的）。
        row["greeting_reject_reason"] = str(result.get("reject_reason") or "")
        row["greeting_reject_head"] = str(result.get("reject_head") or "")[:120]
        # 「这次成功了，但上一稿被拒过」那两格：没有它们，重问救回的拒绝在磁盘上等于没发生过
        row["greeting_retried_reason"] = str(result.get("retried_reason") or "")
        row["greeting_retried_head"] = str(result.get("retried_head") or "")[:120]
        # 第 28 号（戊）留痕：切了几处。没有这格，"模板率降了"就分不清是模型变好还是我们改了句子。
        row["greeting_self_negation"] = int(result.get("self_negation") or 0)
        # 第 6 号的直接度量：分母＝`job_asks_ai`（与守卫触发同一把尺），分子＝这枚非空
        row["job_asks_ai"] = bool(result.get("job_asks_ai"))
        row["greeting_ai_material"] = str(result.get("ai_material") or "")
    if result.get("rule_score") is not None:
        row["rule_score"] = result.get("rule_score")
    if result.get("ai_fit") is not None:
        row["ai_fit"] = result.get("ai_fit")
        row["ai_applied"] = result.get("ai_applied")
        row["scoring_provider"] = result.get("scoring_provider")
    if result.get("ai_error"):
        row["ai_error"] = result.get("ai_error")
    if "duplicate" in result:
        # 台账去重拦下的那条也得在磁盘上留名，否则事后只看得到一个「分数没过闸」的假象
        row["duplicate"] = result.get("duplicate")
        row["duplicate_reason"] = result.get("duplicate_reason", "")
        if result.get("duplicate_check_error"):
            row["duplicate_check_error"] = result["duplicate_check_error"]
    if "skipped" in result:
        row["skipped"] = result.get("skipped")
    if result.get("reasons"):
        row["reasons"] = result.get("reasons")
    if result.get("elapsed") is not None:
        row["elapsed"] = result.get("elapsed")
    if result.get("queue_wait_seconds") is not None:
        row["queue_wait_seconds"] = result.get("queue_wait_seconds")
    return row


def record_verdict(cfg: Config, stage: str, job: dict[str, Any], result: dict[str, Any], logger=None) -> None:
    """将单条判定写入 JSONL 流水，写入失败时仅记录日志。

    Args:
        cfg: 完整项目配置。
        stage: 判定阶段，例如 score、ai_score 或 greeting。
        job: 扩展请求中的职位字典。
        result: 要写入流水的判定结果字典。
        logger: 日志记录器；为 None 时使用模块默认记录器。"""
    try:
        append_verdict(cfg.storage.verdicts, verdict_row(stage, job, result))
    except OSError as exc:
        if logger:
            logger.warning("判定写入 %s 失败：%s", cfg.storage.verdicts, exc)


def job_from_payload(payload: dict[str, Any]) -> Job:
    """将扩展请求载荷转换为职位模型并清理串岗描述。

    Args:
        payload: HTTP JSON 请求载荷。

    Returns:
        归一化后的 Job 对象。"""
    raw = payload.get("job") if isinstance(payload.get("job"), dict) else payload
    tags = raw.get("tags") or []
    if not isinstance(tags, list):
        tags = [str(tags)]
    return Job(
        platform=str(raw.get("platform") or payload.get("platform") or "boss"),
        job_id=str(raw.get("id") or "extension"),
        title=str(raw.get("title") or "Java后端开发工程师").strip(),
        company=str(raw.get("company") or "").strip(),
        salary=str(raw.get("salary") or "").strip(),
        salary_raw=str(raw.get("salaryRaw") or "").strip(),
        location=str(raw.get("area") or "大连").strip(),
        url=str(raw.get("url") or "").strip(),
        # 第 12 号甲′：入口就截。评分/排除词/精排/提示词四条路吃同一份干净正文，
        # "误杀救回、分数还掺隔壁岗"这种半拉子修法不会再出现（原始长度与命中数仍在流水上，见 `desc_*` 三格）。
        description=clean_description(str(raw.get("description") or "").strip())[:2000],
        tags=[str(tag).strip() for tag in tags if str(tag).strip()],
    )


def city_for_payload(cfg: Config, payload: dict[str, Any]) -> str:
    """按候选所属城市评分；扩展没带 searchCity（旧版/单城手工）时退回配置里那一个城市。

    Args:
        cfg: 完整项目配置。
        payload: HTTP JSON 请求载荷。

    Returns:
        用于评分的城市名称。"""
    raw = payload.get("job") if isinstance(payload.get("job"), dict) else payload
    platform = str((raw or {}).get("platform") or payload.get("platform") or "boss")
    return str((raw or {}).get("searchCity") or "").strip() or cfg.platform(platform).city


def ledger_duplicate(cfg: Config, job: Job, logger: Any = None) -> tuple[bool, str, str]:
    """去重以台账为准（你的口径）：扩展 `chrome.storage` 只存它自己发过的那几条，台账 `sent` 才是全集。

    返回 `(是否重复, 原因, 读取错误)`。台账读不到（被另一个 `jobbot` 进程占着、路径不对）时**放行**：
    这条闸只做「拦重复」，既不许反过来变成「读不到就不投」，也不许让一次读盘失败把整场跑挂。

    Args:
        cfg: 完整项目配置。
        job: 待搜索、补充或发送的职位。
        logger: 日志记录器；为 None 时使用模块默认记录器。

    Returns:
        (是否重复, 原因, 读取错误) 元组。"""
    try:
        duplicate, reason = Storage(cfg.storage.db).is_duplicate(
            job.platform,
            job.job_id,
            job.company,
            job.title,
            cfg.defaults.dedupe_window_days,
        )
        return duplicate, reason, ""
    except (sqlite3.Error, OSError) as exc:
        if logger:
            logger.warning("台账去重读取失败（按放行处理）：%s", exc)
        return False, "", str(exc)[:200]


def _score_from_cache(job_id: str, platform: str = "boss") -> int | None:
    """扩展发 `/mark_sent` 时不带分数；先在本场结果缓存里按平台+job_id 找回。

    Args:
        job_id: 职位唯一标识。
        platform: 平台配置对象或平台标识。

    Returns:
        缓存中的分数；未找到或非法时返回 None。"""
    for result in reversed(list(_RESULT_CACHE.values())):
        if result.get("job_id") == job_id and result.get("platform", "boss") == platform:
            try:
                return int(result.get("score"))
            except (TypeError, ValueError):
                continue
    return None


def _score_from_verdicts(cfg: Config, job_id: str, platform: str = "boss") -> int | None:
    """缓存被挤掉或桥刚重启时，退到 `verdicts.jsonl` 倒着找同平台同 job_id。

    Args:
        cfg: 完整项目配置。
        job_id: 职位唯一标识。
        platform: 平台配置对象或平台标识。

    Returns:
        流水中的分数；未找到或读取失败时返回 None。"""
    try:
        lines = Path(cfg.storage.verdicts).read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("job_id") == job_id and row.get("platform", "boss") == platform:
            try:
                return int(row.get("score"))
            except (TypeError, ValueError):
                continue
    return None


def make_mark_sent(cfg: Config, payload: dict[str, Any], logger=None) -> dict[str, Any]:
    """发送成功后的**当场补账**（2026-11-05 裁的「乙」）。

    此前桥对台账只有两个动作：查重复（`is_duplicate`）与起场时数行数——**从不写**。
    `mark_sent` 的调用点只有 `cli.py`（Playwright 那条被 BOSS 挡着的路）和 `extension-import`（手工导入），
    于是浏览器里 `auto_send` 刚发出去的岗位，在有人跑一次导入之前，去重闸根本看不见
    ⇒ 这段时差里同公司同职位会被再发一次。这个端点就是把"发过"这件事当场钉进 `applications`。
    失败**不许抛**：消息已经发出去了，补账不能反过来把发送挂住——所以只回 `ok=false`＋原因，让扩展记日志。

    Args:
        cfg: 完整项目配置。
        payload: HTTP JSON 请求载荷。
        logger: 日志记录器；为 None 时使用模块默认记录器。

    Returns:
        补账结果字典，ok 表示写入成功。"""
    job = job_from_payload(payload)
    if not job.job_id or not job.title or not job.company:
        return {
            "ok": False,
            "error": f"缺少必要字段（job_id={job.job_id!r} 公司={job.company!r} 职位={job.title!r}），未写台账",
            "job_id": job.job_id,
        }
    row: dict[str, Any] = {
        "ok": True, "job_id": job.job_id, "company": job.company, "title": job.title, "status": "sent",
    }
    try:
        store = Storage(cfg.storage.db)
        # `mark_sent` 是 UPDATE，行不存在就静默写不进去 ⇒ 先确保有这一行（`record_planned` 走 upsert）
        score = payload.get("score")
        try:
            score_int = int(score) if score not in (None, "") else 0
        except (TypeError, ValueError):
            score_int = 0
        if score_int <= 0:
            score_int = (
                _score_from_cache(job.job_id, job.platform)
                or _score_from_verdicts(cfg, job.job_id, job.platform)
                or 0
            )
        store.record_planned(
            job,
            score=score_int,
            greeting=str(payload.get("greeting") or ""),
            run_id=str(payload.get("run") or "extension"),
            # 台账里的地区只用扩展真传的那一枚；`job.location` 在没传时是评分兜底的「大连」，
            # 写进台账就成了"把北京记成大连"（日报的地区列正是从这里取的）。
            area=str((payload.get("job") or {}).get("area") or payload.get("area") or "").strip(),
        )
        store.mark_sent(job.platform, job.job_id, str(payload.get("evidence") or "extension:auto_send")[:500])
        counts = store.status_counts(job.platform)
        row.update({"ledger_rows": sum(counts.values()), "by_status": counts, "db": str(cfg.storage.db)})
        if logger:
            logger.info(
                "bridge mark_sent: job_id=%s %s/%s → sent｜db=%s rows=%s by_status=%s",
                job.job_id, job.company, job.title, row["db"], row["ledger_rows"], counts or "{}",
            )
    except (sqlite3.Error, OSError, ValueError, TypeError) as exc:
        row = {"ok": False, "error": f"写台账失败：{type(exc).__name__}: {exc}", "job_id": job.job_id}
        if logger:
            logger.warning("bridge mark_sent failed: job_id=%s %s", job.job_id, row["error"])
    return row


def make_score(cfg: Config, profile: Profile, payload: dict[str, Any], logger: Any = None) -> dict[str, Any]:
    """只做规则评分，不生成招呼语；自动搜索先用它把整池候选过一遍。

    Args:
        cfg: 完整项目配置。
        profile: 候选人简历档案。
        payload: HTTP JSON 请求载荷。
        logger: 日志记录器；为 None 时使用模块默认记录器。

    Returns:
        规则评分、硬闸和台账去重结果字典。"""
    job = job_from_payload(payload)
    if not job.title:
        return {"ok": False, "error": "缺少职位标题"}
    match = score_job(job, profile, cfg.search, city_for_payload(cfg, payload))
    duplicate, duplicate_reason, duplicate_error = ledger_duplicate(cfg, job, logger)
    return {
        "ok": True,
        "error": "",
        "job_id": job.job_id,
        "url": job.url,
        "score": match.score,
        "min_score": cfg.defaults.min_score,
        # 台账判了重复就不算过闸：`auto_send` 只放行 passed=true，这条因此发不出去
        "passed": match.passed(cfg.defaults.min_score) and not duplicate,
        "matched_skills": match.matched_skills,
        "risks": match.risks,
        # 拦下的**种类**要能查：硬拦与字体对表都叫 skipped，光看分数与 passed 分不出是哪条指令拦的
        "skipped": match.skipped,
        "reasons": [str(r)[:120] for r in (match.reasons or [])[:4]],
        "duplicate": duplicate,
        "duplicate_reason": duplicate_reason,
        "duplicate_check_error": duplicate_error,
        "dedupe_window_days": cfg.defaults.dedupe_window_days,
    }


def make_ai_score(
    cfg: Config,
    profile: Profile,
    ai_client: AIClient | None,
    payload: dict[str, Any],
    logger=None,
) -> dict[str, Any]:
    """规则分过线后再做 AI 精排；AI 失败时如实回退规则分，不冒充已精排。

    Args:
        cfg: 完整项目配置。
        profile: 候选人简历档案。
        ai_client: AI 客户端；为 None 时只生成模板。
        payload: HTTP JSON 请求载荷。
        logger: 日志记录器；为 None 时使用模块默认记录器。

    Returns:
        规则与 AI 合并后的评分结果字典。"""
    job = job_from_payload(payload)
    if not job.title:
        return {"ok": False, "error": "缺少职位标题", "ai_applied": False}
    match = score_job(job, profile, cfg.search, city_for_payload(cfg, payload))
    base = {
        "ok": True,
        "error": "",
        "ai_applied": False,
        "ai_error": "",
        "ai_fit": None,
        "scoring_provider": cfg.ai.scoring_provider_name,
        "rule_score": match.rule_score,
        "score": match.score,
        "min_score": cfg.defaults.min_score,
        "passed": match.passed(cfg.defaults.min_score),
        "skipped": match.skipped,
        "matched_skills": match.matched_skills,
        "risks": list(match.risks),
        "reasons": list(match.reasons),
        "job_id": job.job_id,
        "url": job.url,
    }
    if not base["passed"]:
        return base
    if not (cfg.ai.use_for_scoring and ai_client is not None and getattr(ai_client, "enabled", False)):
        base["ai_error"] = "AI 精排未启用"
        return base
    try:
        result = ai_client.score_job(job, match)
    except Exception as exc:
        if logger:
            logger.warning("AI 精排失败：%s", exc)
        message = f"AI 精排失败：{exc}"
        base.update({"ok": False, "error": message, "ai_error": message, "passed": False})
        return base
    if result is None:
        message = "AI 精排未返回有效结果"
        base.update({"ok": False, "error": message, "ai_error": message, "passed": False})
        return base
    fit, reasons, risks = result
    merged = merge_ai_score(match.rule_score, fit)
    base.update(
        {
            "ai_applied": True,
            "ai_fit": fit,
            "score": merged,
            # 硬拦（`match.skipped`）必须在合并这一层仍然算没过闸：这一行只按合并分重算过一次，
            # 于是「薪资/技能/标题硬拦不被精排洗白」全指望上面那句早退——把早退挪走（将来为排序而改
            # 「所有岗位都精排一遍」是完全可能的改动）就会静默放行。两道各守各的，不互相依赖。
            "passed": merged >= cfg.defaults.min_score and not match.skipped,
            "risks": [*match.risks, *[f"AI：{item}" for item in risks]],
            "reasons": [*match.reasons, *[f"AI：{item}" for item in reasons]],
        }
    )
    return base


def _merged_score_for(cfg: Config, job_id: str) -> int | None:
    """这一枚岗**过闸用的那枚分数**（合并分），供 `/ai_greeting` 把同一个数带进流水与台账。

    第 21 号甲：以前 greeting 行存的是 `match.score`＝规则分，而 `_score_from_verdicts`
    取的是"同一 job_id 最后一枚数字"＝正好取到那枚规则分 ⇒ 台账与日报显示 92、闸其实按 76 放行
    （11-18 现场两枚：宾途 77/80、途游 76/92；7 枚里两侧都有，不是只写高）。
    来源顺序：本场结果缓存里的 `ai_score` 结果 → 流水里最后一条该岗的 `ai_score` 行 → 拿不到就 None
    （拿不到时调用方退回规则分，并**照样把规则分记在 `rule_score` 那一格**，两种数各留一处，不做平均）。

    Args:
        cfg: 完整项目配置。
        job_id: 职位唯一标识。

    Returns:
        过闸使用的合并分；无法确定时返回 None。"""
    for result in reversed(list(_RESULT_CACHE.values())):
        if result.get("job_id") == job_id and result.get("ai_applied"):
            try:
                return int(result.get("score"))
            except (TypeError, ValueError):
                continue
    try:
        行们 = Path(cfg.storage.verdicts).read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    for line in reversed(行们):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if (isinstance(row, dict) and row.get("job_id") == job_id and row.get("stage") == "ai_score"
                and row.get("ai_applied")):
            try:
                return int(row.get("score"))
            except (TypeError, ValueError):
                return None
    return None


def make_greeting(
    cfg: Config, profile: Profile, ai_client: AIClient, payload: dict[str, Any], logger=None
) -> dict[str, Any]:
    """执行规则匹配和招呼语生成，并返回发送闸使用的分数及审计字段。

    Args:
        cfg: 完整项目配置。
        profile: 候选人简历档案。
        ai_client: AI 客户端；为 None 时只生成模板。
        payload: HTTP JSON 请求载荷。
        logger: 日志记录器；为 None 时使用模块默认记录器。

    Returns:
        招呼语、来源、过闸分数及审计字段字典。"""
    job = job_from_payload(payload)
    if not job.title:
        return {"ok": False, "error": "缺少职位标题", "greeting": "", "source": ""}
    match = score_job(job, profile, cfg.search, city_for_payload(cfg, payload))
    greeting = build_greeting(
        ai_client,
        profile,
        job,
        match,
        cfg.ai.max_greeting_chars,
        logger=logger,
        min_chars=cfg.ai.min_greeting_chars,
    )
    # 第 21 号甲：流水/台账那枚「分数」改成与投递闸同底（合并分）；拿不到合并分才退回规则分。
    # `passed` **不动**（它本来就不是发送闸读的那一枚），改的只是"报出去的那个数字是谁"。
    合并分 = _merged_score_for(cfg, job.job_id)
    报分 = match.score if 合并分 is None else 合并分
    return {
        "ok": greeting.source == "ai",
        "error": "" if greeting.source == "ai" else "AI 未生成，已回退模板",
        "greeting": greeting.text,
        "source": greeting.source,
        "raw_chars": greeting.raw_chars,
        "truncated": greeting.truncated,
        # 回退不是终点，是**下一次要改哪一句**的线索：把被作废的原文一并带出去，流水里才数得出形状
        "reject_reason": greeting.reject_reason,
        "reject_head": greeting.reject_head,
        # 重问救回来的那一次：首探被拒的原因与原文（第 59 号盲区的那两格）
        "retried_reason": greeting.retried_reason,
        "retried_head": greeting.retried_head,
        # 第 28 号（戊）：这一稿被切掉过几处宾语含糊的自我否定（0＝没动刀）——切了却不留痕，
        # 事后就分不清"模板率降了"是模型变好还是我们改了句子。
        "self_negation": greeting.self_negation,
        # 第 6 号的直接度量：AI 稿点到档案里哪一枚 AI 素材（分母见 job_asks_ai）
        "ai_material": greeting.ai_material,
        "job_asks_ai": greeting.job_asks_ai,
        "job_id": job.job_id,
        "url": job.url,
        # 第 21 号甲：这一格与闸同底（合并分），拿不到才退回规则分；规则分另存 `rule_score`，两枚数都在盘上。
        "score": 报分,
        "rule_score": match.rule_score,
        "min_score": cfg.defaults.min_score,
        "passed": match.passed(cfg.defaults.min_score),
        # 招呼语这一腿以前只带 `passed`，于是「分数不够」与「被硬闸拦下」在磁盘上是同一种形状——
        # 与第廿七批在 `/score` 那侧修掉的是同一个毛病：拦下的**种类**要能查。
        # 这里不改行为：硬拦岗的招呼语照样生成（面板手工发送本来就不受分数闸管），只是让它看得见。
        "skipped": match.skipped,
        "reasons": [str(item)[:120] for item in match.reasons[:4]],
        "matched_skills": match.matched_skills,
        "risks": match.risks,
    }


def cache_key(job: dict[str, Any]) -> str:
    """岗位指纹：页面掉落后续跑会重复请求同一条岗位，用它命中缓存，不再白等 3-5 分钟。

    Args:
        job: 待搜索、补充或发送的职位。

    Returns:
        由平台、职位 ID、标题、公司和描述长度组成的缓存键。"""
    return "|".join(
        [
            str(job.get("platform") or "boss"),
            str(job.get("id") or ""),
            str(job.get("title") or ""),
            str(job.get("company") or ""),
            str(len(str(job.get("description") or ""))),
        ]
    )


_RESULT_CACHE: dict[str, dict[str, Any]] = {}
_RESULT_CACHE_MAX = 64


def append_verdict(path: Path, record: dict[str, Any]) -> None:
    """以追加方式向 JSONL 流水写入一条判定记录。

    Args:
        path: 文件或目录路径。
        record: 扩展产生的一条发送记录。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def serve_bridge(cfg: Config, profile: Profile, port: int = 8765) -> None:
    """启动本地 HTTP 桥并处理扩展的评分、精排、招呼语和补账请求。

    Args:
        cfg: 完整项目配置。
        profile: 候选人简历档案。
        port: 本地桥监听端口。"""
    logger = logging.getLogger("jobbot.bridge")
    ai_client = AIClient(cfg.ai, profile, logger)
    status = ai_client.prepare()
    print(
        f"bridge: AI provider={status.provider} ok={status.ok} detail={status.detail}",
        flush=True,
    )
    # 台账去重是按「查不到就放行」写的（2026-11-04 你的口径），而 `Storage()` 会把不存在的库连手建出来：
    # 路径写错 ⇒ 得到一份空台账 ⇒ 去重永远放行，且和「这家没投过」给出完全一样的读数，不报任何错。
    # 所以起场先把「解析到哪个文件、它原来在不在、里面几行」念出来，这件事只在事后靠猜是猜不出来的。
    ledger_path = Path(cfg.storage.db)
    ledger_existed = ledger_path.exists()
    try:
        counts = Storage(ledger_path).status_counts()
        ledger_note = f"rows={sum(counts.values())} by_status={counts or '{}'}"
    except (sqlite3.Error, OSError) as error:
        ledger_note = f"rows=? 读不到（{type(error).__name__}: {error}）"
    print(
        f"bridge: ledger db={ledger_path} existed_before_init={ledger_existed} {ledger_note}",
        flush=True,
    )

    class Handler(BaseHTTPRequestHandler):
        """实现浏览器扩展桥的 HTTP 请求处理器。"""
        def _send(self, code: int, data: dict[str, Any]) -> None:
            """发送带跨域请求头的 JSON HTTP 响应。

            Args:
                code: HTTP 响应状态码。
                data: 待校验、转换或保存的字典数据。"""
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Private-Network", "true")
            self.end_headers()
            try:
                self.wfile.write(body)
            except BrokenPipeError:
                pass

        def _run_ai(
            self, endpoint: str, operation: Callable[[], dict[str, Any]]
        ) -> tuple[dict[str, Any], float]:
            """串行执行 AI 操作并记录排队与执行耗时。

            Args:
                endpoint: 执行排队计时的 AI 端点名称。
                operation: 无参数并返回结果字典的 AI 操作。"""
            queued_at = time.monotonic()
            with _AI_LOCK:
                queue_wait = time.monotonic() - queued_at
                if queue_wait >= 0.1:
                    logger.info("bridge AI queue: endpoint=%s wait=%.1fs", endpoint, queue_wait)
                started = time.monotonic()
                result = operation()
            result["queue_wait_seconds"] = round(queue_wait, 1)
            return result, round(time.monotonic() - started, 1)

        def do_OPTIONS(self) -> None:
            """处理浏览器扩展跨域预检请求。"""
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Private-Network", "true")
            self.send_header("Access-Control-Max-Age", "600")
            self.end_headers()

        def do_GET(self) -> None:
            """处理桥健康检查请求，其余路径返回 404。"""
            if self.path == "/health":
                self._send(
                    200,
                    {
                        "ok": status.ok,
                        "provider": status.provider,
                        "detail": status.detail,
                        "model": status.model,
                    },
                )
                return
            self._send(404, {"ok": False, "error": "not found"})

        def do_POST(self) -> None:
            """分发评分、精排、招呼语和发送补账端点。"""
            logger.info("bridge POST %s", self.path)
            if self.path not in ("/ai_greeting", "/score", "/ai_score", "/mark_sent"):
                self._send(404, {"ok": False, "error": "not found"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            except (ValueError, json.JSONDecodeError) as exc:
                self._send(400, {"ok": False, "error": f"bad json: {exc}"})
                return
            job = payload.get("job") if isinstance(payload.get("job"), dict) else payload
            if self.path == "/mark_sent":
                result = make_mark_sent(cfg, payload, logger)
                self._send(200 if result.get("ok") else 400, result)
                return
            if self.path == "/score":
                try:
                    result = make_score(cfg, profile, payload, logger)
                except Exception as exc:
                    logger.warning("bridge score failed: %s", exc)
                    self._send(500, {"ok": False, "error": str(exc)})
                    return
                logger.info(
                    "bridge score: job_id=%s score=%s/%s passed=%s dup=%s risks=%s",
                    result.get("job_id"),
                    result.get("score"),
                    result.get("min_score"),
                    result.get("passed"),
                    result.get("duplicate"),
                    len(result.get("risks") or []),
                )
                record_verdict(cfg, "score", job, result, logger)
                self._send(200, result)
                return
            if self.path == "/ai_score":
                try:
                    result, elapsed = self._run_ai(
                        "/ai_score",
                        lambda: make_ai_score(cfg, profile, ai_client, payload, logger),
                    )
                except Exception as exc:
                    logger.warning("bridge ai_score failed: %s", exc)
                    self._send(500, {"ok": False, "error": str(exc), "ai_applied": False})
                    return
                result["elapsed"] = elapsed
                logger.info(
                    "bridge ai_score: job_id=%s provider=%s applied=%s rule=%s fit=%s "
                    "score=%s/%s passed=%s risks=%s error=%s elapsed=%ss",
                    result.get("job_id"),
                    result.get("scoring_provider"),
                    result.get("ai_applied"),
                    result.get("rule_score"),
                    result.get("ai_fit"),
                    result.get("score"),
                    result.get("min_score"),
                    result.get("passed"),
                    len(result.get("risks") or []),
                    result.get("ai_error") or "-",
                    elapsed,
                )
                record_verdict(cfg, "ai_score", job, result, logger)
                self._send(200, result)
                return
            if not status.ok:
                self._send(503, {"ok": False, "error": status.detail})
                return
            logger.info(
                "bridge ai_greeting: %s / %s",
                str(job.get("title", ""))[:40],
                str(job.get("company", ""))[:40],
            )
            key = cache_key(job)
            cached = _RESULT_CACHE.get(key)
            if cached is not None:
                result = dict(cached)
                result["elapsed"] = 0.0
                result["cached"] = True
                logger.info(
                    "bridge greeting: job_id=%s 命中缓存 score=%s/%s "
                    "passed=%s skipped=%s risks=%s",
                    result.get("job_id"),
                    result.get("score"),
                    result.get("min_score"),
                    result.get("passed"),
                    result.get("skipped"),
                    len(result.get("risks") or []),
                )
                # 缓存命中也要落一行流水：否则那几条招呼语在 `verdicts.jsonl` 里彻底隐身，
                # H 格会把「三条都生成过」读成「只生成过一条」（15:xx 那场 results=3 只 1 行）。
                record_verdict(cfg, "greeting", job, result, logger)
                self._send(200, result)
                return
            try:
                result, elapsed = self._run_ai(
                    "/ai_greeting",
                    lambda: make_greeting(cfg, profile, ai_client, payload, logger),
                )
            except Exception as exc:
                logger.warning("bridge greeting failed: %s", exc)
                self._send(500, {"ok": False, "error": str(exc)})
                return
            result["elapsed"] = elapsed
            if len(_RESULT_CACHE) >= _RESULT_CACHE_MAX:
                _RESULT_CACHE.pop(next(iter(_RESULT_CACHE)), None)
            cached = dict(result)
            cached["platform"] = str(job.get("platform") or "boss")
            _RESULT_CACHE[key] = cached
            record_verdict(cfg, "greeting", job, result, logger)
            logger.info(
                "bridge greeting: job_id=%s ok=%s source=%s len=%s score=%s/%s "
                "passed=%s skipped=%s risks=%s elapsed=%ss",
                result.get("job_id"),
                result.get("ok"),
                result.get("source"),
                len(result.get("greeting") or ""),
                result.get("score"),
                result.get("min_score"),
                result.get("passed"),
                result.get("skipped"),
                len(result.get("risks") or []),
                result["elapsed"],
            )
            for risk in (result.get("risks") or [])[:3]:
                logger.info("bridge risk: %s", str(risk)[:90])
            self._send(200, result)

        def log_message(self, *args: Any) -> None:
            """静默处理标准 HTTP 处理器日志，避免重复输出。

            Args:
                args: 透传给父类或标准处理器的位置参数。"""
            return None

    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"bridge: listening http://127.0.0.1:{port}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
        ai_client.unload_all_local()
