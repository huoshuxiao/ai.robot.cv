"""格式化投递计划、状态统计和每日投递报告。"""

from __future__ import annotations

import json
import sqlite3
import unicodedata
from collections import Counter
from contextlib import closing
from datetime import date, datetime
from pathlib import Path

from .models import Plan
from .storage import Storage

STATUS_LABELS = {
    "planned": "待投递",
    "sent": "已投递",
    "failed": "失败",
    "unknown": "待确认",
    "requires_action": "需人工",
    "skipped": "已拦下（未发送）",
}


def _width(text: str) -> int:
    """计算文本在终端表格中的显示宽度，中日韩字符按两格计。

    Args:
        text: 待处理文本。

    Returns:
        终端显示宽度。"""
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in str(text))


def _clip(text: str, width: int) -> str:
    """按显示宽度裁剪文本，超长时追加省略号。

    Args:
        text: 待处理文本。
        width: 目标显示宽度。

    Returns:
        裁剪后的文本。"""
    text = str(text)
    if _width(text) <= width:
        return text
    out = ""
    used = 0
    for ch in text:
        w = 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
        if used + w > width - 1:
            break
        out += ch
        used += w
    return out + "…"


def _pad(text: str, width: int) -> str:
    """按显示宽度裁剪并用空格补齐文本。

    Args:
        text: 待处理文本。
        width: 目标显示宽度。

    Returns:
        补齐到目标显示宽度的文本。"""
    text = _clip(text, width)
    return text + " " * max(0, width - _width(text))


def _skip_category(reason: str) -> str:
    """把一条"为什么没投"归到一档。

    顺序是判据的一部分：先认台账/平台那两类（它们会出现在任何原因里），再认硬闸那几档，
    最后才是兜底。兜底桶名字故意写得难听（「低分/其他」）——11-18 现读那一格塌成
    87/98 的时候，读的人以为真是"分数不够"，其实是**没有对应的桶**。

    Args:
        reason: 拒绝、重问或跳过原因。

    Returns:
        对应的跳过原因分类名称。"""
    if "已投递" in reason or "计划" in reason:
        return "已在台账"
    if "平台显示" in reason:
        return "平台已沟通"
    if "排除词" in reason:
        return "硬过滤"
    if "限额" in reason or "排名" in reason:
        return "限额/排名"
    if "详情" in reason:
        return "详情失败"
    if "重复" in reason:
        return "重复"
    # ↓ 11-18 第一百三十二批补的四档：这一场 98 条拦下里有 87 条原本全挤在兜底桶
    if "低于可接受下限" in reason or "薪资上限" in reason:
        return "薪资硬拦"
    if any(k in reason for k in ("统招", "全日制", "学位", "211", "985", "学历")):
        return "学历硬拦"
    if "AI 生成失败" in reason or "回退模板" in reason:
        return "招呼语回退（模板不发送）"
    if "job_types" in reason or "外语" in reason:
        return "岗位类型/外语"
    return "低分/其他"


_BLOCK_WORDS = ("硬拦", "主动跳过", "不投递", "排除词", "白名单")


def _blocking_reason(row) -> str:
    """从一行流水里挑出"拦住这一条的那句话"。

    `reasons` 是**累加**的（第 0 枚是拦下原因，后面还跟着技能命中/标题匹配这些加分句），
    整段拼起来喂给 `_skip_category` 会让加分句里的字样抢先命中（11-18 现读踩过：
    「薪资上限 … ⇒ 硬拦，不投递」配上「岗位标题匹配」，拼串后仍要按拦下那句归桶）。
    所以先按"哪句里有拦下字样"挑，挑不到才退回第 0 枚。

    Args:
        row: 单条台账或流水记录。

    Returns:
        最可能拦下该行的原因文本。"""
    reasons = row.get("reasons")
    if isinstance(reasons, list):
        for r in reasons:
            if any(k in str(r) for k in _BLOCK_WORDS):
                return str(r)
        if reasons:
            return str(reasons[0])
    return str(row.get("error") or "")


def _flow时刻(值) -> datetime | None:
    """流水 `time`（ISO8601）⇒ 带时区 datetime；读不动返回 None（**不折成零行**）。

    Args:
        值: 待解析的流水时间值。

    Returns:
        带时区时间；无法解析时返回 None。"""
    try:
        刻 = datetime.fromisoformat(str(值 or ""))
    except ValueError:
        return None
    return 刻 if 刻.tzinfo else 刻.replace(tzinfo=datetime.now().astimezone().tzinfo)


def _在窗内(row, 起, 止) -> bool:
    """判断流水行时间是否落在闭区间内，时间非法时返回 False。

    Args:
        row: 单条台账或流水记录。
        起: 时间窗的起始时刻。
        止: 时间窗的结束时刻。

    Returns:
        True 表示时间有效且位于窗口内。"""
    刻 = _flow时刻(row.get("time"))
    return 刻 is not None and 起 <= 刻 <= 止


def skip_breakdown_from_flow(
    flow_path: Path, day: date, platform: str | None = None, window: tuple | None = None
) -> tuple[Counter, str]:
    """从判定流水 `verdicts.jsonl` 里数出每个拦下档位几条，返回 (计数, 说明)。

    为什么读流水而不是台账：11-18 现读——扩展把筛掉的岗写在存储与流水里，
    `extension_import` 只搬发送腿的 `records` ⇒ 台账里 `status='skipped'` 只有历史 1 行，
    当晚拦下的 98 条一条都不进台账。日报要回答"为什么今天只发了 N 条"，只能去读流水。
    为什么带 `platform` 参数却不按平台过滤：流水行里**没有** platform 字段（现读键名清单），
    所以分平台那几份报告不写这段（写回去调用方那里挡）。

    **第 22 号（乙）**：`window=(起时刻, 止时刻)` 时按**这一场的时刻**切，不再按自然日切。
    旧行为的实测代价：底场窗口 22:43:26→00:27:19 的拦下 148 条被拆成 `11-17: 88｜11-18: 60`，
    于是 11-18 那份"今天为什么只发了 N 条"里 **60/134＝44.8% 其实是昨天那场**、昨天那份少了这 60 条。
    没给 window（手工 `jobbot report`、老测试）时仍按自然日，并在说明里写清用的是哪一种口径——
    **两种口径不许长得一样**。

    返回的说明串不是装饰：读不到文件／日期格式对不上／零行，都要能各自念出一句不同的话，
    否则"没跑成"会被读成"今天没拦下任何东西"。

    Args:
        flow_path: 判定流水 JSONL 文件路径。
        day: 报告或统计对应的自然日。
        platform: 报告平台名称；流水无平台字段，因此只影响说明文字。
        window: 闭区间 (起时刻, 止时刻)；为 None 时按自然日统计。

    Returns:
        (分类 Counter, 统计口径或失败说明) 元组。"""
    计: Counter = Counter()
    if not flow_path or not Path(flow_path).exists():
        return 计, f"判不了：流水文件不在（{flow_path}）"
    命中 = 0
    坏行 = 0
    刻坏 = 0
    前缀 = f"{day.isoformat()}T"
    try:
        with open(flow_path, encoding="utf-8") as fh:
            for ln in fh:
                ln = ln.strip()
                if not ln:
                    continue
                try:
                    row = json.loads(ln)
                except ValueError:
                    坏行 += 1
                    continue
                if row.get("stage") not in ("score", "greeting"):
                    continue
                if window is not None:
                    # 时刻窗这一路不再用字符串前缀比较：跨零点的行分属两天，前缀切不出来
                    if not _在窗内(row, window[0], window[1]):
                        if _flow时刻(row.get("time")) is None:
                            刻坏 += 1
                        continue
                elif not str(row.get("time") or "").startswith(前缀):
                    # 流水 `time` 是 ISO8601（`2026-11-17T23:58:11+08:00`）⇒ 必须用 `日期 + "T"` 前缀切。
                    # 拿"日期 空格 时间"去比会把那天所有行都算进来（`T` 的码位大于空格），11-18 刚栽过。
                    continue
                if row.get("stage") == "score" and row.get("skipped"):
                    计[_skip_category(_blocking_reason(row))] += 1
                    命中 += 1
                elif row.get("stage") == "greeting" and row.get("source") == "template":
                    # B 档（0.5.24）：模板不发送 ⇒ 这一条也是"拦下"，但它不在 score 行里
                    计["招呼语回退（模板不发送）"] += 1
                    命中 += 1
    except OSError as exc:
        return 计, f"判不了：流水读不动（{type(exc).__name__}: {exc}）"
    if window is not None:
        说 = (f"取自流水 {命中} 条（时刻窗 {window[0].strftime('%m-%d %H:%M:%S')}→"
              f"{window[1].strftime('%m-%d %H:%M:%S')}，跨零点不再拆两天）")
        if 刻坏:
            说 += f"｜{刻坏} 行时间读不动（没算进来）"
    else:
        说 = f"取自流水 {命中} 条（自然日 {day.isoformat()}，跨零点的场会被拆成两天）"
    if 坏行:
        说 += f"｜跳过读不懂的行 {坏行} 条"
    if platform:
        说 += "｜流水行不带平台字段，分平台那几份不列这段"
    return 计, 说


def fit_breakdown_from_flow(
    flow_path: Path, day: date, window: tuple | None = None
) -> tuple[Counter, str]:
    """第 27 号（甲）：AI 精排给的 `fit` 到底落在哪几个值上——只加度量，一条判定都不动。

    为什么要这一格：11-18 现读 417 枚 `ai_fit` 几乎只出 65／75／85 三档（min=65、max=85），
    而合并分＝规则×0.4＋AI×0.6、过闸线 60 ⇒ "排序交给 AI"实际拿到的是**三档跳变**，
    同一枚规则分换一档就能翻过/落回 60。不写下来的话，任何人看报表都会以为 fit 是连续分。

    Args:
        flow_path: 判定流水 JSONL 文件路径。
        day: 报告或统计对应的自然日。
        window: 闭区间 (起时刻, 止时刻)；为 None 时按自然日统计。

    Returns:
        (AI 契合度 Counter, 统计口径或失败说明) 元组。"""
    计: Counter = Counter()
    if not flow_path or not Path(flow_path).exists():
        return 计, f"判不了：流水文件不在（{flow_path}）"
    枚 = 0
    缺键 = 0
    前缀 = f"{day.isoformat()}T"
    try:
        with open(flow_path, encoding="utf-8") as fh:
            for ln in fh:
                ln = ln.strip()
                if not ln:
                    continue
                try:
                    row = json.loads(ln)
                except ValueError:
                    continue
                if row.get("stage") != "ai_score":
                    continue
                if window is not None:
                    if not _在窗内(row, window[0], window[1]):
                        continue
                elif not str(row.get("time") or "").startswith(前缀):
                    continue
                fit = row.get("ai_fit")
                if fit is None:
                    缺键 += 1
                    continue
                计[int(fit)] += 1
                枚 += 1
    except OSError as exc:
        return 计, f"判不了：流水读不动（{type(exc).__name__}: {exc}）"
    口径 = "时刻窗" if window is not None else f"自然日 {day.isoformat()}"
    说 = f"取自流水 {枚} 枚 ai_fit（{口径}）"
    if 缺键:
        说 += f"｜另有 {缺键} 枚精排行没有 ai_fit 键（旧代代码，不算读数）"
    if 计:
        说 += f"｜不同取值 {len(计)} 个 ⇒ " + "，".join(f"{值}×{数}" for 值, 数 in sorted(计.items()))
    else:
        说 += "｜这一场没有精排读数"
    return 计, 说


def _area_cell(row) -> str:
    """表格里那一格地区。

    老库的 `area` 是迁移补出来的空串——不许折成"没地区"就完事，要念成**这一条没记到地区**，
    否则"扩展没传 area"与"这条岗真没有地区"在报告里长一个样。

    Args:
        row: 单条台账或流水记录。

    Returns:
        地区文本；缺失时返回未记地区。"""
    try:
        value = str(row["area"] or "").strip()
    except (IndexError, KeyError):
        return "未记地区"
    return value or "未记地区"


def _city_of(area: str) -> str:
    """`大连·甘井子区·七贤岭` 取到城市那一层，用来做分地区小结。

    Args:
        area: 职位地区原值；为 None 时使用职位 location。

    Returns:
        地区字符串第一层的城市名称。"""
    head = str(area or "").split("·", 1)[0].strip()
    return head or "未记地区"


def format_plan(plan: Plan) -> str:
    """将投递计划格式化为终端可读文本。

    Args:
        plan: 待落盘的投递计划。

    Returns:
        终端可读的计划文本。"""
    lines = [
        f"投递计划 {plan.run_id}",
        f"平台：{plan.platform}　城市：{plan.city}　生成：{plan.created_at}　"
        f"本次上限：{plan.limit}　最低分：{plan.min_score}",
        "",
    ]
    if not plan.items:
        lines.append("（没有入选职位）")
    else:
        header = (
            f"{_pad('#', 3)}{_pad('分数', 5)}{_pad('职位', 24)}"
            f"{_pad('公司', 22)}{_pad('薪资', 14)}状态"
        )
        lines.append(header)
        lines.append("-" * 88)
        for idx, item in enumerate(plan.items, 1):
            lines.append(
                f"{_pad(idx, 3)}{_pad(item.match.score, 5)}"
                f"{_pad(item.job.title, 24)}{_pad(item.job.company, 22)}"
                f"{_pad(item.job.salary, 14)}{STATUS_LABELS.get('planned', '待投递')}"
            )
        lines.append("")
        lines.append("打招呼语预览：")
        for idx, item in enumerate(plan.items, 1):
            source = "AI" if item.greeting_source == "ai" else "模板"
            lines.append(f"  {idx}. [{source}] {item.greeting}")

    if plan.skipped:
        categories = Counter(_skip_category(s.get("reason", "")) for s in plan.skipped)
        lines.append("")
        lines.append(
            "跳过统计：" + "，".join(f"{name} {count}" for name, count in categories.most_common())
        )
        for item in plan.skipped[:8]:
            lines.append(
                f"  - {item.get('title', '')} / {item.get('company', '')}：{item.get('reason', '')}"
            )
        if len(plan.skipped) > 8:
            lines.append(f"  …… 另有 {len(plan.skipped) - 8} 条，详见计划文件")
    return "\n".join(lines)


def _轮次序(rows) -> dict:
    """把当天的每一场（`run_id`）编号：最早开始的＝R1，最晚的＝最大号（＝最新轮次）。

    为什么按 `run_id` 而不是按行时间：11-18 一天里跑了 3 场（台账 `今日各 run` 三组各 10 行），
    读的人看日报分不清"这行是哪一场发的"，也就答不出"最新一轮发了什么"。
    取每一场最早的 `sent_at/created_at` 当该场的起点；起点读不动的行归到「R?」（不折进任何一场）。

    Args:
        rows: 台账或流水行集合。

    Returns:
        run_id 到 R1、R2 等轮次名称的映射。"""
    def 起点(row) -> str:
        """提取流水行最早可用的发送或创建时间字符串。

        Args:
            row: 单条台账或流水记录。

        Returns:
            发送或创建时间字符串，均缺失时为空串。"""
        return str(row["sent_at"] or row["created_at"] or "")

    最早: dict[str, str] = {}
    for row in rows:
        场 = str(row["run_id"] or "").strip()
        if not 场:
            continue
        当 = 起点(row)
        if 场 not in 最早 or (当 and 当 < 最早[场]):
            最早[场] = 当
    序 = {场: f"R{i}" for i, 场 in enumerate(sorted(最早, key=lambda k: 最早[k] or k), 1)}
    return 序


def write_daily_report(
    storage: Storage,
    reports_dir: Path,
    day: date,
    platform: str | None = None,
    flow_path: Path | None = None,
    window: tuple | None = None,
    offday: bool = False,
) -> tuple[Path, dict[str, int]]:
    """按日期和平台生成 Markdown 日报并返回路径与状态计数。

    Args:
        storage: SQLite 台账对象。
        reports_dir: 日报输出目录。
        day: 报告或统计对应的自然日。
        platform: 平台配置对象或平台标识。
        flow_path: 判定流水 JSONL 文件路径。
        window: 本场闭区间 (起时刻, 止时刻)，用于跨零点流水统计。
        offday: 当前报告日期是否晚于本场起场日。

    Returns:
        (日报路径, 状态计数) 元组。"""
    rows = storage.list_for_date(day, platform)
    counts = Counter(row["status"] for row in rows)
    reports_dir.mkdir(parents=True, exist_ok=True)
    suffix = platform or "all"
    path = reports_dir / f"jobbot-report-{day.isoformat()}-{suffix}.md"

    轮次 = _轮次序(rows)
    # 排序改成"最新轮次在前、轮内按更新时间倒序"：老顺序是分数倒序，一天跑三场时 newest 埋在中间。
    # 分数仍然显示，只是不再当第一排序键。序号按**数值**比，`R10` 不许排到 `R2` 前面。
    def 序号(row) -> int:
        """将 R1、R2 等轮次名称转换为数值排序键。

        Args:
            row: 单条台账或流水记录。

        Returns:
            轮次数值；无有效轮次时返回 0。"""
        名 = 轮次.get(str(row["run_id"] or "").strip())
        return int(名[1:]) if 名 and 名[1:].isdigit() else 0

    rows = sorted(rows, key=lambda row: (序号(row), str(row["updated_at"] or "")), reverse=True)
    场们 = sorted({v for v in 轮次.values()}, key=lambda 名: int(名[1:]), reverse=True)

    平台集 = sorted({str(row["platform"]) for row in rows})
    地区计 = Counter(_city_of(_area_cell(row)) for row in rows)
    if 平台集:
        平台行 = platform or f"全部（当天出现过 {len(平台集)} 个：{'、'.join(平台集)}）"
    else:
        平台行 = platform or "全部（当天无记录）"
    lines = [
        f"# 投递日报 {day.isoformat()}",
        "",
        f"- 平台：{平台行}",
    ]
    if 场们:
        各场 = Counter(str(轮次.get(str(r["run_id"] or "").strip()) or "R?") for r in rows)
        各投 = Counter(str(轮次.get(str(r["run_id"] or "").strip()) or "R?") for r in rows if r["status"] == "sent")
        字样 = "，".join(f"{名} 共 {各场[名]}（已投递 {各投.get(名, 0)}）" for 名 in 场们)
        lines.append(f"- 投递轮次：当天 {len(场们)} 场，最新＝{场们[0]}；{字样}｜行按最新轮次排前")
    if 地区计:
        lines.append(f"- 地区：{'、'.join(f'{name} {count}' for name, count in 地区计.most_common())}")
    lines.extend([
        f"- 已投递：{counts.get('sent', 0)}",
        f"- 待投递：{counts.get('planned', 0)}",
        f"- 待确认：{counts.get('unknown', 0)}",
        f"- 需人工：{counts.get('requires_action', 0)}",
        f"- 失败：{counts.get('failed', 0)}",
        f"- 已拦下：{counts.get('skipped', 0)}",
        "",
    ])
    if flow_path is not None and platform is None and offday:
        # 跨零点收尾的另一半（第 22 号乙）：这一份的日期不是本场起场日 ⇒ 同一段拦下不许在两天的日报里
        # 各算一遍（那正是原毛病反过来再犯一次），这里只说去哪看。
        lines.append("- 拦下原因分档：本场起场不在这天 ⇒ 这段与 AI 契合度档位都列在起场日那份里")
        lines.append("")
    elif flow_path is not None and platform is None:
        拦计, 拦说 = skip_breakdown_from_flow(Path(flow_path), day, platform, window)
        lines.append(f"- 拦下原因分档（{拦说}）：" + (
            "，".join(f"{名} {数}" for 名, 数 in 拦计.most_common()) if 拦计 else "该窗口内没有拦下记录"))
        档计, 档说 = fit_breakdown_from_flow(Path(flow_path), day, window)
        lines.append(f"- AI 契合度档位（{档说}）")
        lines.append("")
    if len(平台集) > 1:
        平台计 = Counter(str(row["platform"]) for row in rows)
        投了 = Counter(str(row["platform"]) for row in rows if row["status"] == "sent")
        lines.append("分平台：" + "，".join(
            f"{name} 共 {平台计[name]}（已投递 {投了.get(name, 0)}）" for name in 平台集))
        lines.append("")
    lines.extend([
        "| 轮次 | 平台 | 地区 | 状态 | 分数 | 职位 | 公司 | 薪资 | 更新时间 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ])
    for row in rows:
        lines.append(
            f"| {轮次.get(str(row['run_id'] or '').strip()) or 'R?'} | {row['platform']} | {_area_cell(row)} | "
            f"{STATUS_LABELS.get(row['status'], row['status'])} | {row['score']} | "
            f"{row['title']} | {row['company']} | {row['salary']} | {row['updated_at']} |"
        )
    if not rows:
        lines.append("| - | - | - | - | 今日暂无记录 | - | - | - | - |")

    details = [row for row in rows if row["status"] in ("sent", "unknown", "requires_action", "skipped")]
    if details:
        lines.extend(["", "## 明细", ""])
        for idx, row in enumerate(details, 1):
            lines.append(f"### {idx}. {row['title']} · {row['company']}")
            lines.append("")
            场名 = 轮次.get(str(row['run_id'] or '').strip()) or "R?"
            lines.append(f"- 轮次：{场名}（run_id={row['run_id'] or '未记'}）")
            lines.append(f"- 平台：{row['platform']}　地区：{_area_cell(row)}")
            lines.append(f"- 状态：{STATUS_LABELS.get(row['status'], row['status'])}")
            lines.append(f"- 分数：{row['score']}")
            lines.append(f"- 链接：{row['url']}")
            if row["greeting"]:
                lines.append(f"- 招呼语：{row['greeting']}")
            if row["error"]:
                lines.append(f"- 备注：{row['error']}")
            lines.append("")

    path.write_text("\n".join(lines), encoding="utf-8")
    return path, dict(counts)


def refresh_daily_reports(
    storage: Storage,
    reports_dir: Path,
    day: date,
    flow_path: Path | None = None,
    window: tuple | None = None,
    start_day: date | None = None,
) -> list[tuple[Path, dict[str, int]]]:
    """把这一天的日报全部重算一遍：先写"全部"那一份，再按当天真实出现过的平台各写一份。

    为什么不是"只写当天那一个平台"：同一天里跑过 BOSS 又跑过别的平台时，只重写其中一份
    会让另一份留在旧内容上——日报的名字里带日期，读的人默认它就是那天最新的事实。
    幂等：整文件覆写（不是追加），同一台机器上连着跑多次 `start_jobbot.py` 只会把当天那几份刷新，
    不会越跑越多份、也不会把行叠两遍。

    `window=(起时刻, 止时刻)`：这一场真的动过的那段时刻（第 22 号乙）。跨零点时不再把一场拆成两天。

    Args:
        storage: SQLite 台账对象。
        reports_dir: 日报输出目录。
        day: 报告或统计对应的自然日。
        flow_path: 判定流水 JSONL 文件路径。
        window: 本场闭区间 (起时刻, 止时刻)，用于跨零点流水统计。
        start_day: 本场起场日期，用于跨零点日报去重。

    Returns:
        全部日报的 (路径, 状态计数) 列表。"""
    # `offday`：这一份的日期不是本场起场日 ⇒ 分档段只指路（配合 `window` 两向都不重复、不混场）
    wrote = [write_daily_report(storage, reports_dir, day, None, flow_path, window,
                                offday=bool(start_day and day != start_day))]
    with closing(sqlite3.connect(str(storage.path), timeout=30)) as conn:
        平台们 = [str(r[0]) for r in conn.execute(
            "SELECT DISTINCT platform FROM applications "
            "WHERE substr(COALESCE(sent_at, created_at), 1, 10)=? ORDER BY platform",
            (day.isoformat(),),
        ).fetchall()]
    for name in 平台们:
        wrote.append(write_daily_report(storage, reports_dir, day, name))  # 分平台那份不读流水
    return wrote


def format_counts(counts: dict[str, int]) -> str:
    """按固定状态顺序将计数字典格式化为中文摘要。

    Args:
        counts: 状态名称到记录数量的映射。

    Returns:
        固定状态顺序的中文计数摘要。"""
    if not counts:
        return "暂无记录"
    order = ["sent", "planned", "unknown", "requires_action", "skipped", "failed"]
    parts = [f"{STATUS_LABELS.get(k, k)} {counts[k]}" for k in order if counts.get(k)]
    return "，".join(parts) if parts else "暂无记录"
