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
    """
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


def clean_greeting(text: str) -> str:
    text = re.sub(r"\s+", " ", (text or "")).strip()
    return text.strip("\"'“”‘’「」")


def template_greeting(
    profile: Profile,
    job: Job,
    matched_skills: list[str],
    max_chars: int = 120,
) -> str:
    target = profile.target_title.replace("工程师", "").strip() or "后端开发"
    skills = list(dict.fromkeys([*matched_skills, *profile.skills_core]))
    title = job.title.strip() or "相关岗位"
    # JD 涉 AI/大模型/智能体/移行 时，模板也带一句项目语料（AI 岗即便回退模板也能体现项目）。
    # 用原文 + re.I 匹配（别先 casefold 再找大写「AI」——那样永远匹配不上）。
    _ctx_raw = " ".join([job.title, *job.tags, (job.description or "")[:800]])
    ai_proj = bool(re.search(r"AI|Agent|人工智能|大模型|智能体|cursor|qoder|移行", _ctx_raw, re.I))

    def build(skill_count: int, title_text: str) -> str:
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
    if not any(s.casefold() in cleaned.casefold() for s in profile.all_skills):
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
    只治「迁移」主张——单纯提 PostgreSQL/数据库技能词不算跑题。"""
    if not _MIGR_CLAIM_RE.search(text):
        return False
    ctx = " ".join([job.title, *job.tags, (job.description or "")[:800]]).casefold()
    return not _JOB_MIGR_RE.search(ctx)


# JD 明确涉 AI 时，招呼必须体现 AI 相关项目（Cursor AI Agent 系统移行 / Qoder 个人开发）；
# 模型不写就回退到「带 AI 项目的模板」，别让 AI 岗的招呼只讲别的。强词才触发（裸 AI 太泛，不认）。
_AI_JOB_RE = re.compile(r"AI|Agent|人工智能|大模型|智能体|机器学习|aigc", re.I)
_AI_PROJ_RE = re.compile(r"cursor|qoder|ai\s*agent|系统移行|ai\s*项目", re.I)


def _ai_project_missing(text: str, job: Job) -> bool:
    ctx = " ".join([job.title, *job.tags, (job.description or "")[:800]])
    if not _AI_JOB_RE.search(ctx):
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
    companies = tuple(str(e.get("company") or "") for e in profile.experiences)
    return tuple(x for x in (*profile.all_skills, *_ANCHOR_EXTRA, *companies) if x)


def _unsupported_claim(text: str, profile: Profile, job: Job) -> bool:
    """第一句里的第一人称职责主张没有任何档案锚点 ⇒ 判编造；另外拦「把应聘公司写成雇主」。"""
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
    """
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
    "相关|负责|主导|参与|使用|进行|完成|提升|提高|减少|降低|保障|确保|包括|以及|例如|比如|一方|"
    "稳定性|扩展性|可用性|安全性|可维护性|可扩展性|兼容性|健壮性|并发性|吞吐量|响应速度|"
    "扩展|可用|兼容|健壮|吞吐|响应|容错|伸缩|效率|体验|性|与|和|及|等|为|在|的|如|多个|各种|各类|搭建|构建"
)


def _jd_only_claim(text: str, profile: Profile, job: Job) -> str:
    """「主导过/负责过/做过」后面那段小句里，出现**只在 JD 里、档案里没有**的业务词 ⇒ 判编造。

    做法：先把片段里的通用词整词剔掉，剩下的连续汉字段若 ≥3 字、在 JD 原文里出现、档案里没有，
    就判编造。为什么不是按子串扫：子串会在边界留残字（「系统稳定性与扩展」→「统稳定性与扩」），
    把通用质量词误判成业务词；整词剔完再看剩余段，才不会把「稳定性/扩展性」当作经历主张。
    """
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


def _accepts_extra_rules(fn) -> bool:
    """夹具/旧客户端没有 extra_rules 参数时就不重问（保持既有行为）。"""
    try:
        return "extra_rules" in inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False


def build_greeting(
    ai_client,
    profile: Profile,
    job: Job,
    match: MatchResult,
    max_chars: int = 120,
    logger=None,
    min_chars: int = 0,
) -> Greeting:
    rejected, why = "", ""
    if ai_client is not None and getattr(ai_client, "enabled", False):
        can_retry = _accepts_extra_rules(getattr(ai_client, "write_greeting", None))
        candidate = ai_client.write_greeting(job, match)
        attempt = 0
        while True:
            if not candidate:
                rejected, why = "", "AI 返回空文本"
                break
            ok, cleaned, reason = validate_greeting(candidate, profile, job, max_chars, min_chars)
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
                return Greeting(cleaned, "ai", raw_chars=len(candidate),
                                truncated=len(cleaned) < len(clean_greeting(candidate)))
            if logger:
                tail = "带原因重问一次" if can_retry and attempt == 0 else "回退模板"
                logger.warning("AI 招呼语不可用（%s），%s", reason, tail)
            rejected, why = cleaned, reason
            if not can_retry or attempt >= 1:
                break
            attempt += 1
            candidate = ai_client.write_greeting(job, match, extra_rules=RETRY_RULES.format(reason=reason))
    return Greeting(template_greeting(profile, job, match.matched_skills, max_chars), "template",
                    reject_reason=why, reject_head=rejected[:120])


# ---- 甲补：JD 要的正是档案里有的具体技能，却写「没做过这块」＝自相矛盾 ----
_CONTRADICT_RE = re.compile(r"(?:要做|要求|需要)([^，。；]{1,20})[，,]?\s*我(?:没有做过|没做过|没有相关经验|没有经验)")
# 只排除「后端开发」：Node.js 岗「要做 Node.js 后端开发，我没做过」由 Node.js 自己判；
# 「微服务」必须留在表里——JD 要微服务却说没做过、又举 Spring Cloud 经历，就是自相矛盾（11-14 第 4 条）。
_GENERIC_SKILLS_FOR_CONTRADICTION = {"后端开发"}


# 经历里的领域词（都来自档案：信雅达对日开发、乐天项目组、日本银行、金融/通信客户）。
# 11-16 平台：「对日软件开发项目，我没有做过这块」＝少报，必须判矛盾。
_EXPERIENCE_ANCHORS = ("对日", "日本", "银行", "金融", "通信")


def _contradictory_not_done(text: str, profile: Profile) -> bool:
    specific = [s for s in profile.all_skills if s not in _GENERIC_SKILLS_FOR_CONTRADICTION]
    specific += list(_EXPERIENCE_ANCHORS)
    for m in _CONTRADICT_RE.finditer(text):
        seg = m.group(1).casefold()
        if any(s.casefold() in seg for s in specific):
            return True
    return False


# ---- 乙补：数字挂错来源（11-14 金千枝：「Cursor 系统移行…减少测试工时约 40%」，40% 其实出自 Selenium 平台）----
def _cjk_ngrams(text: str, n: int = 4) -> set[str]:
    flat = re.sub(r"\s+", "", text)
    out: set[str] = set()
    for run in re.findall(r"[\u4e00-\u9fff]{4,}", flat):
        out.update(run[i : i + n] for i in range(len(run) - n + 1))
    return out


def _number_sources(profile: Profile) -> dict[str, list[str]]:
    """档案里每个「数字+单位」出现在哪些句子里（亮点/简介/经历/项目）。"""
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
    """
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
