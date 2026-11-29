"""生成模板或 AI 招呼语，并执行事实、截断、矛盾和重问守卫。"""

from __future__ import annotations

import inspect
import json
import re
from dataclasses import dataclass

from .config import Profile
from .models import Job, MatchResult

# 「槽一：」这一族是 11-06 平台实跑里模型把提示词内部槽位名抄进正文那一条（`run=boss1793939777` 第 3 条，
# 已送达无锡盖酷）加进来的。只认「槽＋序号」，不认泛化的「序号＋冒号」：后者会连「统一、规范化」这种
# 正常中文一起打掉（构造反例实测 4/5 误杀，见第 103 批），而误杀的落点是回退模板——不是拦投递。
_PLACEHOLDER_RE = re.compile(r"\{[^}]*\}|\[[^\]]*\]|XX+|xx+|公司名称|岗位名称|职位名称|槽[一二三四五六七八九十0-9]")
# 简历补充.md 标注的劣势反面对照：招呼语里出现这些说法就是在夸大，直接回退模板。
# 「非全日制」「不流利」是对劣势的如实描述，不算夸大。
_OVERCLAIM_RE = re.compile(
    r"(?<!非)全日制|学位证?|(?<!不)流利|母语级|口语无障碍|(?:英语|日语|外语)[^，。；]{0,6}(?:交流|沟通|会议)"
)
_SENTENCE_ENDS = ("。", "！", "？", "；")
_CLAUSE_ENDS = ("，", "、", ",", " ")


def _归一(串) -> str:
    """比技能词之前把空白抹掉：档案里写「AI 辅助编程」，JD 与模型写「AI辅助编程」。

    第 24 号（#80）的真形状：用户把「AI 辅助编程」加进 `profile.yaml` 之后，带空格的档案词
    与不带空格的正文**互相看不见**——原句「看到贵司要做AI辅助编程，我没做过这块，但在 Cursor AI Agent
    上做过系统移行」照旧过闸（11-18 02:31 实测判矛盾=False）。这不是词表缺词，是比较器少了一步归一化。

    Args:
        串: 待归一化或处理的文本。

    Returns:
        去除空白并忽略大小写的字符串。"""
    return re.sub(r"\s+", "", str(串 or "")).casefold()


# 末句腰斩的名单：只收「必须带补语/宾语才能成句」的双字单位。
# 为什么不按单字判（在/到/于/和…）：同一枚单字既能挂残句（「错误率控制在。」）也能合法收尾
# （「工作氛围自由自在。」「他的考虑很周到。」），按单字判会把好句子拦死；拦下的落点是回退模板，
# 而模板是最千篇一律的那条 ⇒ 误杀比漏报更贵。11-06 本地实测里 V3 真跑出过前者，负对照就照它写。
_DANGLING_UNITS = (
    "控制在|限制在|停留在|关键在于|降低到|提升到|减少到|增加到|缩小到|扩大至|减少至|增加至|"
    "不低于|不高于|不超过|超过|大约|约为|旨在|属于|基于|位于|对于|至于|即使|即便|以及|并且|而且|或者|"
    "介于|区别于|适用于|依赖于|倾向于|相当于|等同于|聚焦于|着眼于|得益于|致力于|置身于|立足于|应用于|作用于"
)
_DANGLING_RE = re.compile(rf"(?:{_DANGLING_UNITS})\s*[。！？]?\s*$")
_TAIL_PILE_RE = re.compile(r"[，、；]\s*[。！？]\s*$")
_NO_TERMINATOR_RE = re.compile(r"[，、；,;：]\s*$")


def tail_defect(text: str) -> str:
    """末句读不通时返回一句缺陷说明，读得通返回空串。**只报不拦**：
    招呼语在校验之后还可能被模型自己收在半截短语上（11-06 实测 117 字那条以「错误率控制在。」收尾，
    而它在 120 窗口内，`validate_greeting` 的截断分支根本没进 ⇒ `校验过=True` 与「读得通」是两格）。
    这一格现在只进流水与尺子；要让它拦投递，得先裁"拦下之后走模板还是重问一次"。
    名单外的形状看不见 ⇒ 返回值只支持"至少这么多残"这种念法，不支持"一共几残"。

    Args:
        text: 待处理文本。

    Returns:
        可读的末句缺陷说明；没有识别到缺陷时返回空串。"""
    t = str(text or "").strip()
    if not t:
        return "空文本"
    m = _TAIL_PILE_RE.search(t)
    if m:
        return f"标点叠收尾「…{t[-10:]}」"
    m = _DANGLING_RE.search(t)
    if m:
        return f"末句以必须带补语的单位收尾「{m.group(0).strip()}」⇒…{t[-18:]}"
    if _NO_TERMINATOR_RE.search(t):
        return f"无句末标点收尾「…{t[-12:]}」"
    return ""


def truncate_text(text: str, max_chars: int) -> str:
    """在字数上限内优先按句、其次按子句截断文本并补句号。

    Args:
        text: 待处理文本。
        max_chars: 招呼语允许的最大字符数。

    Returns:
        不超过 max_chars 的正文，超长时按边界收尾。"""
    if len(text) <= max_chars:
        return text
    window = text[:max_chars]
    threshold = max(1, max_chars // 4)
    sentence = max(window.rfind(p) for p in _SENTENCE_ENDS)
    if sentence >= threshold:
        return window[: sentence + 1]
    clause = max(window.rfind(p) for p in _CLAUSE_ENDS)
    if clause >= threshold:
        return window[:clause].rstrip("，,；;、 ") + "。"
    return window[: max_chars - 1].rstrip("，,；;、 ") + "。"


@dataclass
class Greeting:
    """保存招呼语正文、来源、截断、拒绝、重问和 AI 素材审计信息。

    Attributes:
        text: 招呼语正文。
        source: 招呼语来源。
        raw_chars: 模型原稿字符数。
        truncated: 是否发生过截断。
        reject_reason: 最终回退原因。
        reject_head: 被拒原稿前 120 字。
        retried_reason: 成功前一次拒绝原因。
        retried_head: 成功前一次被拒原稿前 120 字。
        self_negation: 切除含糊自我否定的处数。
        ai_material: 正文点名的档案 AI 素材。
        job_asks_ai: 岗位是否涉及 AI。"""
    text: str
    source: str
    # 模型原本写了多少字（0＝没问过模型）。有 `chars` 才知道一条 120 字的正文是**天生 120 字**，
    # 还是写了 300 字被我们砍到 120——后者是「简历内容体现不全」被截断**伪装成已完成**。
    raw_chars: int = 0
    # 是否真的动过刀：由 `validate_greeting` 那一支决定，不让下游用长度差去猜
    #（`clean_greeting` 会折空白、剥引号，未截断的正文本来就会比原文短几个字，猜就会误报）。
    truncated: bool = False
    # 回退的那一次，被作废的正文长什么样、为什么作废——不留这两格的话，磁盘上只剩「回退了」这个事实，
    # 而 11-06 生产重跑正卡在这上面：同一条岗连着 3 次「未包含任何简历技能」，却没有任何地方能看到那 3 句原文。
    reject_reason: str = ""
    reject_head: str = ""
    # 「重问一次救回来」的那一次：首探为什么被拒、被拒的原文长什么样。
    # 2026-11-17 现读：今天桥 stdout 有 12 次「带原因重问一次」，而流水里 `source=ai 且带 reject_reason`＝0 条
    # ⇒ 这 12 次拒绝在磁盘上不存在，任何从流水算的回退率只是**模板最终率**（38.2%），不是守卫真实拒绝率（73.5%）。
    # 不复用 `reject_reason`：那一格的语义是"最终回退模板的原因"，`audit_run` H3 与 `preflight` P9 都按它数；
    # 混用会同时改掉两把尺的口径。这两格只在 `attempt > 0` 的成功分支里有值。
    retried_reason: str = ""
    retried_head: str = ""
    # 第 28 号（戊）：这一稿被切除过几处"宾语含糊的自我否定"。0＝没动刀。
    # 必须留痕而不是悄悄改：不留痕的话，"模板率为什么降了"和"句子为什么变短了"都答不出来。
    self_negation: int = 0
    # 第 6 号的直接度量：这一稿点到档案 AI 素材里的哪一枚（空＝没点到）。
    # 以前只能间接看"缺 AI 项目"这一档的计数，那数的是守卫拦了多少，不是首探写没写。
    ai_material: str = ""
    # 该不该被算进那枚直接度量的分母：本岗 JD 是否涉 AI（与守卫触发共用同一把尺 `job_mentions_ai`）
    job_asks_ai: bool = False


def clean_greeting(text: str) -> str:
    """压缩空白并剥离成对或不成对的外层引号。

    Args:
        text: 待处理文本。

    Returns:
        清理后的招呼语文本。"""
    text = re.sub(r"\s+", " ", (text or "")).strip()
    return text.strip("\"'“”‘’「」")


def template_greeting(
    profile: Profile,
    job: Job,
    matched_skills: list[str],
    max_chars: int = 120,
) -> str:
    """根据档案、岗位和命中技能生成确定性的兜底招呼语。

    Args:
        profile: 候选人简历档案。
        job: 待搜索、补充或发送的职位。
        matched_skills: 已命中的简历技能列表。
        max_chars: 招呼语允许的最大字符数。

    Returns:
        受字数上限约束的模板招呼语。"""
    target = profile.target_title.replace("工程师", "").strip() or "后端开发"
    skills = list(dict.fromkeys([*matched_skills, *profile.skills_core]))
    title = job.title.strip() or "相关岗位"
    # JD 涉 AI/大模型/智能体/移行 时，模板也带一句项目语料（AI 岗即便回退模板也能体现项目）。
    # 用原文 + re.I 匹配（别先 casefold 再找大写「AI」——那样永远匹配不上）。
    _ctx_raw = " ".join([job.title, *job.tags, (job.description or "")[:800]])
    ai_proj = bool(re.search(r"AI|Agent|人工智能|大模型|智能体|cursor|qoder|移行", _ctx_raw, re.I))

    def build(skill_count: int, title_text: str) -> str:
        """按指定技能数量和职位标题长度拼接一句模板正文。

        Args:
            skill_count: 模板中使用的技能数量。
            title_text: 模板中引用的职位标题。

        Returns:
            一句完整模板招呼语。"""
        chosen = "、".join(skills[:skill_count]) if skill_count else ""
        skill_part = f"，擅长{chosen}" if chosen else ""
        proj_part = "，做过用 Cursor AI Agent 的系统移行、也用 Qoder 做个人项目开发" if ai_proj else ""
        return (
            f"您好，我是{profile.name}，{profile.years_experience}年{target}经验{skill_part}{proj_part}。"
            f"看到「{title_text}」岗位与我的经历匹配，方便聊聊吗？"
        )

    for count in (2, 1, 0):
        text = build(count, title[:24])
        if len(text) <= max_chars:
            return text
    text = build(0, title[:16])
    return truncate_text(text, max_chars)


def validate_greeting(
    text: str,
    profile: Profile,
    job: Job,
    max_chars: int = 120,
    min_chars: int = 0,
) -> tuple[bool, str, str]:
    """清理并校验招呼语的占位符、夸大、姓名、技能、重复和字数。

    Args:
        text: 待处理文本。
        profile: 候选人简历档案。
        job: 待搜索、补充或发送的职位。
        max_chars: 招呼语允许的最大字符数。
        min_chars: 招呼语要求的最小字符数。

    Returns:
        (是否通过, 清理后正文, 拒绝原因) 元组。"""
    cleaned = clean_greeting(text)
    if not cleaned:
        return False, "", "AI 返回空文本"
    if _PLACEHOLDER_RE.search(cleaned):
        return False, cleaned, "含占位符"
    overclaim = _OVERCLAIM_RE.search(cleaned)
    if overclaim:
        return False, cleaned, f"含与档案劣势冲突的夸大表述「{overclaim.group(0)}」"
    if profile.name not in cleaned:
        return False, cleaned, "未包含姓名"
    # 畸形守卫（11-11）：模型偶发把「我是<姓名>，」复制两遍、或整句重复（上场上海那条实际发出过）。
    # 只拦畸形、正常语句不误伤；落点是回退模板，不是拦投递。
    if cleaned.count(f"我是{profile.name}") > 1:
        return False, cleaned, "姓名前缀重复（畸形）"
    _sents = [s.strip() for s in re.split(r"[。！？；]", cleaned) if len(s.strip()) >= 6]
    if len(_sents) != len(set(_sents)):
        return False, cleaned, "整句重复（畸形）"
    if not any(_归一(s) in _归一(cleaned) for s in profile.all_skills):
        return False, cleaned, "未包含任何简历技能"
    if len(cleaned) > max_chars:
        original = len(cleaned)
        cleaned = truncate_text(cleaned, max_chars)
        # 截断后连允许窗口的一半都不到：说明原文在窗口内没有可断的句界，内容被大段丢弃，算残稿。
        # 实测形状：模型写 141 字，窗口 120，只剩回第一段 43 字。
        if len(cleaned) * 2 < max_chars:
            return False, cleaned, f"截断后只剩 {len(cleaned)}/{original} 字（窗口 {max_chars}），判为残稿"
    if len(cleaned) < min_chars:
        return False, cleaned, f"招呼语过短（{len(cleaned)} 字 < {min_chars} 字）"
    return True, cleaned, ""


_MIGR_CLAIM_RE = re.compile(r"数据库迁移|数据迁移|迁移项目|Oracle\s*[→到\-]+\s*PostgreSQL")
_JOB_MIGR_RE = re.compile(r"迁移|移行|信创|国产化|国产替代|去IOE|去ioe")


def _offtopic_db_claim(text: str, job: Job) -> bool:
    """招呼语声称「数据库/数据迁移」，但岗位本身没提迁移/移行 ⇒ 判跑题、回退模板。
    （用户 11-12 明确：招聘信息没提数据库迁移，招呼不许出现「Oracle→PostgreSQL 迁移」。）
    只治「迁移」主张——单纯提 PostgreSQL/数据库技能词不算跑题。

    Args:
        text: 待处理文本。
        job: 待搜索、补充或发送的职位。

    Returns:
        True 表示迁移经历与岗位主题无关。"""
    if not _MIGR_CLAIM_RE.search(text):
        return False
    ctx = " ".join([job.title, *job.tags, (job.description or "")[:800]]).casefold()
    return not _JOB_MIGR_RE.search(ctx)


# JD 明确涉 AI 时，招呼必须体现 AI 相关项目（Cursor AI Agent 系统移行 / Qoder 个人开发）；
# 模型不写就回退到「带 AI 项目的模板」，别让 AI 岗的招呼只讲别的。强词才触发（裸 AI 太泛，不认）。
_AI_JOB_RE = re.compile(r"AI|Agent|人工智能|大模型|智能体|机器学习|aigc", re.I)
_AI_PROJ_RE = re.compile(r"cursor|qoder|ai\s*agent|系统移行|ai\s*项目", re.I)


def job_mentions_ai(job: Job) -> bool:
    """这岗是不是"涉 AI"——与 `_ai_project_missing` 共用这一把触发尺（同正则、同 800 字窗口），
    免得"首探的提醒"与"判据的触发"两套口径，那种不一致最后都会变成"提醒了却没判／判了没提醒"。

    Args:
        job: 待搜索、补充或发送的职位。

    Returns:
        True 表示岗位涉及 AI 主题。"""
    ctx = " ".join([job.title, *job.tags, (job.description or "")[:800]])
    return bool(_AI_JOB_RE.search(ctx))


def _ai_project_missing(text: str, job: Job) -> bool:
    """判断 AI 相关岗位的招呼语是否缺少档案中的 AI 项目素材。

    Args:
        text: 待处理文本。
        job: 待搜索、补充或发送的职位。

    Returns:
        True 表示 AI 岗正文未体现档案 AI 项目。"""
    if not job_mentions_ai(job):
        return False
    return not _AI_PROJ_RE.search(text)


# 第一人称职责主张：模型把《职位描述》里的职责搬成「我负责/我主导/我参与…」＝编造
# （11-13 用户第 1 项，平台实跑抓到「负责Web3相关后端服务的架构设计」「参与石头自有IoT平台建设」
# 「负责理财/资管系统开发与维护」等）。判据只认**档案锚点**：主张句里必须至少出现一个
# 档案真词（技能原词／档案公司名／项目专名），否则判编造、回退模板。
# 为什么不是「见到负责/主导就拦」：档案里「主导过 Oracle→PostgreSQL 迁移」「主导 Selenium 脚本维护平台」
# 都是真经历，一刀切会把它们误杀（11-12 那条硬守卫就是这么被撤回的）。
_CLAIM_VERBS_RE = re.compile(r"负责|主导|参与|担任|从事|做过")
_ANCHOR_EXTRA = ("手机银行", "目标储蓄", "银行", "华为", "MWC", "Cursor", "Qoder")


def _profile_anchors(profile: Profile) -> tuple[str, ...]:
    """收集档案技能、经历公司名和固定项目锚点。

    Args:
        profile: 候选人简历档案。

    Returns:
        可用于经历主张校验的档案锚点元组。"""
    companies = tuple(str(e.get("company") or "") for e in profile.experiences)
    return tuple(x for x in (*profile.all_skills, *_ANCHOR_EXTRA, *companies) if x)


def _unsupported_claim(text: str, profile: Profile, job: Job) -> bool:
    """第一句里的第一人称职责主张没有任何档案锚点 ⇒ 判编造；另外拦「把应聘公司写成雇主」。

    Args:
        text: 待处理文本。
        profile: 候选人简历档案。
        job: 待搜索、补充或发送的职位。

    Returns:
        True 表示第一人称经历主张缺乏档案依据或冒认应聘公司。"""
    first = re.split(r"[。！？；]", text, maxsplit=1)[0]
    if f"我是{profile.name}" in first and _CLAIM_VERBS_RE.search(first):
        hay = first.casefold()
        if not any(a.casefold() in hay for a in _profile_anchors(profile)):
            return True
    comp = (job.company or "").strip().rstrip("…. ")
    if len(comp) >= 4:
        # 「我在<应聘公司>」「在<应聘公司>的岗位中，我擅长/负责…」：把对方公司写成自己的雇主/在职方
        if re.search(rf"我(?:在|于)\s*{re.escape(comp)}", text):
            return True
        if re.search(
            rf"在\s*{re.escape(comp)}[^。！？；]{{0,12}}?我(?:负责|主导|参与|擅长|精通|熟悉|担任|从事|做过)", text
        ):
            return True
    return False


# ---- 乙：编造数字（11-13 平台实发过「提升系统稳定性约20%」，档案里只有 99.97%／0.3‰／40%）----
_NUMBER_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(%|％|‰|倍)")


def _profile_text(profile: Profile) -> str:
    """将候选人档案拼接为供事实守卫比对的文本。

    Args:
        profile: 候选人简历档案。

    Returns:
        用于数字和业务主张比对的档案全文。"""
    parts = [
        profile.name,
        str(profile.age),
        str(profile.years_experience),
        " ".join(profile.all_skills),
        profile.summary,
        " ".join(profile.highlights),
        " ".join(str(e) for e in profile.experiences),
        json.dumps(profile.raw, ensure_ascii=False, default=str),
        str(profile.education),
        " ".join(profile.weaknesses),
    ]
    return " ".join(parts)


def _unsupported_number(text: str, profile: Profile, job: Job) -> str:
    """招呼语里的「数字+单位」必须能在档案或职位原文里找到；找不到就是编造，返回那一枚。

    只在 `ai` 正文上生效：模板会原样引用职位标题里的数字（如「周末2倍」），那是 JD 的字。
    用「数字+单位」整枚比对，不做子串包含——档案里有 `2005` 不等于 `20%` 有出处。

    Args:
        text: 待处理文本。
        profile: 候选人简历档案。
        job: 待搜索、补充或发送的职位。

    Returns:
        首个没有出处的数字与单位组合；全部有出处时返回空串。"""
    pool = (_profile_text(profile) + " " + " ".join([job.title, *job.tags, job.description or ""])).replace(" ", "")
    for num, unit in _NUMBER_RE.findall(text):
        token = num + ("%" if unit in "%％" else unit)
        if token not in pool:
            return token
    return ""


# ---- 丙：把 JD 独有业务词写成自己的经历（11-13「主导过…如设备接入服务和数据存储与分析服务」）----
_CLAIM_VERB_RE = re.compile(r"主导过|负责过|做过|参与过|主导|负责|参与|涉及")
# 去掉这些词后还剩不到两个字 ⇒ 视为通用表达，不判。
_GENERIC_WORDS = (
    "系统|服务|平台|开发|设计|维护|优化|项目|业务|功能|模块|接口|数据|流程|团队|需求|代码|测试|部署|"
    "性能|稳定|质量|能力|经验|方向|岗位|公司|产品|客户|技术|方案|文档|管理|分析|实现|支持|建设|运营|"
    "监控|安全|架构|框架|后端|前端|数据库|微服务|高可用|分布式|并发|中间件|容器|算法|模型|核心|整体|"
    "相关|负责|主导|参与|使用|进行|完成|提升|提高|减少|降低|保障|确保|包括|以及|例如|比如|一方|独立|"
    "稳定性|扩展性|可用性|安全性|可维护性|可扩展性|兼容性|健壮性|并发性|吞吐量|响应速度|"
    "扩展|可用|兼容|健壮|吞吐|响应|容错|伸缩|效率|体验|性|与|和|及|等|为|在|的|如|多个|各种|各类|搭建|构建"
)


def _jd_only_claim(text: str, profile: Profile, job: Job) -> str:
    """「主导过/负责过/做过」后面那段小句里，出现**只在 JD 里、档案里没有**的业务词 ⇒ 判编造。

    做法：先把片段里的通用词整词剔掉，剩下的连续汉字段若 ≥3 字、在 JD 原文里出现、档案里没有，
    就判编造。为什么不是按子串扫：子串会在边界留残字（「系统稳定性与扩展」→「统稳定性与扩」），
    把通用质量词误判成业务词；整词剔完再看剩余段，才不会把「稳定性/扩展性」当作经历主张。

    Args:
        text: 待处理文本。
        profile: 候选人简历档案。
        job: 待搜索、补充或发送的职位。

    Returns:
        首个仅出现在 JD 中的业务词；未发现时返回空串。"""
    jd = " ".join([job.title, *job.tags, (job.description or "")[:2000]])
    prof = _profile_text(profile)
    for sentence in re.split(r"[。！？；]", text):
        m = _CLAIM_VERB_RE.search(sentence)
        if not m:
            continue
        for frag in re.split(r"[，、,;]", sentence[m.end():]):
            for seg in re.split(_GENERIC_WORDS, frag):
                # 段里可能夹着英文（「涉及SMPP协议对接」）⇒ 逐段再切出连续汉字段去和 JD 比对
                for run in re.findall(r"[\u4e00-\u9fff]{3,}", seg):
                    if run in prof or run not in jd:
                        continue
                    return run
    return ""


RETRY_RULES = (
    "\n【上一稿被校验拒绝：{reason}】请严格重写一稿，必须同时满足："
    "① 第一句只写对方岗位要做什么（「看到贵司要做…」），不许出现「我负责/我主导/我做过」；"
    "② 正文至少写一个档案技能原词（Java、Spring Boot、Oracle、PostgreSQL 等原样写）；"
    "③ 只用档案里真实存在的数字与业务名，拿不准就不写数字；"
    "④ 不要照抄上一稿。"
)

# 第 20 号＋第 123 批那条（#57）合成本档：上一稿**超窗**时不再"截完照发"也不再"直接判残稿"，
# 而是带着剩余字数重问一次，明确索要一稿写进窗口里的。
# 为什么不是"把残稿阈值放宽"：11-18 把 5 段被截断的稿子逐段喂回守卫链，5/5 判「未包含任何简历技能」
# ——截掉的那半句正好是带技能的那半，放宽定义等于把没技能的半截话发出去（第一百五十二批）。
RETRY_LENGTH = (
    "\n【上一稿太长：{raw} 字，超过 {window} 字上限，机器截断后只剩 {kept} 字、把带技能那半句砍掉了】"
    "请重写一稿，**全文控制在 {budget} 字以内**（不是写完再砍）："
    "只保留一句「看到贵司要做…」＋一条档案亮点＋**一个档案技能原词**，其余删掉。"
)

# 11-24 最近两场 8 次招呼语只过 3 次：JD 独有业务、档案外数字、缺 AI 项目合计 5 次回退。
# 这三档改为一次定向重问；守卫不放宽，二稿仍不过就回退模板。
RETRY_JD_ONLY = (
    "\n【上一稿把 JD 独有业务写成自己的经历】只写两句："
    "第一句「我是<姓名>，看到贵司要<JD 原词>，<对方要做什么>」；"
    "第二句「我在<档案技能>上有经验，<完整照抄一条档案亮点>」。"
    "第二句禁止出现任何 JD 业务词；禁止用「我负责/主导/做过/支撑/实现」认领 JD 的活；不要写数字。"
)
RETRY_NUMBER = (
    "\n【上一稿含档案外数字】重写时删掉所有数字、百分比、倍数、千分号；"
    "只保留第一句点岗和第二句档案技能或具体对象亮点，不得补写新数字。"
)
RETRY_AI = (
    "\n【上一稿缺 AI 项目】正文第二句必须原样写「我用 Cursor AI Agent 完成过系统移行」"
    "或「我用 Qoder AI Agent 做过个人项目开发」；第一句点岗，最后补一个档案技能原词；不要写数字。"
)
RETRY_WHITELIST = (
    "复用了与本岗无关的数据库迁移亮点",
    "未包含任何简历技能",
    "超长：",
    "把 JD 里的「",
    "第一人称职责主张没有档案依据",
    "正文含档案里没有的数字「",
    "数字「",
    "JD 涉 AI 但没体现 AI 项目",
)


def _too_long_reason(raw: int, window: int, kept: int) -> str:
    """超窗那一格的固定措辞：既是给人看的拒绝原因，也是白名单认的那枚前缀（`超长：`）。

    Args:
        raw: 清理后原稿字符数。
        window: 配置的字数上限。
        kept: 截断后保留的字符数。

    Returns:
        固定格式的超长拒绝原因。"""
    return f"超长：上一稿 {raw} 字＞窗口 {window} 字（机器截断后只剩 {kept} 字）"


def should_retry(reason: str) -> bool:
    """这一条拒绝理由值不值得再问一次模型；同一句正文始终要过全部守卫。

    Args:
        reason: 拒绝、重问或跳过原因。

    Returns:
        True 表示该拒绝原因允许定向重问一次。"""
    return any(k in str(reason or "") for k in RETRY_WHITELIST)


def retry_rules_for(reason: str, raw: int, window: int, kept: int, budget: int) -> str:
    """按拒绝原因选择对应的一次性重问提示词。

    Args:
        reason: 拒绝、重问或跳过原因。
        raw: 原始字符数或原始文本。
        window: 上一稿的字数上限。
        kept: 截断后保留的字符数。
        budget: 重问稿允许的最大字符数。

    Returns:
        对应拒绝原因的重问提示词。"""
    if reason.startswith("超长："):
        return RETRY_LENGTH.format(raw=raw, window=window, kept=kept, budget=budget)
    if reason.startswith(("把 JD 里的「", "第一人称职责主张没有档案依据")):
        return RETRY_JD_ONLY
    if reason.startswith(("正文含档案里没有的数字「", "数字「")):
        return RETRY_NUMBER
    if reason.startswith("JD 涉 AI 但没体现 AI 项目"):
        return RETRY_AI
    return RETRY_RULES.format(reason=reason)


# ---- 第 28 号（戊，11-19 用户点）：生成之后，确定性切除"宾语含糊的自我否定"那半句 ----
# 为什么不选丁（放宽矛盾守卫）：放宽等于把「我没做过这块」原样发给招聘方。
#   11-18 现读：当天**已发出**的 30 条招呼语里 5 条含这副句式、台账 210 行里 25 行含「没做过」⇒ 不是假想代价。
# 为什么不选丙（只改提示词）：`PRE_RULES` 现在就在说"别对档案里有的技能说没做过"，11-18 那场 5/5 照样撞
#   ⇒「提示词只降频、不定音」这条老规矩再一次成立。
# 只切**宾语含糊**那一种（这块／这些／这类／这方面…）：宾语是档案里的具体技能时（「我没做过微服务」）
#   那正是矛盾守卫要拦的东西，切掉等于把缺陷藏起来 ⇒ 那种句子照常拦、照常回退模板。
_VAGUE_NOT_DONE = r"(?:这块儿|这块|那块|这部分|那些|这些|这类|那类|此块|这方面|那一块)"
SELF_NEGATION_RE = re.compile(
    r"我(?:并|也)?(?:没有|没)做过" + _VAGUE_NOT_DONE + r"\s*[，,、;；]?\s*(?:但\s*[是]?)?"
)


def strip_self_negation(text: str) -> tuple[str, int]:
    """切掉宾语含糊的自我否定从句，返回（新正文，切了几处）。

    切完补一次标点缝合（`，，`／开头逗号／句中小句号后跟逗号），免得留出一个断句。
    **不动守卫**：矛盾档那条闸还在原处，只是这一副句式不再喂给它。

    Args:
        text: 待处理文本。

    Returns:
        (新正文, 切除处数) 元组。"""
    串 = str(text or "")
    新, 数 = SELF_NEGATION_RE.subn("", 串)
    if not 数:
        return 串, 0
    新 = re.sub(r"[，,]{2,}", "，", 新)
    新 = re.sub(r"([。！？；])[，,]", r"\1", 新)
    新 = re.sub(r"^[，,、]+", "", 新)
    return 新.strip(), 数


def ai_material_tokens(profile: Profile) -> tuple[str, ...]:
    """档案里点名过的 **AI 工具**名（第 6 号直接度量的取词，不写死品牌名）。

    只认「`X` AI Agent」这种搭配里的 `X`：11-19 档案现读
    `使用 Cursor AI Agent 完成系统移行，使用 Qoder AI Agent 进行个人项目开发` ⇒ 拿到 `Cursor`、`Qoder`。
    ⚠️ 第一版我写成"含 AI 的句子里所有 ASCII 词"，一把捞回 21 枚（Oracle／GCP／Docker／Naver 都进来了）
    ——那会把"正文提了任何英文工具名"都算成点名素材，这枚度量就此恒真。
    ⚠️ 第二版仍漏一枚：语料里带上了 `all_skills`，而技能表本身有一枚叫「AI Agent」，
    于是 `…Docker AI Agent AI辅助编程` 这种拼接把 **Docker** 也当成工具名。⇒ 语料只取"叙述性文本"
    （summary／写作风格／亮点／经历），技能表不进：技能名是打分用的词表，不是"我用过某工具"的素材。

    Args:
        profile: 候选人简历档案。

    Returns:
        档案叙述文本中识别出的 AI 工具名元组。"""
    全 = " ".join([profile.summary, profile.greeting_style, *profile.highlights,
                   *[str(v) for e in profile.experiences for v in e.values()]])
    词: list[str] = []
    for m in re.finditer(r"([A-Za-z][A-Za-z0-9+#.\-]{2,})(?:\s+AI\s+Agent|的?\s*AI\s*编程)", 全):
        if m.group(1) not in 词:
            词.append(m.group(1))
    return tuple(词)


def ai_material_named(text: str, profile: Profile) -> str:
    """这句话点到了档案里的哪一枚 AI 素材（没点到返回空串）。

    Args:
        text: 待处理文本。
        profile: 候选人简历档案。

    Returns:
        正文首个点名的档案 AI 工具；未点名时返回空串。"""
    串 = str(text or "").lower()
    for 词 in ai_material_tokens(profile):
        if 词.lower() in 串:
            return 词
    return ""



def demands_profile_skills(job: Job, profile: Profile) -> list[str]:
    """《职位描述》里"要做/要求/需要"的那件事，正好命中档案技能或经历锚点的，列出来。

    用途只有一个：**首探之前**就把"别说没做过"这句话讲清楚。
    11-17 现读（本场 --send，22:43-23:53）：11 条招呼语里 6 条最终回退模板，其中
    「说『没做过』但 JD 要的正是档案里有的技能」占 **3 条**、白烧 1407 秒里的约 700 秒——
    模型照着 `GREETING_SYSTEM` 那句例句的骨架写「看到贵司要做<域>，我没做过这块，但在 Java/Spring 上有经验」，
    把 `<域>` 填成了档案里**就有**的东西。
    这里不是改例句、也不是放宽守卫（例句教的是诚实、守卫拦的是自相矛盾，两者都不该为了少烧一次而削弱），
    而是**按岗**提前把条件说明白：这个岗要的东西档案里就有 ⇒ 正文里别出现"没做过"。

    Args:
        job: 待搜索、补充或发送的职位。
        profile: 候选人简历档案。

    Returns:
        岗位明确要求且档案已有对应经历的技能或锚点。"""
    文本 = " ".join([job.title or "", job.description or "", *job.tags])
    特定 = [s for s in profile.all_skills if s not in _GENERIC_SKILLS_FOR_CONTRADICTION]
    特定 += list(_EXPERIENCE_ANCHORS)
    中: list[str] = []
    for m in _JD_DEMAND_RE.finditer(文本):
        段 = m.group(1).casefold()
        for s in 特定:
            if _归一(s) in _归一(段) and s not in 中:
                中.append(s)
    return 中


_JD_DEMAND_RE = re.compile(r"(?:要做|要求|需要|负责)([^，。；]{1,24})")

# 首探就带上：只说"这岗要的东西档案里就有 ⇒ 别写没做过"，不加新要求、不动例句、不放宽任何守卫
PRE_RULES = (
    "\n【本岗注意】《职位描述》要的「{terms}」在【候选人档案】里**都有对应经历**，"
    "所以正文里不许出现「我没做过/没接触过/没有相关经验」这类说法——直接说你在这一块做过什么。"
    "（只有档案里确实没有的领域才可以说没做过，那种时候要另起一句说明你在相邻侧能配合。）"
)


def _accepts_extra_rules(fn) -> bool:
    """夹具/旧客户端没有 extra_rules 参数时就不重问（保持既有行为）。

    Args:
        fn: 待检查是否支持额外规则参数的可调用对象。

    Returns:
        True 表示可调用对象签名支持 extra_rules。"""
    try:
        return "extra_rules" in inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False


# 丙（11-18 用户点）：涉 AI 的岗，首探之前就把守卫要的那两条档案素材摆到台面上。
# 11-17 那场 21 行拒绝里这一档占 9 行（最大单档），而 `config/profile.yaml` 第 46/62/115/116 行
# 本来就写着 AI Agent、Cursor 移行、Qoder 个人项目——守卫要求的东西档案里有，
# 以前只在**被拒之后**用 `RETRY_RULES` 说"你漏了 AI 项目"，首探一个字不提 ⇒ 白烧一次 200 秒。
# 与第 6 号同一枚机制：只补信息，不放宽 `_ai_project_missing`（它照原样判）。
PRE_AI = (
    "\n【本岗注意】这个岗的《职位描述》提到 AI／大模型／智能体。【候选人档案】里**有**这两条真经历："
    "用 Cursor AI Agent 完成系统移行、用 Qoder AI Agent 做个人项目开发。"
    "正文第二句必须从下面两句里**原样选一句**："
    "「我用 Cursor AI Agent 完成过系统移行」或「我用 Qoder AI Agent 做过个人项目开发」。"
    "只写一句，不得改写、不得遗漏；第一句点岗，最后才补一个档案技能原词。"
)


def build_greeting(
    ai_client,
    profile: Profile,
    job: Job,
    match: MatchResult,
    max_chars: int = 120,
    logger=None,
    min_chars: int = 0,
) -> Greeting:
    """生成 AI 或模板招呼语，并在允许时执行一次定向重问。

    Args:
        ai_client: AI 客户端；为 None 时只生成模板。
        profile: 候选人简历档案。
        job: 待搜索、补充或发送的职位。
        match: 职位的规则或 AI 增强匹配结果。
        max_chars: 招呼语允许的最大字符数。
        logger: 日志记录器；为 None 时使用模块默认记录器。
        min_chars: 招呼语要求的最小字符数。

    Returns:
        包含正文、来源和审计信息的 Greeting。"""
    rejected, why = "", ""
    切数 = 0
    素材 = ""
    岗涉AI = False
    if ai_client is not None and getattr(ai_client, "enabled", False):
        can_retry = _accepts_extra_rules(getattr(ai_client, "write_greeting", None))
        # 首探之前的按岗说明：第 6 号（别对档案里有的技能说"没做过"）＋丙（涉 AI 就点名档案那两条 AI 素材）
        按岗说明: list[str] = []
        要事 = demands_profile_skills(job, profile) if can_retry else []
        if 要事:
            按岗说明.append(PRE_RULES.format(terms="、".join(要事[:3])))
        # 这一枚同时是第 6 号直接度量的分母：提醒用的是它，数"首探有没有点名档案 AI 素材"也用同一枚
        岗涉AI = job_mentions_ai(job)
        if can_retry and 岗涉AI:
            按岗说明.append(PRE_AI)
        if 按岗说明:
            candidate = ai_client.write_greeting(job, match, extra_rules="".join(按岗说明))
        else:
            candidate = ai_client.write_greeting(job, match)
        attempt = 0
        已切 = False
        while True:
            if not candidate:
                rejected, why = "", "AI 返回空文本"
                break
            素材 = ai_material_named(candidate, profile) or 素材
            原文长度 = len(clean_greeting(candidate))
            ok, cleaned, reason = validate_greeting(candidate, profile, job, max_chars, min_chars)
            # 第 20 号／第 123 批那格（#57）：超窗不再"截完照发"，也不再"截剩一半就判残稿回退模板"。
            # 放在其它守卫**之前**，因为它是"这一稿根本不该被采用"的那类——后面的六道闸吃的是截断后的文本，
            # 而截断本身就会把带技能那半句砍掉（152 批实测 5/5），那时再查技能只会得到一句假结论。
            if 原文长度 > max_chars:
                ok = False
                reason = _too_long_reason(原文长度, max_chars, len(cleaned))
            if ok and _unsupported_claim(cleaned, profile, job):
                ok, reason = False, "第一人称职责主张没有档案依据（把 JD 职责/应聘公司写成自己的经历）"
            if ok and _contradictory_not_done(cleaned, profile):
                ok, reason = False, "说「没做过」但 JD 要的正是档案里有的技能（自相矛盾）"
            if ok and _offtopic_db_claim(cleaned, job):
                ok, reason = False, "复用了与本岗无关的数据库迁移亮点（跑题）"
            if ok and _ai_project_missing(cleaned, job):
                ok, reason = False, "JD 涉 AI 但没体现 AI 项目（回退带 AI 项目的模板）"
            if ok:
                bad_num = _unsupported_number(cleaned, profile, job)
                if bad_num:
                    ok, reason = False, f"正文含档案里没有的数字「{bad_num}」"
            if ok:
                bad_attr = _misattributed_number(cleaned, profile)
                if bad_attr:
                    ok, reason = False, f"数字「{bad_attr}」没跟档案里的来源词一起出现（疑似挂错来源）"
            if ok:
                jd_term = _jd_only_claim(cleaned, profile, job)
                if jd_term:
                    ok, reason = False, f"把 JD 里的「{jd_term}」写成自己的经历"
            if ok:
                # 判定"有没有被截"用同一条干净化后的长度比：截断分支若跑过，cleaned 一定比
                # 只做过 clean_greeting 的候选短；不看这个就直接比原文长度，会把折空白误报成截断。
                # `attempt > 0` ⇒ 这一句是**重问救回来的**：把首探被拒的原因与原文一起带走，
                # 否则磁盘上只剩"这次成功了"，那 12 次拒绝就等于没发生过（第 59 号）。
                return Greeting(cleaned, "ai", raw_chars=len(candidate),
                                truncated=len(cleaned) < len(clean_greeting(candidate)),
                                retried_reason=why if attempt else "",
                                retried_head=rejected[:120] if attempt else "",
                                self_negation=切数, ai_material=素材, job_asks_ai=岗涉AI)
            # 第 28 号（戊，11-19 用户点）：被"自相矛盾"这一档判死的稿，先做一次**确定性切除**，再重走同一套闸。
            # 为什么不选丁（放宽守卫）：放宽等于把「我没做过这块」发给招聘方——11-18 已发的 30 条里就有 5 条含它；
            # 为什么不选乙（重问）：该档历史 0/6 救回，白烧 200 秒。
            # 关键限制：**只在守卫已经判死之后才动刀**⇒ 原稿本来能过的（档案确实没有的领域）一个字都不改；
            #           且只切一次（`已切`），免得切完仍被判死时来回打转。
            if not 已切 and reason.startswith("说「没做过」"):
                新稿, 本次 = strip_self_negation(candidate)
                if 本次:
                    已切 = True
                    切数 += 本次
                    if logger:
                        logger.info("第 28 号 戊：切除宾语含糊的自我否定 %d 处（%d 字 → %d 字），重走同一套闸",
                                    本次, len(candidate), len(新稿))
                    candidate = 新稿
                    continue
            # 只有白名单里的档位才定向重问一次；不在名单里的当场回退模板。
            # 日志与流水都要说出为什么没重问，避免把未重问误读成重问失败。
            能重问 = can_retry and attempt == 0 and should_retry(reason)
            if logger:
                if 能重问:
                    尾 = "带原因重问一次"
                elif can_retry and attempt == 0:
                    尾 = "回退模板（该档重问实测救回≈0，不再白烧一次生成）"
                else:
                    尾 = "回退模板"
                logger.warning("AI 招呼语不可用（%s），%s", reason, 尾)
            rejected, why = cleaned, reason
            if not 能重问:
                break
            attempt += 1
            额外 = retry_rules_for(
                reason,
                raw=原文长度,
                window=max_chars,
                kept=len(cleaned),
                budget=max(min_chars, max_chars - 10),
            )
            candidate = ai_client.write_greeting(job, match, extra_rules=额外)
    return Greeting(template_greeting(profile, job, match.matched_skills, max_chars), "template",
                    reject_reason=why, reject_head=rejected[:120],
                    self_negation=切数, ai_material=素材, job_asks_ai=岗涉AI)


# ---- 甲补：JD 要的正是档案里有的具体技能，却写「没做过这块」＝自相矛盾 ----
_CONTRADICT_RE = re.compile(r"(?:要做|要求|需要)([^，。；]{1,20})[，,]?\s*我(?:没有做过|没做过|没有相关经验|没有经验)")
# 只排除「后端开发」：Node.js 岗「要做 Node.js 后端开发，我没做过」由 Node.js 自己判；
# 「微服务」必须留在表里——JD 要微服务却说没做过、又举 Spring Cloud 经历，就是自相矛盾（11-14 第 4 条）。
_GENERIC_SKILLS_FOR_CONTRADICTION = {"后端开发"}


# 经历里的领域词（都来自档案：信雅达对日开发、乐天项目组、日本银行、金融/通信客户）。
# 11-16 平台：「对日软件开发项目，我没有做过这块」＝少报，必须判矛盾。
_EXPERIENCE_ANCHORS = ("对日", "日本", "银行", "金融", "通信")


def _contradictory_not_done(text: str, profile: Profile) -> bool:
    """识别岗位要求与档案已有技能相同却声称没做的矛盾句。

    Args:
        text: 待处理文本。
        profile: 候选人简历档案。

    Returns:
        True 表示发现自相矛盾的没做过表述。"""
    specific = [s for s in profile.all_skills if s not in _GENERIC_SKILLS_FOR_CONTRADICTION]
    specific += list(_EXPERIENCE_ANCHORS)
    for m in _CONTRADICT_RE.finditer(text):
        seg = _归一(m.group(1))
        if any(_归一(s) in seg for s in specific):
            return True
    return False


# ---- 乙补：数字挂错来源（11-14 金千枝：「Cursor 系统移行…减少测试工时约 40%」，40% 其实出自 Selenium 平台）----
def _cjk_ngrams(text: str, n: int = 4) -> set[str]:
    """提取连续汉字文本中的固定长度 n-gram 集合。

    Args:
        text: 待处理文本。
        n: 汉字 n-gram 的长度。

    Returns:
        汉字 n-gram 集合。"""
    flat = re.sub(r"\s+", "", text)
    out: set[str] = set()
    for run in re.findall(r"[\u4e00-\u9fff]{4,}", flat):
        out.update(run[i : i + n] for i in range(len(run) - n + 1))
    return out


def _number_sources(profile: Profile) -> dict[str, list[str]]:
    """档案里每个「数字+单位」出现在哪些句子里（亮点/简介/经历/项目）。

    Args:
        profile: 候选人简历档案。

    Returns:
        数字单位组合到档案来源句列表的映射。"""
    corpus = "；".join(
        [*profile.highlights, profile.summary,
         *(str(e) for e in profile.experiences),
         *(str(x) for x in profile.raw.get("projects", []))]
    )
    sources: dict[str, list[str]] = {}
    for sent in re.split(r"[；;。]", corpus):
        for num, unit in _NUMBER_RE.findall(sent):
            token = num + ("%" if unit in "%％" else unit)
            sources.setdefault(token, []).append(sent)
    return sources


def _misattributed_number(text: str, profile: Profile) -> str:
    """数字必须在招呼句里带上它的档案来源词：40% 出自「Selenium…减少回归测试约 40% 工时」，
    写成「Cursor 系统移行…减少测试工时约 40%」＝把两件事缝在一起。
    判据＝招呼句与该数字的档案来源句共享 ≥4 字汉字片段；不共享就判挂错来源、回退模板。
    实测（11-14 全 38 条已发正文）：命中 1 条（正是金千枝那条），误杀 0。

    Args:
        text: 待处理文本。
        profile: 候选人简历档案。

    Returns:
        首个来源归属可疑的数字组合；未发现时返回空串。"""
    sources = _number_sources(profile)
    for sent in re.split(r"[。！？；]", text):
        grams = _cjk_ngrams(sent)
        for num, unit in _NUMBER_RE.findall(sent):
            token = num + ("%" if unit in "%％" else unit)
            srcs = sources.get(token)
            if not srcs:
                continue  # 档案里没有这个数字 ⇒ 交给乙那一格
            if not any(grams & _cjk_ngrams(s) for s in srcs):
                return token
    return ""
