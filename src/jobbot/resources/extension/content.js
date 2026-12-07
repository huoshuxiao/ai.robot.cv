/**
 * @file 职位页内容脚本：提取岗位、规则与 AI 评分、生成招呼语并执行自动计划、发送及预检。
 */

/**
 * 初始化当前页面的扩展内容脚本。
*/
(function () {
  if (window.__jobbotLoaded) return;
  window.__jobbotLoaded = true;

  const P = window.JOBBOT_PROFILE;
  if (!P || P.configured === false) {
    console.error("[jobbot] 候选人档案未配置：请先运行 jobbot sync-profile");
    return;
  }
  // 每一枚写进存储的状态都盖上「哪一版扩展写的」。没有这一枚，事后读到 `entryNavigatedFor` 缺失
  // 就分不开「这一场没触发那道闸」与「写它的扩展根本不认识这个字段」——E／F 两格一直卡在这上面。
  // `getManifest()` 在内容脚本里是同步可用的；取不到时留空串，不许让一次状态写盘整条抛出去。
  const EXT_VERSION = (/**
    * 读取当前扩展版本号，读取失败时返回空串。
    */ () => {
    try {
      return (chrome.runtime.getManifest && chrome.runtime.getManifest().version) || "";
    } catch (error) {
      return "";
    }
  })();
  const IS_ZHAOPIN =
    location.hostname === "www.zhaopin.com" ||
    location.hostname === "sou.zhaopin.com" ||
    location.hostname === "i.zhaopin.com";
  const IS_51JOB =
    location.hostname === "www.51job.com" ||
    location.hostname === "we.51job.com" ||
    location.hostname === "jobs.51job.com";
  const PLATFORM = IS_51JOB ? "51job" : (IS_ZHAOPIN ? "zhaopin" : "boss");
  const CARD = IS_51JOB ? ".joblist-item" : (IS_ZHAOPIN ? ".job-card, .joblist-box__item" : ".job-card-wrap");
  const CHAT_BTN = IS_51JOB
    ? ".btn.apply"
    : (IS_ZHAOPIN
      ? ".summary-planes__prechat, .job-detail__button, a[href*='chat']"
      : ".btn-startchat, .op-btn-chat");
  const CHAT_INPUT = IS_ZHAOPIN
    ? "textarea, .chat-input, [contenteditable='true']"
    : "div.chat-input[contenteditable='true'], .chat-input[contenteditable='true'], #chat-input[contenteditable='true'], .dialog-wrap [contenteditable='true'], .dialog-container [contenteditable='true'], .dialog-wrap textarea, .dialog-container textarea, textarea[placeholder*='问题']";
  const MESSAGE = ".message-item, .chat-message";

  const state = { job: null, greeting: "", auto: null, match: null };
  // autoPlan/autoSendCurrent 内部有同名局部 state（存储里的计划对象），
  // 桥的判定必须放这个模块级变量，否则被遮蔽后闸门拿到 undefined 就等于不拦。
  let lastMatch = null;
  let panelEl = null;
  let statusEl = null;
  let jobEl = null;
  let greetingEl = null;
  let logEl = null;

  /**
   * 等待指定毫秒数。
   * @param {number} ms 等待毫秒数。
  */
  const sleep = (ms) => new Promise(/**
    * 定义异步任务并由 Promise 通知完成。
    * @param {Function} resolve Promise 成功回调。
    */ (resolve) => setTimeout(resolve, ms));
  /**
   * 安全读取元素文本并压缩空白。
   * @param {Element} el 目标 DOM 元素。
  */
  const text = (el) => (el ? el.textContent.replace(/\s+/g, " ").trim() : "");
  /**
   * 在指定根节点中查询第一个匹配元素。
   * @param {string} sel CSS 选择器。
   * @param {Document|Element} [root=document] 查询根节点。
  */
  const q = (sel, root = document) => root.querySelector(sel);
  /**
   * 在指定根节点中查询全部匹配元素。
   * @param {string} sel CSS 选择器。
   * @param {Document|Element} [root=document] 查询根节点。
  */
  const qa = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  /**
   * 判断元素是否具有可见尺寸且未被样式隐藏。
   * @param {Element} el 目标 DOM 元素。
  */
  const visible = (el) => {
    if (!el) return false;
    const rect = el.getBoundingClientRect();
    const style = getComputedStyle(el);
    return rect.width > 0 && rect.height > 0 && style.display !== "none" && style.visibility !== "hidden";
  };

  /**
   * 创建并初始化扩展控制面板。
  */
  function ensurePanel() {
    if (panelEl && document.documentElement.contains(panelEl)) return;
    panelEl = document.createElement("div");
    panelEl.id = "jobbot-panel";
    panelEl.innerHTML = `
      <div class="jb-head"><span>jobbot</span><span class="jb-status" id="jb-status">待命</span></div>
      <div class="jb-body">
        <div class="jb-job" id="jb-job"></div>
        <textarea id="jb-greeting" placeholder="AI 招呼语"></textarea>
        <div class="jb-actions">
          <button id="jb-scan">扫描本页</button>
          <button id="jb-ai">生成招呼语</button>
          <button id="jb-send">发送</button>
          <button class="secondary" id="jb-export">导出结果</button>
          <button class="secondary" id="jb-html">导出HTML</button>
        </div>
        <div class="jb-log" id="jb-log"></div>
      </div>`;
    document.documentElement.appendChild(panelEl);
    statusEl = q("#jb-status", panelEl);
    jobEl = q("#jb-job", panelEl);
    greetingEl = q("#jb-greeting", panelEl);
    logEl = q("#jb-log", panelEl);

    q("#jb-scan", panelEl).addEventListener("click", /**
      * 处理 click 事件。
      */ () => {
      const cards = qa(CARD);
      setStatus(`找到 ${cards.length} 个职位卡`);
      if (cards.length) {
        state.job = extractJob(cards[0]);
        setJob(state.job);
      }
    });
    q("#jb-ai", panelEl).addEventListener("click", /**
      * 处理 click 事件。
      */ async () => {
      if (!state.job) {
        setStatus("请先扫描职位");
        return;
      }
      await makeGreeting(state.job);
    });
    q("#jb-send", panelEl).addEventListener("click", /**
      * 处理 click 事件。
      */ async () => {
      if (!state.job || !state.greeting) {
        setStatus("缺少职位或招呼语");
        return;
      }
      state.auto = "manual";
      await openChat(state.job, state.greeting, "manual");
    });
    q("#jb-export", panelEl).addEventListener("click", exportState);
    q("#jb-html", panelEl).addEventListener("click", downloadHtml);
  }

  /**
   * 更新面板状态文本并写入控制台。
   * @param {string} message 状态或日志文本。
  */
  function setStatus(message) {
    ensurePanel();
    statusEl.textContent = message;
    console.log("[jobbot]", message);
  }

  /**
   * 向面板日志区追加一条带时间的记录。
   * @param {string} message 状态或日志文本。
  */
  function log(message) {
    ensurePanel();
    logEl.textContent += `${new Date().toLocaleTimeString()} ${message}\n`;
    logEl.scrollTop = logEl.scrollHeight;
  }

  /**
   * 更新面板中的当前岗位摘要。
   * @param {object} job 岗位信息。
  */
  function setJob(job) {
    ensurePanel();
    jobEl.textContent = job ? `${job.title} · ${job.company} · ${job.salary}` : "";
  }

  /**
   * 更新面板中的招呼语输入框。
   * @param {string} greeting 招呼语文本。
  */
  function setGreeting(greeting) {
    ensurePanel();
    greetingEl.value = greeting || "";
  }

  /**
   * 从智联职位卡片提取标准化岗位信息。
   * @param {Element} card 职位卡片元素。
  */
  function zhaopinJobFromCard(card) {
    let data = null;
    try {
      data = JSON.parse(card.getAttribute("data-jobbot-job") || "null");
    } catch (_) {}
    if (!data) data = card.__vue__ && card.__vue__.job;
    if (data) {
      const base = (data.jobDetailData && data.jobDetailData.position && data.jobDetailData.position.base) || {};
      const desc = (data.jobDetailData && data.jobDetailData.position && data.jobDetailData.position.desc) || {};
      const id = String(data.id || data.jobId || base.positionNumber || "");
      let address = data.area || data.workCity || "";
      try {
        address = JSON.parse(data.cardCustomJson || "{}").address || address;
      } catch (_) {}
      return {
        id,
        platform: PLATFORM,
        url: data.url || data.positionURL || data.positionUrl || (id ? `https://www.zhaopin.com/jobdetail/${id}.htm` : ""),
        title: data.title || data.name || base.positionName || "",
        company: data.company || data.companyName || "",
        salary: data.salary || data.salaryReal || data.salary60 || base.salary || "",
        salaryRaw: data.salary || data.salaryReal || data.salary60 || base.salary || "",
        searchCity: planCity,
        area: address,
        tags: Array.from(new Set(data.tags || [...(data.jobSkillTags || []), ...(desc.labels || [])])),
        description: data.description || desc.description || data.jobDescription || "",
        alreadyChat: Boolean(data.alreadyChat ?? data.hasAppliedPosition),
      };
    }
    const title = text(q(".job-card__title-clamp, .job-name", card));
    const id = "";
    return {
      id,
      platform: PLATFORM,
      url: "",
      title,
      company: text(q(".job-card__company-name, .company-name", card)),
      salary: text(q(".job-card__salary, .job-salary", card)),
      salaryRaw: text(q(".job-card__salary, .job-salary", card)),
      searchCity: planCity,
      area: text(q(".job-card__location, .job-area", card)),
      tags: qa(".job-card__skill-tag, .job-tag", card).map(text).filter(Boolean),
      description: "",
      alreadyChat: card.innerText.includes("已沟通"),
    };
  }

  /**
   * 从 51job 职位卡片提取标准化岗位信息。
   * @param {Element} card 职位卡片元素。
  */
  function job51JobFromCard(card) {
    let data = {};
    try {
      data = JSON.parse(q("[sensorsdata]", card).getAttribute("sensorsdata") || "{}");
    } catch (_) {}
    const id = String(data.jobId || "");
    const area = text(q(".area", card));
    const city = area.split("·")[0].split(" ")[0];
    const slugs = {大连: "dalian", 北京: "beijing", 上海: "shanghai", 广州: "guangzhou", 深圳: "shenzhen", 杭州: "hangzhou", 苏州: "suzhou", 南京: "nanjing", 厦门: "xiamen", 珠海: "zhuhai"};
    return {
      id,
      platform: PLATFORM,
      url: id ? `https://jobs.51job.com/${slugs[city] || "all"}/${id}.html` : "",
      title: text(q(".jname", card)),
      company: text(q(".cname", card)),
      salary: text(q(".sal", card)),
      salaryRaw: text(q(".sal", card)),
      searchCity: planCity,
      area,
      tags: qa(".tags .tag", card).map(text).filter(Boolean),
      description: "",
      alreadyChat: card.innerText.includes("已申请"),
      sensors: data,
    };
  }

  /**
   * 按当前平台从职位卡片提取岗位信息。
   * @param {Element} card 职位卡片元素。
  */
  function extractJob(card) {
    if (IS_51JOB) return job51JobFromCard(card);
    if (IS_ZHAOPIN) return zhaopinJobFromCard(card);
    const link = card.querySelector('a.job-name, a[href*="/job_detail/"]');
    const href = link ? new URL(link.getAttribute("href"), location.href).href : "";
    const match = href.match(/\/job_detail\/([^/?#]+)\.html/);
    const cardTags = qa(".tag-list li", card).map(text).filter(Boolean);
    const detailTags = qa(".job-label-list li").map(text).filter(Boolean);
    const tags = Array.from(new Set([...cardTags, ...detailTags]));
    const detailBody = q(".job-detail-body");
    const detailText = detailBody ? detailBody.innerText.replace(/\s+/g, " ").trim() : "";
    const cardText = text(card);
    const salaryCipher = text(q(".job-salary", card));
    return {
      id: match ? match[1] : "",
      platform: PLATFORM,
      url: href,
      title: text(q(".job-name", card)),
      company: text(q(".boss-name", card)) || text(q(".company-name", card)),
      salary: decodeSalary(salaryCipher),
      salaryRaw: salaryCipher,
      searchCity: planCity,
      area: text(q(".company-location", card)),
      tags,
      description: stripUiChrome(detailText).slice(0, 2000),
      alreadyChat: cardText.includes("已沟通") || cardText.includes("继续沟通"),
    };
  }

  /**
   * 选择当前页面中可用于处理的可见职位卡片。
  */
  function pickCard() {
    const cards = qa(CARD).filter(visible);
    if (!cards.length) return null;
    const params = new URLSearchParams(location.hash.replace(/^#/, ""));
    const index = params.get("jobbot_card");
    if (index !== null && cards[Number(index)]) return cards[Number(index)];
    return cards.find(/**
      * 按条件筛选或检查集合元素。
      * @param {Element} card 职位卡片元素。
      */ (card) => !card.innerText.includes("在校/应届")) || cards[0];
  }

  /**
   * 查找当前岗位的沟通或投递按钮并识别已申请状态。
  */
  function findChatButton() {
    if (IS_51JOB) {
      if (location.hostname === "jobs.51job.com") {
        const button = q(".apply-btn-new");
        if (!button || !visible(button)) return null;
        const label = text(button);
        return { el: button, label, already: label.includes("已申请") || button.disabled };
      }
      const jobId = String(state.job && state.job.id || "");
      const card = qa(CARD).find(/**
        * 按条件筛选或检查集合元素。
        * @param {object} item 搜索或记录条目。
        */ (item) => {
        try {
          return String(JSON.parse(q("[sensorsdata]", item).getAttribute("sensorsdata") || "{}").jobId || "") === jobId;
        } catch (_) {
          return false;
        }
      });
      const button = card && q(".btn.apply", card);
      if (!button || !visible(button)) return null;
      const label = text(button);
      return { el: button, label, already: label.includes("已申请") || button.disabled };
    }
    const scope = IS_ZHAOPIN ? document : q(".job-detail-op") || document;
    const candidates = qa(CHAT_BTN, scope).filter(visible);
    for (const el of candidates) {
      const label = text(el);
      if (label.includes("继续沟通")) return { el, label, already: true };
      if (label.includes("立即沟通") || label.includes("先聊聊")) return { el, label, already: false };
    }
    for (const el of qa("a,button", scope)) {
      if (!visible(el)) continue;
      const label = text(el);
      if (label.includes("继续沟通")) return { el, label, already: true };
      if (label.includes("立即沟通") || label.includes("先聊聊")) return { el, label, already: false };
    }
    return null;
  }

  // BEGIN zhaopinChatActivation
  /**
   * 向元素发送完整的指针与鼠标激活事件序列。
   * @param {Element} el 目标 DOM 元素。
  */
  function zhaopinChatActivation(el) {
    for (const type of ["pointerover", "pointerenter", "pointerdown", "mousedown", "pointerup", "mouseup", "click"]) {
      el.dispatchEvent(new MouseEvent(type, {
        bubbles: true,
        cancelable: true,
        view: window,
        button: 0,
        buttons: type === "pointerdown" || type === "mousedown" ? 1 : 0,
      }));
    }
  }
  // END zhaopinChatActivation

  /**
   * 通过智联官方页面事件打开职位会话并等待结果。
   * @param {string} jobId 岗位编号。
  */
  async function zhaopinOpenChat(jobId) {
    return new Promise(/**
      * 定义异步任务并由 Promise 通知完成。
      * @param {Function} resolve Promise 成功回调。
      */ (resolve) => {
      const requestId = `prechat-${Date.now()}-${Math.random().toString(36).slice(2)}`;
      const resultEvent = "jobbot:zhaopin-prechat-result";
      /**
       * 移除智联会话结果事件监听器。
      */
      const cleanup = () => window.removeEventListener(resultEvent, onResult);
      /**
       * 执行对应的回调处理。
       * @param {Event} event 触发的事件对象。
      */
      const onResult = (event) => {
        if (!event.detail || event.detail.requestId !== requestId) return;
        cleanup();
        resolve(event.detail);
      };
      window.addEventListener(resultEvent, onResult);
      window.dispatchEvent(new CustomEvent("jobbot:zhaopin-prechat", {
        detail: { requestId, jobId: String(jobId) },
      }));
      setTimeout(/**
        * 在定时器到期后执行回调。
        */ () => {
        cleanup();
        resolve({ ok: false, error: "职位页未响应会话事件" });
      }, 3000);
    });
  }

  /**
   * 按平台激活沟通按钮，智联失败时回退到指针事件。
   * @param {*} button button 参数。
   * @param {object} job 岗位信息。
  */
  async function activateChatButton(button, job) {
    if (IS_ZHAOPIN) {
      const opened = await zhaopinOpenChat(job.id);
      if (!opened.ok) {
        log(`官方会话事件未成功：${opened.error}，回退指针序列`);
        zhaopinChatActivation(button.el);
      }
    } else {
      button.el.click();
    }
  }

  /**
   * 发起离屏 AI 请求并轮询存储中的完成结果。
   * @param {string} type AI 请求类型。
   * @param {object} job 岗位信息。
  */
  async function requestAiResult(type, job) {
    await chrome.storage.local.set({ jobbotAiTransport: "offscreen" });
    const storedPort = await chrome.storage.local.get("jobbotBridgePort");
    const port = Number(storedPort.jobbotBridgePort) || 8765;
    const requestId = `${type}-${Date.now()}-${Math.random().toString(36).slice(2)}`;
    const ack = await chrome.runtime.sendMessage({
      type,
      job,
      requestId,
      port,
    });
    if (!ack || ack.started !== true) return ack;
    const key = `jobbotAiResult:${requestId}`;
    const deadline = Date.now() + 3600000;
    while (Date.now() < deadline) {
      const stored = await chrome.storage.local.get(key);
      if (stored[key] && stored[key].done) {
        const result = stored[key];
        await chrome.storage.local.remove(key);
        return result;
      }
      await sleep(1000);
    }
    return { ok: false, error: "AI 请求轮询超时" };
  }

  /**
   * 请求本地 AI 生成岗位招呼语。
   * @param {object} job 岗位信息。
  */
  async function requestGreeting(job) {
    return await requestAiResult("ai_greeting", job);
  }

  /**
   * 请求后台对岗位执行规则评分。
   * @param {object} job 岗位信息。
  */
  async function requestScore(job) {
    let timer = null;
    try {
      return await Promise.race([
        chrome.runtime.sendMessage({ type: "score_job", job }),
        new Promise((resolve, reject) => {
          timer = setTimeout(() => reject(new Error("发送前评分请求超时（30 秒）")), 30000);
        }),
      ]);
    } finally {
      if (timer !== null) clearTimeout(timer);
    }
  }

  /**
   * 请求本地 AI 对岗位进行精排。
   * @param {object} job 岗位信息。
  */
  async function requestAiScore(job) {
    return await requestAiResult("ai_score", job);
  }

  /**
   * 执行规则评分并更新当前匹配状态。
   * @param {object} job 岗位信息。
  */
  async function scoreCandidate(job) {
    const result = await requestScore(job);
    if (!result || result.ok === false) {
      const error = result ? result.error || "评分失败" : "无响应";
      log(`评分失败：${error}`);
      return { score: null, minScore: null, passed: null, risks: [], error, aiApplied: false };
    }
    const score = typeof result.score === "number" ? result.score : null;
    const minScore = typeof result.min_score === "number" ? result.min_score : null;
    const match = {
      score,
      minScore,
      passed: typeof result.passed === "boolean" ? result.passed : null,
      risks: result.risks || [],
      source: "rule",
      ruleScore: score,
      aiApplied: false,
      aiError: "",
      // 台账去重（桥查 `applications` 的 sent 全集）：比扩展自己那份发送历史更全
      duplicate: result.duplicate === true,
      duplicateReason: result.duplicate_reason || "",
      // 拦下的种类（硬拦／对表）由桥说，别让它到面板里统一变成「分数不够」
      skipped: result.skipped === true,
      reasons: result.reasons || [],
    };
    state.match = match;
    lastMatch = match;
    log(`规则分：${score ?? "-"}/${minScore ?? "-"} ${match.passed ? "通过" : "拦下"}`);
    if (match.risks.length) log(`风险 ${match.risks.length} 条：${match.risks.join("；")}`);
    return match;
  }

  /**
   * 执行 AI 精排并合并规则评分结果。
   * @param {object} job 岗位信息。
   * @param {object} ruleMatch 规则评分结果。
  */
  async function aiScoreCandidate(job, ruleMatch) {
    setStatus(`AI 精排中：${job.title}（本地模型约 3–8 分钟）…`);
    log(`AI 精排：${job.title} / ${job.company}`);
    const result = await requestAiScore(job);
    if (!result || result.ok === false || result.ai_applied !== true) {
      const why = result
        ? result.ai_error || result.error || "AI 精排未返回有效结果"
        : "无响应";
      setStatus(`AI 精排失败：${why}`);
      log(`AI 精排失败：${why}（规则分 ${ruleMatch.score} 不兜底，停止本轮）`);
      throw new Error(`AI 精排失败：${why}`);
    }
    const score = typeof result.score === "number" ? result.score : ruleMatch.score;
    const minScore = typeof result.min_score === "number" ? result.min_score : ruleMatch.minScore;
    const match = {
      score,
      minScore,
      passed: typeof result.passed === "boolean" ? result.passed : null,
      risks: result.risks || [],
      reasons: result.reasons || [],
      source: "ai",
      ruleScore: typeof result.rule_score === "number" ? result.rule_score : ruleMatch.score,
      aiFit: typeof result.ai_fit === "number" ? result.ai_fit : null,
      aiApplied: true,
      aiError: "",
    };
    state.match = match;
    lastMatch = match;
    log(
      `AI 精排完成：fit=${match.aiFit ?? "-"}，规则 ${match.ruleScore} → 合并 ${score}/${minScore} ${
        match.passed ? "通过" : "拦下"
      }`
    );
    if (match.risks.length) log(`精排风险 ${match.risks.length} 条：${match.risks.join("；")}`);
    return match;
  }

  /**
   * 生成通过 AI 与规则校验的招呼语并更新面板。
   * @param {object} job 岗位信息。
  */
  async function makeGreeting(job) {
    setStatus("AI 生成中（本地模型约 2-3 分钟）…");
    log(`AI: ${job.title} / ${job.company}`);
    lastMatch = null;
    const result = await requestGreeting(job);
    if (!result || !result.greeting) {
      const error = result ? result.error || "桥没给正文" : "无响应";
      setStatus(`AI 失败：${error}`);
      log(`AI 失败：${error}`);
      return null;
    }
    if ((result.source || "template") !== "ai") {
      // B 档（11-17 用户选）：桥已在内部带原因重问过一次；仍是模板就**不发送**，让该候选落到 skipped。
      setStatus("仅模板（B 档不发送）");
      log(`仅模板不发送：${result.reject_reason || result.error || "回退模板"}`);
      return null;
    }
    const greeting = result.greeting.replace(/\s+/g, " ").trim();
    state.greeting = greeting;
    setGreeting(greeting);
    const score = typeof result.score === "number" ? result.score : null;
    // 桥没给 passed 字段（旧版桥）时记 null：自动发送只认 passed === true，缺判定一律不发
    state.match = {
      score,
      minScore: typeof result.minScore === "number" ? result.minScore : null,
      passed: typeof result.passed === "boolean" ? result.passed : null,
      risks: result.risks || [],
      source: result.source || "template",
    };
    lastMatch = state.match;
    setStatus(`AI 完成（${Math.round((result.elapsed || 0) / 1000)}s，${result.source || "ai"}，${score ?? "-"} 分）`);
    log(`招呼语：${greeting}`);
    const risks = result.risks || [];
    if (risks.length) log(`风险 ${risks.length} 条：${risks.join("；")}`);
    if (state.match.passed === false) log(`规则分 ${score} 低于阈值 ${state.match.minScore}，自动发送会跳过`);
    return greeting;
  }

  /**
   * 校验发送条件、打开会话并尝试发送招呼语。
   * @param {object} job 岗位信息。
   * @param {string} greeting 招呼语文本。
   * @param {string} auto 发送模式。
  */
  async function openChat(job, greeting, auto) {
    if (auto !== "manual" && !(state.match && state.match.passed === true)) {
      const score = state.match ? state.match.score : "无";
      setStatus(`已拦下（不发送）：没有「通过」判定（规则分 ${score}）`);
      log(`拦下原因：${(state.match && state.match.risks ? state.match.risks : []).join("；") || "无风险条目"}`);
      await finish("skipped", `自动发送只放行 passed=true 的岗位（规则分 ${score}）`);
      return false;
    }
    if (!job.id) {
      setStatus("缺少 job id");
      return false;
    }
    const button = findChatButton();
    if (!button) {
      setStatus("未找到「立即沟通」按钮");
      log("未找到沟通按钮，可能页面未选中职位或已沟通");
      return false;
    }
    if (button.already) {
      setStatus("该职位已沟通，跳过");
      return false;
    }
    await chrome.storage.local.set({
      pendingChat: {
        job,
        greeting,
        auto,
        created: Date.now(),
        status: "opened",
      },
    });
    setStatus("打开聊天页…");
    await activateChatButton(button, job);
    await sleep(3000);
    if (await sendHere(greeting)) {
      await finish("sent", "");
      return true;
    }
    setStatus("已打开聊天页，等待发送");
    return false;
  }

  let 最后上限 = null;

  /**
   * 记录聊天输入框的字数上限探测数据。
   * @param {Element} input 聊天输入框元素。
   * @param {string} greeting 招呼语文本。
  */
  async function recordInputLimit(input, greeting) {
    // 第 55 号未查的那一格：BOSS 那个框到底允许多少字。以前只有桥侧 120／扩展侧 160 两枚自设的数，
    // 平台自己的上限从没量过 ⇒ "把配置调大能不能写更长"这个问题只能靠猜。
    // contenteditable 的框没有 maxLength 语义（属性/都是 -1/null），所以同时记"写前/写后"两字数：
    // 若平台自己截，写后字数会小于写前字数——那才是真上限的证据。
    // `input_limit_probed` 这枚键只有这一版（0.5.25）才会写：它没出现＝载入的还是旧扩展，不是"没出错"。
    let 写后 = null;
    try { 写后 = (text(input) || "").length; } catch (e) { 写后 = null; }
    const 读数 = {
      input_limit_probed: true,
      extVersion: EXT_VERSION,
      tag: (input.tagName || "").toLowerCase(),
      editable: !!input.isContentEditable,
      attr: input.getAttribute("maxlength"),
      prop: (typeof input.maxLength === "number") ? input.maxLength : null,
      写前字数: (greeting || "").length,
      写后字数: 写后,
      job_id: (location.href.match(/job_detail\/([^#?.]+)/) || [])[1] || "",
      time: new Date().toISOString(),
    };
    try {
      const 存 = await chrome.storage.local.get({ jobbotInputLimit: { 次数: 0, 形状: {} } });
      const 累 = 存.jobbotInputLimit || { 次数: 0, 形状: {} };
      累.次数 = (累.次数 || 0) + 1;
      const 键 = JSON.stringify([读数.tag, 读数.editable, 读数.attr, 读数.prop, 读数.写后字数]);
      累.形状[键] = (累.形状[键] || 0) + 1;
      累.最近 = 读数;
      await chrome.storage.local.set({ jobbotInputLimit: 累 });
    } catch (e) {
      // 这里的 log 只写面板 DOM（不落盘），所以这条失败在磁盘上是看不见的——
      // 正因如此下面还写了第二个落点（发送记录里带 input_limit），两个都不出现才能断定"这段没被执行"。
      最后上限 = 读数;
      return 读数;
    }
    最后上限 = 读数;
    log(`输入框上限 ${JSON.stringify(读数)}`);
    return 读数;
  }

  /**
   * 兼容可编辑元素和普通输入框填写招呼语。
   * @param {Element} input 聊天输入框元素。
   * @param {string} greeting 招呼语文本。
  */
  function fillInput(input, greeting) {
    input.focus();
    if (input.isContentEditable) {
      input.textContent = "";
      document.execCommand("selectAll", false, null);
      const inserted = document.execCommand("insertText", false, greeting);
      if (!inserted || !text(input)) input.innerText = greeting;
    } else {
      const proto = input instanceof HTMLTextAreaElement
        ? HTMLTextAreaElement.prototype
        : HTMLInputElement.prototype;
      const setter = Object.getOwnPropertyDescriptor(proto, "value")?.set;
      if (setter) setter.call(input, greeting);
      else input.value = greeting;
    }
    input.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "insertText", data: greeting }));
    input.dispatchEvent(new Event("change", { bubbles: true }));
  }

  // BEGIN zhaopinChatInputSelector
  /**
   * 返回当前平台聊天输入框的选择器。
  */
  function chatInputSelector() {
    return IS_ZHAOPIN ? ".im-sender__input" : CHAT_INPUT;
  }
  // END zhaopinChatInputSelector

  /**
   * 在当前聊天页填写并发送招呼语，随后确认消息气泡。
   * @param {string} greeting 招呼语文本。
  */
  async function sendHere(greeting) {
    if (!greeting) {
      setStatus("招呼语为空，拒绝发送");
      return false;
    }
    const input = await waitFor(chatInputSelector(), 15000);
    if (!input) {
      setStatus("未找到聊天输入框");
      return false;
    }
    if (IS_ZHAOPIN && !(await waitFor(".im-sender__send-btn", 15000))) {
      setStatus("未找到智联发送按钮");
      return false;
    }
    setStatus("填写招呼语…");
    fillInput(input, greeting);
    await sleep(700);
    // 第 55 号未查的那格：等 700ms 之后再量"写后字数"，平台若自己截，这个数才会小于写前字数
    try {
      await recordInputLimit(input, greeting);
    } catch (e) {
      // 量不到不许把发送流程带崩：这枚读数是附带信息，不是发送的前提
      最后上限 = { probe_error: String(e) };
    }
    let sentByButton = false;
    const modal = qa(".dialog-wrap, .dialog-container").find(visible);
    if (modal) {
      for (let i = 0; i < 10; i += 1) {
        const button = Array.from(modal.querySelectorAll("button")).find(
  /**
   * 按条件筛选或检查集合元素。
   * @param {Element} el 目标 DOM 元素。
   */ (el) => visible(el) && text(el).includes("发送") && !el.disabled
   );
   if (button) {
   button.click();
   sentByButton = true;
   break;
   }
   await sleep(300);
   }
   }
   if (!sentByButton && IS_ZHAOPIN) {
   const sendButton = qa(".send-button, button.send, .im-sender__send-btn").find(
   /**
    * 按条件筛选或检查集合元素。
    * @param {Element} el 目标 DOM 元素。
    */ (el) => visible(el)
    );
    if (sendButton) {
    for (let i = 0; i < 20 && sendButton.disabled; i += 1) await sleep(250);
    }
    if (sendButton && !sendButton.disabled) {
    sendButton.click();
    sentByButton = true;
    }
    }
    if (!sentByButton) {
    for (const type of ["keydown", "keypress", "keyup"]) {
    input.dispatchEvent(
    new KeyboardEvent(type, {
    key: "Enter",
    code: "Enter",
    keyCode: 13,
    which: 13,
    bubbles: true,
    cancelable: true,
    })
    );
    }
    }
    const ok = await waitForMessage(greeting, IS_ZHAOPIN ? 60000 : 20000);
    setStatus(ok ? "已发送并确认气泡" : "发送后未确认到气泡");
    log(ok ? "消息气泡已出现" : "未确认到消息气泡");
    return ok;
    }

    /**
     * 轮询等待指定选择器出现可见元素。
     * @param {string} selector CSS 选择器。
     * @param {number} timeout 超时毫秒数。
  */
  async function waitFor(selector, timeout) {
    const deadline = Date.now() + timeout;
    while (Date.now() < deadline) {
      const el = qa(selector).find(visible);
      if (el) return el;
      await sleep(500);
    }
    return null;
  }

  // BEGIN zhaopinSendConfirmation
  /**
   * 检查智联聊天页是否出现指定招呼语。
   * @param {string} greeting 招呼语文本。
  */
  function zhaopinSendConfirmed(greeting) {
    const wanted = greeting.replace(/\s+/g, "");
    if (!wanted) return false;
    return qa(
      ".im-message__bubble--me .im-msg-text, .im-message__bubble--me, .im-session-item__preview-text"
    ).some(/**
      * 按条件筛选或检查集合元素。
      * @param {Element} el 目标 DOM 元素。
      */ (el) => text(el).replace(/\s+/g, "").includes(wanted));
  }
  // END zhaopinSendConfirmation

  /**
   * 轮询等待聊天消息确认，超时返回失败。
   * @param {string} greeting 招呼语文本。
   * @param {number} timeout 超时毫秒数。
  */
  async function waitForMessage(greeting, timeout) {
    const snippet = greeting.slice(0, 12);
    const deadline = Date.now() + timeout;
    while (Date.now() < deadline) {
      if (IS_ZHAOPIN) {
        if (zhaopinSendConfirmed(greeting)) return true;
      } else if (qa(MESSAGE).some(/**
        * 按条件筛选或检查集合元素。
        * @param {Element} el 目标 DOM 元素。
        */ (el) => text(el).includes(snippet))) {
        return true;
      }
      await sleep(500);
    }
    return false;
  }

  /**
   * 保存单次处理结果、更新台账并导出结果文件。
   * @param {string} status 处理状态。
   * @param {Error} error 捕获到的错误对象。
  */
  async function finish(status, error) {
    const result = {
      job: state.job,
      greeting: state.greeting,
      status,
      error,
      mode: state.auto,
      time: new Date().toISOString(),
    };
    const stored = await chrome.storage.local.get({ jobbot_results: [] });
    stored.jobbot_results.push(result);
    await chrome.storage.local.set({ jobbot_results: stored.jobbot_results });
    if (status === "sent" && state.job) {
      await addSentHistory(state.job);
      await notifyLedger(state.job, "extension:chat", { greeting: state.greeting || "" });
    }
    await chrome.storage.local.remove("pendingChat");
    await chrome.storage.local.remove("pendingGreeting");
    await chrome.runtime.sendMessage({
      type: "download",
      filename: "jobbot-extension-result.json",
      content: JSON.stringify(result, null, 2),
    });
    setStatus(status === "sent" ? "已发送并已导出结果" : `结束：${status}`);
    log(JSON.stringify(result));
  }

  /**
   * 导出当前岗位与招呼语状态。
  */
  async function exportState() {
    const result = {
      job: state.job,
      greeting: state.greeting,
      status: "export",
      mode: state.auto,
      time: new Date().toISOString(),
    };
    await chrome.runtime.sendMessage({
      type: "download",
      filename: "jobbot-extension-result.json",
      content: JSON.stringify(result, null, 2),
    });
    setStatus("结果已导出");
  }

  /**
   * 导出当前页面的完整 HTML。
  */
  async function downloadHtml() {
    await chrome.runtime.sendMessage({
      type: "download",
      filename: `${PLATFORM}-page.html`,
      content: document.documentElement.outerHTML,
      mime: "text/html",
    });
    setStatus("HTML 已导出");
  }

  /**
   * 按公司名定位会话并发送给定或新生成的招呼语。
   * @param {object} job 岗位信息。
   * @param {string} providedGreeting 调用方提供的招呼语。
  */
  async function chatSend(job, providedGreeting) {
    ensurePanel();
    state.job = job;
    state.greeting = providedGreeting || "";
    setJob(job);
    setGreeting(state.greeting);
    setStatus("查找会话…");
    const deadline = Date.now() + 20000;
    let conversation = null;
    while (Date.now() < deadline) {
      conversation = qa(".friend-content-warp").find(/**
        * 按条件筛选或检查集合元素。
        * @param {Element} el 目标 DOM 元素。
        */ (el) => el.innerText.includes(job.company));
      if (conversation) break;
      await sleep(500);
    }
    if (!conversation) {
      setStatus(`未找到会话：${job.company}`);
      return;
    }
    const target = conversation.querySelector(".friend-content") || conversation;
    target.click();
    setStatus("打开会话…");
    await sleep(2000);

    const greeting = providedGreeting || (await makeGreeting(job));
    if (!greeting) return;
    state.greeting = greeting;
    setGreeting(greeting);
    await chrome.storage.local.set({
      pendingGreeting: { job, greeting, created: Date.now() },
    });

    const ok = await sendHere(greeting);
    await finish(ok ? "sent" : "unconfirmed", ok ? "" : "未确认到消息气泡");
  }

  /**
   * 从 URL 片段解析聊天页岗位信息。
  */
  function jobFromHash() {
    const params = new URLSearchParams(location.hash.replace(/^#/, ""));
    return {
      id: "",
      url: "",
      title: params.get("jobbot_title") || "Java后端开发工程师",
      company: params.get("jobbot_company") || "",
      salary: params.get("jobbot_salary") || "",
      area: params.get("jobbot_area") || "大连",
      tags: (params.get("jobbot_tags") || "Java,Spring").split(",").filter(Boolean),
      description: params.get("jobbot_description") || "",
      alreadyChat: true,
    };
  }

  /**
   * 选中指定公司会话并导出页面 HTML。
  */
  async function chatSelectDump() {
    const params = new URLSearchParams(location.hash.replace(/^#/, ""));
    const company = params.get("jobbot_company") || "";
    setStatus("查找会话…");
    const deadline = Date.now() + 20000;
    let conversation = null;
    while (Date.now() < deadline) {
      conversation = qa(".friend-content-warp").find(/**
        * 按条件筛选或检查集合元素。
        * @param {Element} el 目标 DOM 元素。
        */ (el) => el.innerText.includes(company));
      if (conversation) break;
      await sleep(500);
    }
    if (!conversation) {
      setStatus(`未找到会话：${company}`);
      return;
    }
    const target = conversation.querySelector(".friend-content") || conversation;
    target.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, view: window }));
    setStatus("已选中会话，导出 HTML…");
    await sleep(3000);
    await downloadHtml();
  }

  /**
   * 从存储中读取待重发招呼语并重新发送。
  */
  async function chatResend() {
    const { pendingGreeting } = await chrome.storage.local.get("pendingGreeting");
    if (!pendingGreeting || !pendingGreeting.job || !pendingGreeting.greeting) {
      setStatus("没有待重发的招呼语");
      return;
    }
    await chatSend(pendingGreeting.job, pendingGreeting.greeting);
  }

  /**
   * 探测聊天页输入元素并导出诊断数据。
  */
  async function chatInputProbe() {
    const params = new URLSearchParams(location.hash.replace(/^#/, ""));
    const company = params.get("jobbot_company") || "";
    const deadline = Date.now() + 20000;
    let conversation = null;
    while (Date.now() < deadline) {
      conversation = qa(".friend-content-warp").find(/**
        * 按条件筛选或检查集合元素。
        * @param {Element} el 目标 DOM 元素。
        */ (el) => el.innerText.includes(company));
      if (conversation) break;
      await sleep(500);
    }
    if (!conversation) {
      setStatus(`未找到会话：${company}`);
      return;
    }
    const target = conversation.querySelector(".friend-content") || conversation;
    target.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, view: window }));
    await sleep(2500);
    const selectors = [
      "textarea",
      '[contenteditable="true"]',
      ".input",
      ".input-box",
      ".input-wrap",
      ".input-wrap-textarea",
    ];
    const rows = [];
    for (const selector of selectors) {
      for (const el of qa(selector)) {
        const rect = el.getBoundingClientRect();
        const style = getComputedStyle(el);
        rows.push({
          selector,
          tag: el.tagName,
          cls: el.className,
          rect: { x: rect.x, y: rect.y, w: rect.width, h: rect.height },
          display: style.display,
          visibility: style.visibility,
          opacity: style.opacity,
          text: (el.value || el.innerText || "").slice(0, 80),
          outer: el.outerHTML.slice(0, 300),
        });
      }
    }
    await chrome.runtime.sendMessage({
      type: "download",
      filename: "jobbot-input-probe.json",
      content: JSON.stringify(rows, null, 2),
    });
    setStatus(`输入探针：${rows.length} 个元素，已导出`);
  }

  const AUTO_KEY = "jobbotAutoState";
  const AUTO_SEND_KEY = "jobbotAutoSendState";
  const PREVIEW_KEY = "jobbotPreviewState";
  const HISTORY_KEY = "jobbotSentHistory";
  let autoRunning = false;

  /**
   * 规范化文本以用于公司和职位去重比较。
   * @param {*} value 待处理值。
  */
  function normText(value) {
    return String(value || "").replace(/\s+/g, "").toLowerCase();
  }

  /**
   * 判断两个岗位的公司与职位是否相同。
   * @param {*} a 第一个比较对象。
   * @param {*} b 第二个比较对象。
  */
  function sameCompanyTitle(a, b) {
    return (
      normText(a && a.company) === normText(b && b.company) &&
      normText(a && a.title) === normText(b && b.title)
    );
  }



  /**
   * 向本地桥接补记发送台账，失败时仅记录日志。
   * @param {object} job 岗位信息。
   * @param {string} evidence 发送证据来源。
   * @param {object} extra 附加跟踪信息。
  */
  async function notifyLedger(job, evidence, extra) {
    // 补账（乙）：消息已经在 BOSS 发出去了，才把这条写进桥的台账 `applications.sent`，
    // 让「去重以台账为准」当场看得见，不必等人工跑一次 extension-import。
    // 任何失败只记一行日志：绝不能因为补账失败去重发、也不改发送结果。
    try {
      const res = await chrome.runtime.sendMessage({
        type: "mark_sent",
        body: { job, evidence: evidence || "extension", ...(extra || {}) },
      });
      if (!res || res.ok !== true) {
        log(`台账补账未成：${(res && res.error) || "桥没有回应"}`);
      } else {
        log(`台账补账 ok：${res.company || ""}/${res.title || ""}｜台账现有 ${res.ledger_rows} 行`);
      }
      return res;
    } catch (error) {
      log(`台账补账异常：${String(error).slice(0, 70)}`);
      return { ok: false, error: String(error) };
    }
  }

  /**
   * 将已发送岗位写入本地历史并限制保留数量。
   * @param {object} job 岗位信息。
  */
  async function addSentHistory(job) {
    if (!job || !job.id) return;
    const stored = await chrome.storage.local.get({ [HISTORY_KEY]: [] });
    const history = stored[HISTORY_KEY];
    if (!history.some(/**
      * 按条件筛选或检查集合元素。
      * @param {object} item 搜索或记录条目。
      */ (item) => item.job && sameCompanyTitle(item.job, job))) {
      history.push({ job, time: new Date().toISOString(), status: "sent" });
    }
    await chrome.storage.local.set({ [HISTORY_KEY]: history.slice(-500) });
  }

  /**
   * 将逗号分隔字符串解析为去空白的列表。
   * @param {*} value 待处理值。
  */
  function parseList(value) {
    return (value || "")
      .split(",")
      .map(/**
        * 将集合元素转换为所需数据。
        * @param {*} s s 参数。
        */ (s) => s.trim())
      .filter(Boolean);
  }

  /**
   * 将城市配置解析为编码与名称对象。
   * @param {*} value 待处理值。
  */
  function parseCities(value) {
    return parseList(value).map(/**
      * 将集合元素转换为所需数据。
      * @param {object} item 搜索或记录条目。
      */ (item) => {
      const parts = item.split(":");
      if (parts.length === 1) return { code: parts[0], name: parts[0] };
      return { code: parts[0], name: parts.slice(1).join(":") };
    });
  }

  /**
   * 按关键词与城市生成搜索队列。
   * @param {object[]} cities 城市配置列表。
   * @param {string[]} keywords 搜索关键词列表。
  */
  function buildQueue(cities, keywords) {
    const queue = [];
    for (const keyword of keywords) {
      for (const city of cities) queue.push({ keyword, city });
    }
    return queue;
  }

  /**
   * 按当前平台生成带自动计划参数的搜索 URL。
   * @param {object} item 搜索或记录条目。
   * @param {string} runId 运行标识。
   * @param {number} [page=1] 搜索页码。
  */
  function searchUrlFor(item, runId, page = 1) {
    if (IS_51JOB) {
      return (
        `https://we.51job.com/pc/search?keyword=${encodeURIComponent(item.keyword)}` +
        `&searchType=2&jobArea=${encodeURIComponent(item.city.code)}` +
        `&metro=${encodeURIComponent(item.city.name)}&sortType=0&pageNum=${Math.max(1, page)}` +
        `#jobbot_auto=auto_plan&jobbot_run=${encodeURIComponent(runId)}`
      );
    }
    if (IS_ZHAOPIN) {
      return (
        `https://sou.zhaopin.com/?jl=${encodeURIComponent(item.city.code)}` +
        `&kw=${encodeURIComponent(item.keyword)}&p=${Math.max(1, page)}` +
        `#jobbot_auto=auto_plan&jobbot_run=${encodeURIComponent(runId)}`
      );
    }
    return (
      `https://www.zhipin.com/web/geek/job?query=${encodeURIComponent(item.keyword)}` +
      `&city=${encodeURIComponent(item.city.code)}&page=${Math.max(1, page)}` +
      `#jobbot_auto=auto_plan&jobbot_run=${encodeURIComponent(runId)}`
    );
  }


  // BOSS 用私有字体画薪资数字：DOM 里是 U+E000-F8FF 私用区码位，页面自己才认得那个字体。
  // 解码在 MAIN world 的 cipher.js 里做（隔离环境读不到页面 @font-face），这里只收结果。
  // BEGIN cipherStateBlock —— data/verify-20261104/cipher-wiring-teeth.mjs 把这段原文切回来 eval
  const CIPHER_RE = /[\uE000-\uF8FF]/;
  let cipherMap = null;
  let cipherPlain = false;
  // 自动计划当前跑到的搜索城市：评分要按候选所属城市判，不能只认配置里那一个
  let planCity = "";

  window.addEventListener("message", /**
    * 处理 message 事件。
    * @param {Event} event 触发的事件对象。
    */ (event) => {
    const data = event.data;
    if (!data || data.type !== "jobbot-cipher-map") return;
    applyCipherMessage(data);
  });

  let cipherApplied = "";

  /**
   * 接收并应用主世界发布的薪资字体解码状态。
   * @param {object} data 薪资解码消息数据。
  */
  function applyCipherMessage(data) {
    if (!data || data.type !== "jobbot-cipher-map") return;
    const signature = JSON.stringify([
      data.map ? data.map.length : 0,
      data.reason || "",
      data.family || "",
      Boolean(data.plain),
    ]);
    if (signature === cipherApplied) return;   // data-* 会被反复读到，同一结果只落一次盘
    cipherApplied = signature;
    const status = {
      at: new Date().toISOString(),
      // plain＝这一页薪资本来就是明文，没有加密集合要解：算「已了结」，不算失败。
      // 之前它报 ok:false，监视面读到一条「12 次重试仍解不出」就会去查一条不存在的解码故障。
      ok: Boolean(data.map && data.map.length) || Boolean(data.plain),
      plain: Boolean(data.plain),
      extVersion: EXT_VERSION,
      reason: data.reason || "",
      family: data.family || "",
      map: data.map || null,
    };
    // 面板日志只有人在屏幕前才看得见；状态落一份到 storage，事后能按 run 对账。
    chrome.storage.local.set({ jobbotCipherStatus: status });
    if (data.plain) {
      cipherPlain = true;
      log(`薪资已是明文，无需解码：${status.reason}`);
      return;
    }
    if (!status.ok) {
      log(`薪资字体未解出：${status.reason || "无可行解"}，薪资按未取到处理`);
      return;
    }
    cipherMap = new Map(status.map.map(/**
      * 将集合元素转换为所需数据。
      * @param {*} code code 参数。
      * @param {*} digit digit 参数。
      */ ([code, digit]) => [String.fromCodePoint(code), String(digit)]));
    log(`薪资字体已解码：${status.map.map(/**
      * 将集合元素转换为所需数据。
      * @param {*} code code 参数。
      * @param {*} digit digit 参数。
      */ ([code, digit]) => `${code.toString(16)}→${digit}`).join(" ")}`);
  }

  /**
   * 从页面数据属性读取薪资字体解码结果。
  */
  function pullCipherFromDataset() {
    // MAIN world 把结果同时写在 <html data-jobbot-cipher>，避免「先 post 后挂监听」丢掉。
    const raw = document.documentElement.dataset.jobbotCipher;
    if (!raw) return;
    try {
      applyCipherMessage(JSON.parse(raw));
    } catch (error) {
      log(`薪资字体状态读取失败：${error}`);
    }
  }

  /**
   * 在限定时间内等待薪资字体映射就绪。
   * @param {number} ms 等待毫秒数。
  */
  async function waitForCipherMap(ms) {
    const deadline = Date.now() + ms;
    while (!cipherMap && !cipherPlain && Date.now() < deadline) {
      pullCipherFromDataset();
      if (cipherMap || cipherPlain) return cipherMap;
      await new Promise(/**
        * 定义异步任务并由 Promise 通知完成。
        * @param {Function} resolve Promise 成功回调。
        */ (resolve) => setTimeout(resolve, 100));
    }
    return cipherMap;
  }

  /**
   * 使用已解出的映射还原薪资密文。
   * @param {*} value 待处理值。
  */
  function decodeSalary(value) {
    const raw = value || "";
    if (!cipherMap || !CIPHER_RE.test(raw)) return raw;
    return [...raw].map(/**
      * 将集合元素转换为所需数据。
      * @param {string} ch 需要绘制的字符。
      */ (ch) => cipherMap.get(ch) || ch).join("");
  }
  // END cipherStateBlock

  /**
   * 从职位卡片提取用于自动计划的岗位信息。
   * @param {Element} card 职位卡片元素。
  */
  function extractCardJob(card) {
    if (IS_51JOB) return job51JobFromCard(card);
    if (IS_ZHAOPIN) return zhaopinJobFromCard(card);
    const link = card.querySelector('a.job-name, a[href*="/job_detail/"]');
    const href = link ? new URL(link.getAttribute("href"), location.href).href : "";
    const match = href.match(/\/job_detail\/([^/?#]+)\.html/);
    const tags = qa(".tag-list li", card).map(text).filter(Boolean);
    const salaryCipher = text(q(".job-salary", card));
    return {
      id: match ? match[1] : "",
      platform: PLATFORM,
      url: href,
      title: text(q(".job-name", card)),
      company: text(q(".boss-name", card)) || text(q(".company-name", card)),
      salary: decodeSalary(salaryCipher),
      salaryRaw: salaryCipher,
      searchCity: planCity,
      area: text(q(".company-location", card)),
      tags,
      description: "",
      alreadyChat: card.innerText.includes("已沟通") || card.innerText.includes("继续沟通"),
    };
  }

  // BEGIN panelBelongsToJob —— 纯函数，data/verify-20261104/panel-ownership-teeth.mjs 按这对标记切回原文直接跑
  // 归属只认公司名：2026-11-04 平台实跑那份面板正文（`data/verify-20261104/live-plan-state.json`）里
  // 连本岗位自己的标题都没有出现（三条都是 `面板含标题=False`，第 1 条也 False），拿标题判定＝恒不成立；
  // 而面板底部固定写着「公司名 · HR」，公司名是唯一稳定存在的归属信号。
  /**
   * 判断详情面板正文是否属于目标岗位。
   * @param {string} panelText 详情面板正文。
   * @param {object} job 岗位信息。
  */
  function panelBelongsToJob(panelText, job) {
    const panel = String(panelText || "");
    if (panel.length < 40) return false;
    const company = String((job && job.company) || "").trim();
    if (!company) return false;
    if (panel.includes(company)) return true;
    // 卡片写全称、面板可能只写简称：剥掉常见后缀再拿词干比一次
    const stem = company.replace(
      /(股份有限公司|有限责任公司|有限公司|集团|科技|技术|信息|软件|计算机|研发基地)+/g,
      ""
    );
    return stem.length >= 3 && panel.includes(stem);
  }
  // END panelBelongsToJob

  // 自动计划扫的是卡片，卡片上没有岗位正文；BOSS 列表页点中卡片后右侧详情面板才会填出来。
  // 没有正文时技能命中只能靠标题与标签，AI 精排也是对着空 JD 打分，所以选中候选后补取一次详情面板。
  const PANEL_KEY = "jobbotPanelStatus";
  // 详情页抓取是「面板这条路走不通」时的补路，每加载一次页面最多补 3 次：
  // 多打 BOSS 请求有惊动反爬的风险，所以要限量，且结果一律过归属判定才敢用。
  let fetchAttempts = 0;
  const FETCH_MAX = 3;

  // 归属闸判了什么，写进存储好让事后能从磁盘查——今天这个缺陷就是这么抓到的：
  // 盯 `jobbotCipherStatus` 能看出字体解没解开，盯这个能看出正文是真取到了还是被闸掉了。
  /**
   * 记录详情面板归属判定与诊断计数。
   * @param {object} job 岗位信息。
   * @param {string} verdict 详情归属判定结果。
   * @param {object} diag 详情抓取诊断信息。
  */
  async function notePanelStatus(job, verdict, diag) {
    const stored = await chrome.storage.local.get(PANEL_KEY);
    const prev = stored[PANEL_KEY] || { ok: 0, foreign: 0, stale: 0, empty: 0 };
    prev[verdict] = (prev[verdict] || 0) + 1;
    prev.last = `${verdict}｜${(job.company || "").slice(0, 20)}/${(job.title || "").slice(0, 20)}`;
    if (diag) prev.diag = diag;
    prev.time = new Date().toISOString();
    prev.extVersion = EXT_VERSION;
    await chrome.storage.local.set({ [PANEL_KEY]: prev });
  }

  // BEGIN usableFetchedBody —— 纯函数，data/verify-20261104/enrich-wiring-teeth.mjs 也把它切回来源 eval
  // 抓回来的详情页正文能不能用：够长 + 归属成立。BOSS 把请求导去验证页/登录页时，
  // 这里会拒——绝不能因为「是我自己发的请求」就免检，那等于把第廿七批堵掉的路又开回来。
  /**
   * 校验抓取详情页正文的长度与岗位归属。
   * @param {string} text 待清理的详情正文。
   * @param {object} job 岗位信息。
  */
  function usableFetchedBody(text, job) {
    const body = stripUiChrome(String(text || "").replace(/\s+/g, " ").trim());
    if (body.length < 40) return { ok: false, reason: `详情页正文只有 ${body.length} 字` };
    if (!panelBelongsToJob(body, job)) return { ok: false, reason: "详情页正文里没有这条的公司名" };
    return { ok: true, body: body.slice(0, 2000) };
  }
  // END usableFetchedBody

  // BEGIN stripUiChrome —— 纯函数，data/verify-20261104/enrich-wiring-teeth.mjs 按名字切回原文直接跑
  // 面板 innerText 顶上先挂着页面挂件：2026-11-05 平台实跑（run=boss1793852511）三条岗位的正文
  // 全部以「举报 微信扫码分享 职位描述 …」开头（4/4 系统性）。桥那边 `MIN_JD_CHARS=40` 是拿字符数当
  // 「JD 真到手」的前提，挂件那 13 个字会被算进这条前提——正文只有二几个字的小岗位就这么被当成到手了。
  // 只剥最开头的这两枚挂件词（连着剥，直到剥不动）：「驻外详情 · …」不剥，那是真信息，排除词闸靠它拦驻外岗。
  /**
   * 移除详情正文开头的页面挂件文案。
   * @param {string} text 待清理的详情正文。
  */
  function stripUiChrome(text) {
    const CHROME = ["举报", "微信扫码分享"];
    let out = String(text || "").trim();
    let changed = true;
    while (changed) {
      changed = false;
      for (const token of CHROME) {
        if (out.startsWith(token)) {
          out = out.slice(token.length).replace(/^[\s·|,，]+/, "").trim();
          changed = true;
        }
      }
    }
    return out;
  }
  // END stripUiChrome

  /**
   * 补充岗位详情与技能标签，失败时保留卡片信息。
   * @param {object} job 岗位信息。
   * @param {object} state 自动任务状态对象。
  */
  async function enrichCandidate(job, state) {
    if (IS_51JOB) {
      const response = await chrome.runtime.sendMessage({
        type: "job51_read_detail",
        url: job.detailUrl || job.url,
        minNavigationSeconds: state && state.minNavigationSeconds,
        maxNavigationSeconds: state && state.maxNavigationSeconds,
      });
      if (!response || !response.ok || !response.description) return job;
      if (response.title && job.title && !response.title.includes(job.title)) return job;
      return {
        ...job,
        description: response.description,
        company: response.company || job.company,
        salary: response.salary || job.salary,
        area: response.area || job.area,
      };
    }
    if (job.description && job.description.length >= 40) return job;
    const linkSelector = IS_ZHAOPIN
      ? "a.joblist-box__iteminfo, a[href*='/jobdetail/']"
      : 'a.job-name, a[href*="/job_detail/"]';
    const panelSelector = IS_ZHAOPIN
      ? ".describtion__detail-content, .job-detail__description"
      : ".job-detail-body";
    const innerSelector = IS_ZHAOPIN
      ? ".joblist-box__iteminfo, .job-name"
      : ".job-card-box, .job-info, .job-title";
    const extraTagSelector = IS_ZHAOPIN ? ".job-detail__tags li, .job-tag" : ".job-label-list li";
    const card = qa(CARD)
      .filter(visible)
      .find(/**
        * 按条件筛选或检查集合元素。
        * @param {Element} el 目标 DOM 元素。
        */ (el) => {
        const link = el.querySelector(linkSelector);
        return Boolean(link && job.id && link.href.indexOf(job.id) >= 0);
      });
    if (!card) return job;
    /**
     * 读取并清理当前详情面板正文。
    */
    const readPanel = () => {
      const panel = q(panelSelector);
      return panel ? stripUiChrome(panel.innerText.replace(/\s+/g, " ").trim()) : "";
    };
    // 面板在点新卡片之前留的是上一岗位的正文；直接拿来用会把上一岗位的描述算到本岗位头上。
    // 「等它换掉」不够：2026-11-04 平台实跑（`data/verify-20261104/live-plan-state.json`）三条岗位的
    // description 逐字节相同（sha 83187275c21d，383 字），正文里写的还是第 1 条（中谷海运）的公司与工作地址
    // ⇒ SPA 每次换搜索都把面板重新选回第一张卡片，「换掉了」是真的，「换成本岗位的」是假的。
    // 所以再加一道归属判定：面板正文里必须能找到这条岗位的岗位名或公司名，找不到就不用（宁少不串岗）。
    const stale = readPanel();
    // 只点容器层：真页面存档（data/verify-20261102/dump-java.html）里 `a.job-name` 不带 target，
    // 合成 click 落在它身上会把当前标签页直接导航到详情页去。
    let dispatched = null;
    if (!card.classList.contains("active")) {
      dispatched = card.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, view: window }));
    }
    const deadline = Date.now() + 6000;
    let detail = "";
    let foreign = "";
    let polls = 0;
    let innerRetried = false;
    let maxSeen = stale.length;
    while (Date.now() < deadline) {
      const current = readPanel();
      polls += 1;
      if (current.length > maxSeen) maxSeen = current.length;
      if (current.length >= 40 && current !== stale) {
        if (panelBelongsToJob(current, job)) {
          detail = current;
          break;
        }
        foreign = current;
      }
      // 2.5 秒后仍旧「一点没换」⇒ 对卡片内层再补一次整序列（依旧只点 div，不点 a）
      if (!innerRetried && Date.now() > deadline - 3500) {
        const inner = card.querySelector(innerSelector);
        if (inner) {
          innerRetried = true;
          for (const type of ["pointerdown", "mousedown", "pointerup", "mouseup", "click"]) {
            inner.dispatchEvent(new MouseEvent(type, { bubbles: true, cancelable: true, view: window }));
          }
        }
      }
      await new Promise(/**
        * 定义异步任务并由 Promise 通知完成。
        * @param {Function} resolve Promise 成功回调。
        */ (resolve) => setTimeout(resolve, 200));
    }
    if (!detail) {
      const verdict = foreign ? "foreign" : stale ? "stale" : "empty";
      // 光说「没换过来」下次还是猜。把当时页面上真有什么记下来：面板元素在不在、点之前多少字、
      // 点之后最长多少字、轮询了几次、卡片有没有变 active、桥/闸判成别人的次数——
      // 这几格能分清「面板根本没有」「点了没反应」「点了但内容没变」「换成别人家的」四种病。
      // `click未被拦`＝dispatchEvent 返回值：false＝Vue 接住了事件却没换卡（多半还要真手势）；
      // true＝一路没人拦（大概率我们点的那层压根没绑处理程序，得换一层点）。
      const diag = {
        面板元素: q(panelSelector) ? "有" : "无",
        点前字数: stale.length,
        点后最长: maxSeen,
        轮询次数: polls,
        卡片变active: card.classList.contains("active") ? "是" : "否",
        判成别人: foreign ? "是" : "否",
        补点内层: innerRetried ? "是" : "否",
        click未被拦: dispatched === null ? "没点(已active)" : dispatched ? "是" : "否",
      };
      // 面板这条路没走到本岗位的正文 ⇒ 补一次只读抓取（GET 这条岗位自己的详情页）。
      // 抓回来的文本先剥掉 style/script（真页面存档里面板文本就混着内联 CSS），再走**同一道**归属判定：
      // BOSS 把请求导到验证页/别的岗位时这里必须拒掉，不能因为「是我自己发的请求」就免检。
      let fetchNote = "";
      if (job.url && fetchAttempts < FETCH_MAX) {
        fetchAttempts += 1;
        try {
          const resp = await fetch(job.url, { credentials: "include" });
          const doc = new DOMParser().parseFromString(await resp.text(), "text/html");
          doc.querySelectorAll("style, script").forEach(/**
            * 遍历集合并处理每个元素。
            * @param {*} n n 参数。
            */ (n) => n.remove());
          const el = doc.querySelector(panelSelector) || doc.querySelector(".job-detail");
          const got = usableFetchedBody(el ? el.textContent : "", job);
          if (got.ok) {
            diag.抓取 = `成功 ${got.body.length} 字（第 ${fetchAttempts}/${FETCH_MAX} 次）`;
            await notePanelStatus(job, "fetched", diag);
            log(`详情页抓取到手：${got.body.length} 字（第 ${fetchAttempts}/${FETCH_MAX} 次，已过归属判定）`);
            return { ...job, description: got.body };
          }
          fetchNote = `抓了不能用：${got.reason}｜HTTP ${resp.status}`;
        } catch (error) {
          fetchNote = `抓取报错：${String(error).slice(0, 60)}`;
        }
      } else {
        fetchNote = job.url ? `本场已抓 ${fetchAttempts}/${FETCH_MAX} 次，不再抓` : "卡片没取到链接";
      }
      diag.抓取 = fetchNote;
      log(
        foreign
          ? `详情面板是别的岗位的正文（面板里找不到这条的岗位名/公司名），按卡片信息评分（宁少不串岗）`
          : stale
            ? `详情面板还没换成本岗位的正文，按卡片信息评分（宁少不串岗）｜${Object.entries(diag).map(/**
              * 将集合元素转换为所需数据。
              * @param {*} k k 参数。
              * @param {*} v v 参数。
              */ ([k, v]) => `${k}=${v}`).join(" ")}`
            : "详情面板没取到正文，按卡片信息评分（技能与精排会偏保守）"
      );
      await notePanelStatus(job, verdict, diag);
      return job;
    }
    await notePanelStatus(job, "ok");
    // 标签也只在确认归属之后并：`.job-label-list` 是面板里的，不归属时并进来就是别人的技能
    const extraTags = qa(extraTagSelector).map(text).filter(Boolean);
    return {
      ...job,
      description: detail.slice(0, 2000),
      tags: Array.from(new Set([...(job.tags || []), ...extraTags])),
    };
  }

  /**
   * 保存自动计划状态、扩展版本与更新时间。
   * @param {object} state 自动任务状态对象。
  */
  async function saveAuto(state) {
    state.extVersion = EXT_VERSION;
    // 心跳：`active` 只在收尾时才改成 false，所以「还在跑」与「半路死了」在存储里完全同形
    // （11-05 那场 `active=true phase=search results=0` 就是这么被干等的）。每次写状态都盖一枚 `updated_at`。
    state.updated_at = new Date().toISOString();
    await chrome.storage.local.set({ [AUTO_KEY]: state });
  }

  /**
   * 结束自动计划、保存终态并导出计划结果。
   * @param {object} state 自动任务状态对象。
   * @param {string} note 任务结束说明。
  */
  async function finishAutoPlan(state, note) {
    state.active = false;
    state.phase = "done";
    state.finished_at = new Date().toISOString();
    if (note) state.note = note;
    await saveAuto(state);
    await chrome.runtime.sendMessage({
      type: "download",
      filename: "jobbot-auto-plan.json",
      content: JSON.stringify(
        {
          run: state.run,
          mode: state.mode,
          limit: state.limit,
          maxPages: state.maxPages,
          page: state.page,
          queueIndex: state.queueIndex,
          queue: state.queue,
          results: state.results,
          skipped: state.skipped || [],
          duplicates: state.duplicates || [],
          filtered: state.filtered || [],
          handled: state.handled,
          trace: state.trace || [],
          finished_at: state.finished_at,
          note: state.note || "",
        },
        null,
        2
      ),
    });
    setStatus(`自动计划完成：${state.results.length}/${state.limit} 条，已导出`);
  }

  // BEGIN autoPlanNextAction
  /**
   * 计算自动计划下一步应翻页、切换搜索还是结束。
   * @param {object} state 自动任务状态对象。
   * @param {boolean} [allowPage=true] 是否允许继续翻页。
  */
  function autoPlanNextAction(state, allowPage = true) {
    if ((state.results || []).length >= state.limit) return { action: "done" };
    const page = Number(state.page) || 1;
    const maxPages = Number(state.maxPages) || 5;
    if (allowPage && page < maxPages) return { action: "page", page: page + 1 };
    const queueIndex = (state.queueIndex || 0) + 1;
    if (queueIndex >= (state.queue || []).length) return { action: "done" };
    return { action: "queue", queueIndex };
  }
  // END autoPlanNextAction

  /**
   * 执行自动计划的翻页或搜索队列切换。
   * @param {object} state 自动任务状态对象。
   * @param {boolean} [allowPage=true] 是否允许继续翻页。
  */
  async function advanceAutoPlan(state, allowPage = true) {
    const next = autoPlanNextAction(state, allowPage);
    if (next.action === "done") {
      await finishAutoPlan(
        state,
        state.results.length >= state.limit ? "已达到每轮上限" : "搜索队列与分页已耗尽"
      );
      return;
    }
    if (next.action === "page") {
      state.page = next.page;
      state.phase = "search";
      traceStep(state, "next-page", `${state.page}/${state.maxPages}`);
      await saveAuto(state);
      setStatus(`下一页：${state.queue[state.queueIndex].city.name} / ${state.queue[state.queueIndex].keyword}（${state.page}/${state.maxPages}）`);
      await sleep(autoNavigationDelayMs(state));
      location.href = searchUrlFor(state.queue[state.queueIndex], state.run, state.page);
      return;
    }
    state.queueIndex = next.queueIndex;
    state.page = 1;
    state.phase = "search";
    await saveAuto(state);
    const item = state.queue[state.queueIndex];
    setStatus(`下一搜索：${item.city.name} / ${item.keyword}`);
    await sleep(autoNavigationDelayMs(state));
    location.href = searchUrlFor(item, state.run, state.page);
  }

  /**
   * 追加一条自动计划跟踪记录并限制历史长度。
   * @param {object} state 自动任务状态对象。
   * @param {string} step 跟踪步骤名称。
   * @param {object} extra 附加跟踪信息。
  */
  function traceStep(state, step, extra) {
    state.trace = state.trace || [];
    const entry = { step: String(step), at: new Date().toISOString() };
    if (extra) entry.info = String(extra).slice(0, 120);
    state.trace.push(entry);
    if (state.trace.length > 24) state.trace.shift();
    return state.trace;
  }

  /**
   * 等待职位卡片出现并定期保存心跳状态。
   * @param {object} state 自动任务状态对象。
   * @param {number} timeout 超时毫秒数。
  */
  async function waitForCardsTraced(state, timeout) {
    // BOSS 上卡片出现得比本机慢，且页面可能被 SPA 刷新；每 15 秒往存储写一条心跳，
    // 这样即使这一页后来死了，也能从盘上看清它当时停在哪、页面上有没有卡片。
    const deadline = Date.now() + timeout;
    let lastTick = 0;
    while (Date.now() < deadline) {
      if (await stopForPlatformGuard(state, saveAuto)) return null;
      const el = qa(CARD).find(visible);
      if (el) {
        if (IS_ZHAOPIN) {
          try {
            await chrome.runtime.sendMessage({ type: "zhaopin_extract" });
          } catch (_) {}
          const dataDeadline = Date.now() + 5000;
          while (Date.now() < dataDeadline && !qa(CARD).some(/**
            * 按条件筛选或检查集合元素。
            * @param {Element} card 职位卡片元素。
            */ (card) => card.hasAttribute("data-jobbot-job"))) {
            await sleep(200);
          }
        }
        return el;
      }
      const elapsed = Math.round((timeout - (deadline - Date.now())) / 1000);
      const tick = Math.floor(elapsed / 15);
      if (tick > lastTick) {
        lastTick = tick;
        traceStep(state, `wait-${tick * 15}s`, `卡=${qa(CARD).length} 可见=${qa(CARD).filter(visible).length}`);
        await saveAuto(state);
      }
      await sleep(500);
    }
    return null;
  }

  // BEGIN autoPlanCanResume
  /**
   * 判断自动计划是否可在连接断开后恢复。
   * @param {object} state 自动任务状态对象。
   * @param {string} runId 运行标识。
  */
  function autoPlanCanResume(state, runId) {
    return state.run === runId && state.error === "Could not establish connection. Receiving end does not exist.";
  }
  // END autoPlanCanResume

  // BEGIN planCompanyTitleDuplicate
  /**
   * 判断同公司同职位是否已存在于本轮计划。
   * @param {object} state 自动任务状态对象。
   * @param {object} job 岗位信息。
  */
  function planCompanyTitleDuplicate(state, job) {
    return (state.results || []).some(/**
      * 按条件筛选或检查集合元素。
      * @param {object} item 搜索或记录条目。
      */ (item) => sameCompanyTitle(item.job, job));
  }
  // END planCompanyTitleDuplicate

  // BEGIN companyExclusionHit
  /**
   * 返回公司名命中的排除词。
   * @param {object} job 岗位信息。
   * @param {string[]} companies 公司排除词列表。
  */
  function companyExclusionHit(job, companies) {
    const company = (job.company || "").replace(/\s+/g, "").toLowerCase();
    return companies.filter(/**
      * 按条件筛选或检查集合元素。
      * @param {*} word word 参数。
      */ (word) => {
      const term = String(word || "").replace(/\s+/g, "").toLowerCase();
      return term && company.includes(term);
    });
  }
  // END companyExclusionHit

  /**
   * 执行分平台自动搜索、筛选、评分与招呼语生成计划。
   * @param {URLSearchParams} params URL 查询参数。
  */
  async function autoPlan(params) {
    if (autoRunning) return;
    autoRunning = true;
    let state = null;
    try {
      const runId = params.get("jobbot_run") || String(Date.now());
      const bridgePort = Number(params.get("jobbot_bridge_port") || 8765);
      await chrome.storage.local.set({
        jobbotBridgePort:
          Number.isInteger(bridgePort) && bridgePort >= 1 && bridgePort <= 65535 ? bridgePort : 8765,
      });
      const stored = await chrome.storage.local.get(AUTO_KEY);
      state = stored[AUTO_KEY];
      if (!state || state.run !== runId) {
        /**
         * 读取必需的自动计划参数，缺失时抛出错误。
         * @param {string} name 配置参数名称。
        */
        const required = (name) => {
          if (!params.has(name)) throw new Error(`自动计划缺少配置参数 ${name}`);
          return params.get(name);
        };
        const cities = parseCities(required("jobbot_cities"));
        const keywords = parseList(required("jobbot_keywords"));
        if (!cities.length || !keywords.length) {
          setStatus("自动计划缺少城市或关键词");
          return;
        }
        const limit = Number(required("jobbot_limit"));
        const maxPages = parseInt(required("jobbot_max_pages"), 10);
        const dedupeDays = Number(required("jobbot_dedupe_days"));
        const minIntervalSeconds = Number(required("jobbot_min_interval_seconds"));
        const maxIntervalSeconds = Number(required("jobbot_max_interval_seconds"));
        const minNavigationSeconds = Number(required("jobbot_min_navigation_interval_seconds"));
        const maxNavigationSeconds = Number(required("jobbot_max_navigation_interval_seconds"));
        const resumeLocalName = required("jobbot_resume_local");
        const resumeNonLocalName = required("jobbot_resume_non_local");
        const titleKeywords = parseList(required("jobbot_title_keywords"));
        if (!Number.isInteger(limit) || limit < 1 || !Number.isInteger(maxPages) || maxPages < 1) {
          throw new Error("jobbot_limit / jobbot_max_pages 必须是正整数");
        }
        if (!Number.isFinite(dedupeDays) || dedupeDays < 0 ||
            !Number.isFinite(minIntervalSeconds) || !Number.isFinite(maxIntervalSeconds) ||
            !Number.isFinite(minNavigationSeconds) || !Number.isFinite(maxNavigationSeconds) ||
            minIntervalSeconds < 0 || maxIntervalSeconds < minIntervalSeconds ||
            minNavigationSeconds < 0 || maxNavigationSeconds < minNavigationSeconds) {
          throw new Error("去重天数或发送/导航间隔配置无效");
        }
        if (!titleKeywords.length) throw new Error("jobbot_title_keywords 不能为空");
        if (IS_51JOB && (!resumeLocalName || !resumeNonLocalName)) {
          throw new Error("51job 缺少 resume_names.local / resume_names.non_local 配置");
        }
        state = {
          run: runId,
          mode: "auto_plan",
          platform: PLATFORM,
          active: true,
          phase: "search",
          limit,
          maxPages,
          page: 1,
          cities,
          keywords,
          queue: buildQueue(cities, keywords),
          queueIndex: 0,
          results: [],
          skipped: [],
          handled: [],
          exclude: parseList(required("jobbot_exclude")),
          excludeCompanies: parseList(required("jobbot_exclude_companies")),
          excludeTitle: parseList(required("jobbot_exclude_title")),
          dedupeDays,
          minIntervalSeconds,
          maxIntervalSeconds,
          minNavigationSeconds,
          maxNavigationSeconds,
          resumeLocalName,
          resumeNonLocalName,
          duplicates: [],
          filtered: [],
          titleKeywords,
        };
        await saveAuto(state);
      }
      traceStep(
        state,
        "entry",
        `run=${state.run} 同id=${state.run === runId} active=${state.active} pending=${
          state.pending && state.pending.job ? state.pending.job.id : "无"
        } handled=${(state.handled || []).length} results=${(state.results || []).length} 页=${
          location.pathname
        } 标题=${(document.title || "").slice(0, 20)} 卡=${qa(CARD).length}`
      );
      await saveAuto(state);
      if (!state.active) {
        if (autoPlanCanResume(state, runId)) {
          state.active = true;
          state.error = "";
          await saveAuto(state);
        } else {
          setStatus(
            `这一份计划（run=${state.run}）已经收工，这一趟没有重跑：存储里还是 ` +
              `${(state.results || []).length} 条旧结果，直接 auto_send 会照旧那几条发。` +
              `要按新口径重跑就换一个 run id（jobbot plan-url 每次现取一个新的）`
          );
          return;
        }
      }
      state.dedupeDays = state.dedupeDays || 7;
      state.maxPages = Math.max(1, Number(state.maxPages) || 5);
      state.page = Math.max(1, Number(state.page) || 1);
      state.duplicates = state.duplicates || [];
      ensurePanel();
      setStatus(`自动搜索 ${state.queueIndex + 1}/${state.queue.length} · 页 ${state.page}/${state.maxPages}`);
      if (await stopForPlatformGuard(state, saveAuto)) return;
      const card = await waitForCardsTraced(state, 60000);
      if (state.active === false || state.requires_action) return;
      if (card && !cipherMap) await waitForCipherMap(8000);
      const queueItem = state.queue && state.queue[state.queueIndex];
      planCity = (queueItem && queueItem.city && queueItem.city.name) || "";
      traceStep(state, card ? "cards-ok" : "cards-none");
      await saveAuto(state);
      if (!card) {
        await advanceAutoPlan(state, false);
        return;
      }
      // 先扫整页候选：被分数闸拦下的只记 skipped，不占 limit；只有 passed=true 才计数。
      while (state.results.length < state.limit) {
        const duplicates = [];
        const rejects = [];
        // 筛掉的卡片原先不留任何痕迹（在 pool 外就被丢掉，skipped 里查不到）；现在逐条写明为什么被丢。
        /**
         * 返回岗位在自动计划筛选阶段被拒绝的原因。
         * @param {object} job 岗位信息。
        */
        const whyRejected = (job) => {
          if (!job.id) return "卡片没取到职位编号";
          if (state.handled.includes(job.id)) return "本轮已处理过";
          if (planCompanyTitleDuplicate(state, job)) return "同公司同职位已在本轮计划，不重复占额";
          if (job.alreadyChat) return "平台显示已沟通";
          if (planCity && job.area && !job.area.includes(planCity)) {
            return `职位城市「${job.area}」不在搜索城市「${planCity}」`;
          }
          const excludedCompanies = companyExclusionHit(job, state.excludeCompanies || []);
          if (excludedCompanies.length) {
            return `公司名命中排除词「${excludedCompanies.join("、")}」，主动跳过`;
          }
          // 去重以台账为准（2026-11-04 裁定）：扩展自己那份 `jobbotSentHistory` 不再当门禁——
          // 它只记这台浏览器发过的那几条，台账 `applications` 才是全集。
          // 拦不拦由桥在 /score 里查台账决定（响应 `duplicate`/`duplicate_reason`）。
          const inCompany = state.exclude.filter(/**
            * 按条件筛选或检查集合元素。
            * @param {*} word word 参数。
            */ (word) => (job.company || "").includes(word));
          const inTitle = state.exclude.filter(/**
            * 按条件筛选或检查集合元素。
            * @param {*} word word 参数。
            */ (word) =>
            `${job.title} ${(job.tags || []).join(" ")}`.includes(word)
          );
          if (inCompany.length || inTitle.length) {
            const where =
              inCompany.length && inTitle.length
                ? "标题与公司名都有"
                : inCompany.length
                ? "只在公司名"
                : "只在标题/标签";
            return `命中排除词「${Array.from(new Set([...inTitle, ...inCompany])).join("、")}」（${where}）`;
          }
          const hitTitle = state.excludeTitle.filter(/**
            * 按条件筛选或检查集合元素。
            * @param {*} word word 参数。
            */ (word) => (job.title || "").includes(word));
          if (hitTitle.length) return `命中职位标题排除词「${hitTitle.join("、")}」`;
          if (
            !state.titleKeywords.some(/**
              * 按条件筛选或检查集合元素。
              * @param {*} word word 参数。
              */ (word) => (job.title || "").toLowerCase().includes(word.toLowerCase()))
          )
            return "标题不含目标职位关键词";
          return "";
        };
        let candidate = null;
        if (state.pending && state.pending.job && state.pending.job.id) {
          candidate = state.pending.job;
        } else {
          const cardJobs = qa(CARD).filter(visible).map(extractCardJob);
          if (IS_ZHAOPIN) {
            traceStep(
              state,
              "zhaopin-card-scan",
              `count=${cardJobs.length} first=${cardJobs[0]?.id || "无"} title=${cardJobs[0]?.title || "无"}`
            );
          }
          for (const job of cardJobs) {
            const reason = whyRejected(job);
            if (!reason) {
              candidate = job;
              break;
            }
            if (reason.startsWith("同公司同职位")) {
              duplicates.push({
                job_id: job.id,
                title: job.title,
                company: job.company,
                salary: job.salary || "",
                tags: (job.tags || []).slice(0, 8),
                reason,
              });
            } else if (!state.handled.includes(job.id)) {
              // 带上 tags/salary：不带这两样，事后没法判断这条是被**正确**筛掉还是被关键词误伤
              rejects.push({
                job_id: job.id,
                title: job.title,
                company: job.company,
                salary: job.salary || "",
                tags: (job.tags || []).slice(0, 8),
                reason,
                time: new Date().toISOString(),
              });
            }
          }
        }
        if (rejects.length) {
          state.filtered = state.filtered || [];
          // 同一张卡片每换一次搜索/关键词都会被重新扫到，原先不去重：今早 13 条里其实只有 2 个岗位（×7、×6）
          const known = new Set(state.filtered.map(/**
            * 将集合元素转换为所需数据。
            * @param {*} f f 参数。
            */ (f) => f.job_id));
          const fresh = rejects.filter(/**
            * 按条件筛选或检查集合元素。
            * @param {*} r r 参数。
            */ (r) => !known.has(r.job_id));
          if (fresh.length) state.filtered.push(...fresh);
          traceStep(
            state,
            "filtered",
            `${fresh.length} 条被筛掉（本页第 ${state.queueIndex + 1} 趟/页 ${state.page}/${state.maxPages}，去重后累计 ${state.filtered.length} 条）：` +
              `${fresh.slice(0, 3).map(/**
                * 将集合元素转换为所需数据。
                * @param {*} r r 参数。
                */ (r) => `${(r.company || "").slice(0, 10)}→${r.reason}`).join("｜")}`
          );
          await saveAuto(state);
        }
        if (duplicates.length) {
          const knownDup = new Set(state.duplicates.map(/**
            * 将集合元素转换为所需数据。
            * @param {number} d 候选数字。
            */ (d) => d.job_id));
          state.duplicates.push(...duplicates.filter(/**
            * 按条件筛选或检查集合元素。
            * @param {number} d 候选数字。
            */ (d) => !knownDup.has(d.job_id)));
          await saveAuto(state);
        }
        if (!candidate) {
          traceStep(state, "candidate-none");
          await saveAuto(state);
          break;
        }
        candidate = await enrichCandidate(candidate, state);
        state.job = candidate;
        setJob(candidate);
        log(`候选：${candidate.title} / ${candidate.company}${state.pending ? "（续跑）" : ""}`);
        // 等本地模型要 3-5 分钟，期间 BOSS 可能把这一页弄掉；先落盘再等，掉了也能从 pending 续上
        state.pending = { job: candidate, started_at: new Date().toISOString() };
        if (!state.handled.includes(candidate.id)) state.handled.push(candidate.id);
        traceStep(state, "to-score", candidate.id);
        await saveAuto(state);
        let scored = await scoreCandidate(candidate);
        // 去重以台账为准：`chrome.storage` 那份只记扩展自己发过的，桥查的 `applications` 才是全集
        if (scored && scored.duplicate === true) {
          state.duplicates = state.duplicates || [];
          state.duplicates.push({
            job_id: candidate.id,
            title: candidate.title,
            company: candidate.company,
            reason: scored.duplicateReason || "台账判定窗口内已投递",
            source: "ledger",
            time: new Date().toISOString(),
          });
          traceStep(state, "duplicate-ledger", `${candidate.company}→${scored.duplicateReason || ""}`.slice(0, 80));
          log(`台账去重：${candidate.company} / ${candidate.title} ⇒ 跳过不投`);
          state.pending = null;
          await saveAuto(state);
          continue;
        }
        if (!scored || scored.passed !== true) {
          state.skipped = state.skipped || [];
          state.skipped.push({
            job: candidate,
            score: scored ? scored.score : null,
            min_score: scored ? scored.minScore : null,
            passed: scored ? scored.passed : null,
            risks: scored ? scored.risks : [],
            rule_score: scored ? scored.score : null,
            ai_scored: false,
            reason:
              scored && scored.error
                ? `评分失败：${scored.error}`
                : scored && scored.skipped === true
                  ? // 桥说了哪一种就照抄那一句（硬拦／排除词／对表都算），别说「桥没说是哪一种」
                    (scored.reasons || []).map(String)[0] ||
                    `规则分 ${scored.score ?? "-"} 被规则闸拦下（桥没给原因）`
                  : `规则分 ${scored ? scored.score ?? "-" : "-"} 未过阈值 ${
                      scored ? scored.minScore ?? "-" : "-"
                    }`,
            time: new Date().toISOString(),
          });
          traceStep(state, "score-blocked", candidate.id);
          state.pending = null;
          await saveAuto(state);
          continue;
        }
        traceStep(state, "score-passed", `${scored.score}/${scored.minScore}`);
        await saveAuto(state);
        traceStep(state, "to-ai-score", candidate.id);
        const aiScored = await aiScoreCandidate(candidate, scored);
        if (aiScored) scored = aiScored;
        traceStep(
          state,
          scored.aiApplied ? "ai-score-done" : "ai-score-fallback",
          `rule=${scored.ruleScore ?? "-"} fit=${scored.aiFit ?? "-"} merged=${scored.score ?? "-"} ${
            scored.aiApplied ? `passed=${scored.passed}` : `error=${scored.aiError || "-"}`
          }`
        );
        await saveAuto(state);
        if (!scored || scored.passed !== true) {
          state.skipped = state.skipped || [];
          state.skipped.push({
            job: candidate,
            score: scored ? scored.score : null,
            min_score: scored ? scored.minScore : null,
            passed: scored ? scored.passed : null,
            risks: scored ? scored.risks : [],
            rule_score: scored ? scored.ruleScore ?? null : null,
            ai_fit: scored ? scored.aiFit ?? null : null,
            ai_scored: Boolean(scored && scored.aiApplied),
            reason: `AI 精排 ${scored ? scored.score ?? "-" : "-"} 未过阈值 ${
              scored ? scored.minScore ?? "-" : "-"
            }`,
            time: new Date().toISOString(),
          });
          traceStep(state, "ai-score-blocked", candidate.id);
          state.pending = null;
          await saveAuto(state);
          continue;
        }
        const aiMatch = scored;
        const greeting = await makeGreeting(candidate);
        if (!greeting) {
          state.skipped = state.skipped || [];
          state.skipped.push({
            job: candidate,
            score: aiMatch.score,
            min_score: aiMatch.minScore,
            passed: aiMatch.passed,
            risks: aiMatch.risks,
            rule_score: aiMatch.ruleScore ?? null,
            ai_fit: aiMatch.aiFit ?? null,
            ai_scored: Boolean(aiMatch.aiApplied),
            reason: "AI 生成失败",
            time: new Date().toISOString(),
          });
          traceStep(state, "greeting-null");
          state.pending = null;
          await saveAuto(state);
          continue;
        }
        const greetingMatch = lastMatch || state.match;
        traceStep(
          state,
          "greeting-ok",
          `${greeting.length} 字 ai=${Boolean(aiMatch.aiApplied)} fit=${aiMatch.aiFit ?? "-"} score=${
            aiMatch.score
          }/${aiMatch.minScore} 风险=${(aiMatch.risks || []).length}`
        );
        state.results.push({
          job: candidate,
          greeting,
          source: (greetingMatch && greetingMatch.source) || "template",
          score_source: aiMatch.aiApplied ? "ai" : "rule",
          score: aiMatch.score,
          passed: aiMatch.passed,
          risks: aiMatch.risks,
          rule_score: aiMatch.ruleScore ?? null,
          ai_fit: aiMatch.aiFit ?? null,
          ai_scored: Boolean(aiMatch.aiApplied),
          ai_error: aiMatch.aiError || "",
          time: new Date().toISOString(),
        });
        state.pending = null;
        await saveAuto(state);
      }
      await advanceAutoPlan(state);
    } catch (err) {
      const msg = String((err && err.message) || err);
      if (state) {
        state.error = msg;
        state.active = false;
        traceStep(state, "error", `${msg} @ ${((err && err.stack) || "").split("\n")[1] || ""}`);
        await saveAuto(state);
      }
      setStatus(`自动计划出错：${msg}`);
      console.error("[jobbot] autoPlan", err);
    } finally {
      autoRunning = false;
    }
  }

  /**
   * 保存自动发送状态、扩展版本与更新时间。
   * @param {object} state 自动任务状态对象。
  */
  async function saveAutoSend(state) {
    state.extVersion = EXT_VERSION;
    state.updated_at = new Date().toISOString();  // 同 `saveAuto`：发送腿一条一条慢慢跑，读侧要能看出它还在动
    await chrome.storage.local.set({ [AUTO_SEND_KEY]: state });
  }

  /**
   * 结束自动发送、保存终态并导出发送结果。
   * @param {object} state 自动任务状态对象。
   * @param {string} note 任务结束说明。
  */
  async function finishAutoSend(state, note) {
    state.active = false;
    state.finished_at = new Date().toISOString();
    if (note) state.note = note;
    await saveAutoSend(state);
    await chrome.storage.local.remove("pendingChat");
    const sent = state.records.filter(/**
      * 按条件筛选或检查集合元素。
      * @param {*} r r 参数。
      */ (r) => r.status === "sent").length;
    await chrome.runtime.sendMessage({
      type: "download",
      filename: "jobbot-auto-send-result.json",
      content: JSON.stringify(
        {
          run: state.run,
          total: state.jobs.length,
          sent,
          records: state.records,
          finished_at: state.finished_at,
          note: state.note || "",
        },
        null,
        2
      ),
    });
    setStatus(`自动发送完成：${sent}/${state.jobs.length}，已导出结果`);
  }

  // BEGIN platformGuard
  /**
   * 根据 URL、页面文本和组件判断平台验证或风控原因。
   * @param {string} url 目标页面或接口 URL。
   * @param {string} text 待清理的详情正文。
   * @param {boolean} hasGuardSelector 页面是否存在验证组件。
  */
  function platformGuardReason(url, text, hasGuardSelector) {
    if (/\/(passport|verify|captcha|challenge|security)(\/|\.|\?|#|$)/i.test(url)) {
      return "平台验证/风控页面";
    }
    if (hasGuardSelector) return "页面出现验证/风控组件";
    const head = String(text || "").slice(0, 1200);
    for (const marker of ["请完成验证", "安全验证", "滑块验证", "人机验证", "访问受限", "异常访问", "操作过于频繁"]) {
      if (head.includes(marker)) return `页面提示「${marker}」`;
    }
    return "";
  }

  /**
   * 检查当前页面是否出现平台验证或风控。
  */
  function pageGuardReason() {
    const selectors = [
      "[class*='captcha' i]", "[id*='captcha' i]", ".geetest_panel",
      ".verify-modal", ".risk-modal", "[class*='verify-dialog' i]",
    ];
    return platformGuardReason(
      location.href,
      (document.body && document.body.innerText) || "",
      selectors.some(/**
        * 按条件筛选或检查集合元素。
        * @param {string} selector CSS 选择器。
        */ (selector) => q(selector)),
    );
  }

  /**
   * 发现平台验证或风控时停止当前自动任务。
   * @param {object} state 自动任务状态对象。
   * @param {*} saveState saveState 参数。
  */
  async function stopForPlatformGuard(state, saveState) {
    const reason = pageGuardReason();
    if (!reason) return false;
    state.active = false;
    state.requires_action = true;
    state.error = `触发平台验证/风控：${reason}；已停止，请人工处理后再运行`;
    await saveState(state);
    setStatus(state.error);
    console.error("[jobbot] platform guard", state.error);
    return true;
  }
  // END platformGuard

  // BEGIN autoSendTiming
  /**
   * 计算下一次自动发送前需要等待的毫秒数。
   * @param {object} state 自动任务状态对象。
   * @param {number} [now=default] 当前时间戳。
  */
  function autoSendWaitMs(state, now = Date.now()) {
    const nextAt = Math.max(0, (Number(state && state.nextSendAt) || 0) - now);
    const records = state && Array.isArray(state.records) ? state.records : [];
    const lastTime = records.length ? Date.parse(records[records.length - 1].time) : 0;
    const minMs = Math.max(0, Number(state && state.minIntervalSeconds) || 0) * 1000;
    const recordFloor = Number.isFinite(lastTime) ? Math.max(0, lastTime + minMs - now) : 0;
    return Math.max(nextAt, recordFloor);
  }

  /**
   * 使用 Web Locks 串行化同一平台的自动发送操作。
   * @param {object} state 自动任务状态对象。
   * @param {Function} operation 需要在锁内执行的操作。
  */
  async function withAutoSendLock(state, operation) {
    const name = `jobbot-auto-send:${PLATFORM}:${(state && state.run) || "unknown"}`;
    if (navigator.locks && navigator.locks.request) {
      return navigator.locks.request(name, operation);
    }
    return operation();
  }

  /**
   * 读取最新发送状态并等待发送间隔结束。
   * @param {object} state 自动任务状态对象。
  */
  async function waitForAutoSendTurn(state) {
    const stored = await chrome.storage.local.get(AUTO_SEND_KEY);
    const latest = stored[AUTO_SEND_KEY];
    const current = latest && latest.run === state.run ? latest : state;
    const waitMs = autoSendWaitMs(current);
    if (waitMs > 0) {
      setStatus(`等待发送间隔 ${Math.ceil(waitMs / 1000)} 秒…`);
      await sleep(waitMs);
    }
    return current;
  }
  // END autoSendTiming

  /**
   * 启动单条发送看门狗，超时未推进时记录失败。
   * @param {number} index 发送记录索引。
   * @param {string} jobId 岗位编号。
   * @param {string} run 运行标识。
  */
  async function armSendWatchdog(index, jobId, run) {
    // 单条发不出去时（找不到确认、聊天页没起来）整个发送腿会永远停在当下这格——11-16 18:27 就卡在 index=1。
    // 90 秒还没推进就记 failed 并前进；推进了（index 变了）就什么都不做。
    await sleep(90000);
    const stored = await chrome.storage.local.get(AUTO_SEND_KEY);
    const st = stored[AUTO_SEND_KEY];
    if (!st || !st.active || st.run !== run) return;
    if (st.index !== index || st.currentJobId !== jobId) return;
    await autoSendAdvance(st, false, "等待聊天页超时（90 秒未确认发送）", "failed");
  }

  // BEGIN autoNavigationDelayMs
  /**
   * 计算自动搜索导航前的随机延迟毫秒数。
   * @param {object} state 自动任务状态对象。
   * @param {Function} [random=Math.random] 返回 0 到 1 之间随机数的函数。
  */
  function autoNavigationDelayMs(state, random = Math.random) {
    const min = Math.max(0, Number(state && state.minNavigationSeconds) || 0);
    const max = Math.max(min, Number(state && state.maxNavigationSeconds) || min);
    return Math.round((min + random() * (max - min)) * 1000);
  }
  // END autoNavigationDelayMs

  // BEGIN autoSendDelayMs —— 纯函数，data/verify-20261104/send-dedupe-teeth.mjs 按标记切回原文
  /**
   * 计算自动发送之间的随机延迟毫秒数。
   * @param {object} state 自动任务状态对象。
   * @param {Function} [random=Math.random] 返回 0 到 1 之间随机数的函数。
  */
  function autoSendDelayMs(state, random = Math.random) {
    const min = Math.max(0, Number(state.minIntervalSeconds) || 0);
    const max = Math.max(min, Number(state.maxIntervalSeconds) || min);
    return Math.round((min + random() * (max - min)) * 1000);
  }
  // END autoSendDelayMs

  /**
   * 记录当前岗位发送结果并推进到后续发送步骤。
   * @param {object} state 自动任务状态对象。
   * @param {boolean} ok 操作是否成功。
   * @param {Error} error 捕获到的错误对象。
   * @param {string} recordStatus 写入记录的发送状态。
  */
  async function autoSendAdvance(state, ok, error, recordStatus) {
    const current = state.jobs[state.index];
    if (!current) {
      await finishAutoSend(state);
      return;
    }
    if (state.currentJobId && state.currentJobId !== current.job.id) return;
    if (state.records.some(/**
      * 按条件筛选或检查集合元素。
      * @param {*} r r 参数。
      */ (r) => r.job && r.job.id === current.job.id)) return;
    state.records.push({
      job: current.job,
      greeting: current.greeting,
      score: current.score,
      status: recordStatus || (ok ? "sent" : "unconfirmed"),
      send_mode: IS_51JOB ? "apply" : "greeting",
      error: error || "",
      time: new Date().toISOString(),
      // 第二个落点：发送记录本来就在写盘（0.5.25 已读到 5 条 sent），把上限读数搭在这里，
      // 与 `jobbotInputLimit` 互为对照——两边都没有＝这段代码没被执行，只有一边有＝存储键被压实读不出
      input_limit: 最后上限,
    });
    if (ok) {
      await addSentHistory(current.job);
      // 自动发送成功也要当场进台账（去重看的是台账，不是这枚存储状态）
      await notifyLedger(current.job, IS_51JOB ? "extension:auto_apply" : "extension:auto_send", {
        greeting: current.greeting || "",
        run: state.run || "",
      });
    }
    state.index += 1;
    state.currentJobId = null;
    await saveAutoSend(state);
    await chrome.storage.local.remove("pendingChat");
    if (state.index >= state.jobs.length) {
      await finishAutoSend(state);
      return;
    }
    const next = state.jobs[state.index];
    const delayMs = autoSendDelayMs(state);
    state.nextSendAt = Date.now() + delayMs;
    await saveAutoSend(state);
    setStatus(`下一条 ${state.index + 1}/${state.jobs.length}（等待 ${Math.ceil(delayMs / 1000)} 秒）`);
    if (delayMs > 0) await sleep(delayMs);
    state.nextSendAt = 0;
    await saveAutoSend(state);
    const jobParam = IS_51JOB ? `&jobbot_job_id=${encodeURIComponent(next.job.id)}` : "";
    location.href =
      next.job.url + `#jobbot_auto=auto_send&jobbot_run=${encodeURIComponent(state.run)}${jobParam}`;
  }

  /**
   * 从当前 URL 解析平台岗位编号。
  */
  // BEGIN zhaopinJobId
  /**
   * 从智联详情路径提取岗位号，并去掉 URL 中的前导零。
   * @param {string} pathname 当前页面路径。
   */
  function zhaopinJobId(pathname) {
    const match = String(pathname || "").match(/\/jobdetail\/([^/?#]+)\.htm/);
    if (!match) return "";
    const numeric = match[1].match(/J(\d+)$/);
    return numeric ? numeric[1].replace(/^0+(?=\d)/, "") : match[1];
  }
  // END zhaopinJobId

  function pageJobId() {
    if (IS_51JOB) {
      const match = location.pathname.match(/\/[^/]+\/([^/]+)\.html/);
      if (match) return match[1];
      return new URLSearchParams(location.hash.replace(/^#/, "")).get("jobbot_job_id") || "";
    }
    if (IS_ZHAOPIN) return zhaopinJobId(location.pathname);
    const pattern = /\/job_detail\/([^/?#]+)\.html/;
    const match = location.pathname.match(pattern);
    return match ? match[1] : "";
  }

  // BEGIN autoSendEntryAction —— 纯函数，data/verify-20261104/entry-guard-teeth.mjs 按这对标记切回原文直接跑
  // auto_send 只能从 /job_detail/ 页手工起（init 里没有按钮替你算入口），点的是「当前页」的沟通按钮、
  // 记的却是「计划里第 index 条」的岗位 ⇒ 入口页与岗位对不上就会把 A 的招呼语发给 B。
  /**
   * 校验发送入口页与目标岗位是否一致并决定动作。
   * @param {string} pageId 当前页面岗位编号。
   * @param {string} jobId 岗位编号。
   * @param {string} jobUrl 目标岗位 URL。
   * @param {string} run 运行标识。
   * @param {string} navigatedFor 已导航过的岗位编号。
  */
  function autoSendEntryAction(pageId, jobId, jobUrl, run, navigatedFor) {
    if (!jobId || !jobUrl || pageId === jobId) return { action: "proceed" };
    if (navigatedFor === jobId) return { action: "skip", reason: "已跳转一次仍未落到该岗位详情页，不发送" };
    return {
      action: "navigate",
      url: `${jobUrl}#jobbot_auto=auto_send&jobbot_run=${encodeURIComponent(run || "")}`,
    };
  }
  // END autoSendEntryAction

  // BEGIN autoSendDuplicateAction —— 纯函数，data/verify-20261104/send-dedupe-teeth.mjs 按标记切回原文
  /**
   * 将发送前评分响应转换为继续或跳过的动作。
   * @param {object} result 评分或检查结果。
  */
  function autoSendDuplicateAction(result) {
    if (!result || result.ok !== true) {
      return { action: "skip", reason: "发送前去重检查失败" };
    }
    if (result.skipped === true || result.passed !== true) {
      const reason = (result.reasons || []).join("；") || "发送前重新评分未通过硬闸";
      return { action: "skip", reason };
    }
    if (result.duplicate === true) {
      return { action: "skip", reason: result.duplicate_reason || "台账判为重复" };
    }
    if (result.duplicate_check_error) {
      return { action: "skip", reason: "发送前去重检查读取台账失败" };
    }
    if (result.duplicate !== false) {
      return { action: "skip", reason: "发送前去重检查未返回明确结果" };
    }
    return { action: "proceed" };
  }
  // END autoSendDuplicateAction

  /**
   * 在 51job 投递成功页确认并推进自动发送状态。
  */
  async function job51ApplySuccess() {
    const stored = await chrome.storage.local.get(["pendingChat", AUTO_SEND_KEY]);
    const pending = stored.pendingChat;
    const sendState = stored[AUTO_SEND_KEY];
    const jobId = new URLSearchParams(location.search).get("jobid");
    if (!pending || pending.auto !== "apply" || String(pending.job && pending.job.id) !== jobId) return;
    if (!sendState || !sendState.active || sendState.currentJobId !== jobId) return;
    await autoSendAdvance(sendState, true, "", "sent");
  }

  /**
   * 在 51job 选择对应地区附件简历并确认投递。
   * @param {object} current 当前标签页状态。
  */
  async function job51Apply(current) {
    const button = findChatButton();
    if (!button) return { ok: false, error: "未找到 51job 投递按钮" };
    if (button.already) return { ok: false, error: "51job 平台显示已申请，不重复投递" };
    setStatus("51job 自动投递…");
    await chrome.storage.local.set({
      pendingChat: {
        job: current.job,
        greeting: current.greeting,
        auto: "apply",
        autoSend: true,
        created: Date.now(),
      },
    });
    const deadline = Date.now() + 30000;
    await sleep(1500);
    let dialog = null;
    for (let attempt = 0; attempt < 3 && Date.now() < deadline; attempt += 1) {
      zhaopinChatActivation(button.el);
      await sleep(1200);
      dialog = qa(".attachment_resume_dialog, .apply-component-resume-dialog").find(visible);
      if (dialog) break;
      button.el.click();
      await sleep(800);
    }
    if (!dialog) return { ok: false, error: "51job 未出现附件简历选择框" };
    const wantLocal = String(current.job.searchCity || current.job.area || "").includes("大连");
    const resumeName = wantLocal ? current.resumeLocalName : current.resumeNonLocalName;
    if (!resumeName) return { ok: false, error: "51job 缺少对应地区的附件简历名配置" };
    const resume = Array.from(dialog.querySelectorAll(".attachment_item, .resume_pop .resuSel"))
      .find(/**
        * 按条件筛选或检查集合元素。
        * @param {Element} el 目标 DOM 元素。
        */ (el) => el.innerText.includes(resumeName));
    if (!resume) return { ok: false, error: "51job 未找到对应地区的附件简历" };
    (resume.querySelector(".radio") || resume).click();
    await sleep(300);
    const confirm = Array.from(dialog.querySelectorAll("button, a, div, span"))
      .filter(/**
        * 按条件筛选或检查集合元素。
        * @param {Element} el 目标 DOM 元素。
        */ (el) => visible(el) && text(el).trim() === "发送")
      .pop();
    if (!confirm) return { ok: false, error: "51job 未找到附件简历发送按钮" };
    zhaopinChatActivation(confirm);
    const confirmDeadline = Date.now() + 30000;
    while (Date.now() < confirmDeadline) {
      if (location.pathname.includes("applysuccess.php") || document.body.innerText.includes("投递成功")) {
        return { ok: true };
      }
      await sleep(300);
    }
    return { ok: false, error: "51job 投递后 30 秒未确认成功" };
  }

  /**
   * 在发送锁内执行当前岗位的自动发送。
   * @param {object} state 自动任务状态对象。
  */
  async function autoSendCurrent(state) {
    await withAutoSendLock(state, /**
      * 在发送锁内执行当前发送步骤。
      */ async () => {
      state = await waitForAutoSendTurn(state);
      await autoSendCurrentUnlocked(state);
    });
  }

  /**
   * 执行单条自动发送的入口校验、去重与发送流程。
   * @param {object} state 自动任务状态对象。
  */
  async function autoSendCurrentUnlocked(state) {
    const current = state.jobs[state.index];
    if (!current) {
      await finishAutoSend(state);
      return;
    }
    if (await stopForPlatformGuard(state, saveAutoSend)) return;
    const entry = autoSendEntryAction(
      pageJobId(),
      current.job.id,
      current.job.url,
      state.run,
      state.entryNavigatedFor || ""
    );
    if (entry.action === "navigate") {
      // 跳转前先落盘：换页会重载内容脚本，「已经为这条跳过一次」只能存在发送状态里
      state.entryNavigatedFor = current.job.id;
      // 留一条**不清空**的痕迹：`entryNavigatedFor` 在真正发送那一跳前会被抹成 ""（下面 `state.entryNavigatedFor = ""`），
      // 所以事后从存储里永远只能读到空串——「这一场不需要导航」与「导航过但被清了」两种情况长一模一样。
      // 这个数组专职回答「本条是不是靠额外导航才落到详情页的」，只追加、不重置。
      state.entryNavigations = (state.entryNavigations || []).concat([
        { job_id: current.job.id, at: new Date().toISOString() },
      ]);
      await saveAutoSend(state);
      setStatus(`跳回本条岗位详情页 ${state.index + 1}/${state.jobs.length}…`);
      location.href = entry.url;
      return;
    }
    if (entry.action === "skip") {
      state.entryNavigatedFor = "";
      setStatus(`已拦下（不发送）：${entry.reason}`);
      await autoSendAdvance(state, false, entry.reason, "skipped");
      return;
    }
    state.entryNavigatedFor = "";
    state.currentJobId = current.job.id;
    await saveAutoSend(state);
    ensurePanel();
    setJob(current.job);
    state.greeting = current.greeting;
    setGreeting(current.greeting);
    setStatus(`自动发送 ${state.index + 1}/${state.jobs.length}`);
    if (current.passed !== true) {
      setStatus(`已拦下（不发送）：规则分 ${current.score} 没有通过判定`);
      log(`拦下原因：${(current.risks || []).join("；") || "无风险条目"}${current.passed === undefined ? "（计划里没有 passed 字段，可能是旧版扩展）" : ""}`);
      await autoSendAdvance(
        state,
        false,
        `规则分 ${current.score} 未拿到通过判定`,
        "skipped"
      );
      return;
    }
    const duplicateCheck = await requestScore(current.job);
    const duplicateAction = autoSendDuplicateAction(duplicateCheck);
    if (duplicateAction.action === "skip") {
      setStatus(`已拦下（不发送）：${duplicateAction.reason}`);
      await autoSendAdvance(state, false, duplicateAction.reason, "skipped");
      return;
    }
    if (IS_51JOB) {
      const applied = await job51Apply({
        ...current,
        resumeLocalName: state.resumeLocalName,
        resumeNonLocalName: state.resumeNonLocalName,
      });
      await autoSendAdvance(state, applied.ok, applied.error, applied.ok ? "sent" : "failed");
      return;
    }
    const button = findChatButton();
    if (!button) {
      await autoSendAdvance(state, false, "未找到沟通按钮");
      return;
    }
    await chrome.storage.local.set({
      pendingChat: {
        job: current.job,
        greeting: current.greeting,
        auto: "send",
        autoSend: true,
        created: Date.now(),
      },
    });
    setStatus(`点击${button.label}…`);
    await activateChatButton(button, current.job);
    await sleep(2500);

    const modal = qa(".dialog-wrap, .dialog-container, .deliver-greeting-modal").find(visible);
    // 诊断（11-16 平台改版）：BOSS 点「继续沟通」会先发它自己的默认招呼并弹「已向BOSS发送消息」，
    // 我们的 AI 招呼发不出去。把弹窗 HTML 前 2KB 与按钮候选存进发送状态，下一次跑能直接照 DOM 改选择器。
    if (modal) {
      const cands = Array.from(modal.querySelectorAll("a,button,div,span"))
        .filter(visible)
        .map(/**
          * 将集合元素转换为所需数据。
          * @param {Element} el 目标 DOM 元素。
          */ (el) => `${el.tagName}:${text(el).slice(0, 12)}`)
        .slice(0, 12);
      state.sendDiag = {
        modal: modal.outerHTML.slice(0, 2000),
        buttons: cands,
        at: new Date().toISOString(),
      };
      await saveAutoSend(state);
    }
    let continueButton = null;
    if (modal) {
      // 11-17 平台实测：真实按钮是 `<span class="btn btn-sure" ka="dialog_confirm">继续沟通</span>`，
      // 旧代码用 text().includes("继续沟通") 先命中**外层 DIV**（「留在此页继续沟通」），点它没反应，
      // 聊天页永远不开 ⇒ 每条都 90 秒超时。先按 ka 属性点，再退回“精确文本”且取最内层。
      continueButton = modal.querySelector('[ka="dialog_confirm"]');
      if (!continueButton || !visible(continueButton)) {
        continueButton = Array.from(modal.querySelectorAll("a,button,div,span"))
          .filter(/**
            * 按条件筛选或检查集合元素。
            * @param {Element} el 目标 DOM 元素。
            */ (el) => visible(el) && text(el).trim() === "继续沟通")
          .pop();
      }
    }
    if (!continueButton) {
      continueButton = qa("a,button,div,span").find(
  /**
   * 按条件筛选或检查集合元素。
   * @param {Element} el 目标 DOM 元素。
   */ (el) => visible(el) && text(el).trim() === "继续沟通"
   );
   }
   if (continueButton) {
   setStatus("已发送默认招呼，进入聊天…");
   continueButton.click();
   await sleep(2500);
   if (!IS_ZHAOPIN) {
     setStatus("已发送默认招呼，等待聊天页发送 AI 招呼…");
     return;
   }
   }
   if (IS_ZHAOPIN && location.hostname !== "i.zhaopin.com") {
   setStatus("等待聊天页发送 AI 招呼…");
   await armSendWatchdog(state.index, current.job.id, state.run);
   return;
   }
   if (await sendHere(current.greeting)) {
   await autoSendAdvance(state, true, "");
   return;
   }
   setStatus("等待聊天页发送 AI 招呼…");
   await armSendWatchdog(state.index, current.job.id, state.run);
   }

   // BEGIN autoSendCanResume
   /**
    * 判断自动发送是否可在连接断开后恢复。
    * @param {object} state 自动任务状态对象。
    * @param {string} runId 运行标识。
  */
  function autoSendCanResume(state, runId) {
    return state.run === runId && state.error === "Could not establish connection. Receiving end does not exist.";
  }
  // END autoSendCanResume

  /**
   * 从自动计划初始化或恢复发送状态。
   * @param {URLSearchParams} params URL 查询参数。
  */
  async function autoSendInit(params) {
    let state = null;
    try {
      const run = params.get("jobbot_run") || "";
      const stored = await chrome.storage.local.get([AUTO_SEND_KEY, AUTO_KEY]);
      state = stored[AUTO_SEND_KEY];
      if (!state || state.run !== run) {
        const plan = stored[AUTO_KEY] || {};
        const results = plan.results || [];
        if (!results.length) {
          setStatus("没有自动计划结果，请先运行 auto_plan");
          return;
        }
        state = {
          run: run || plan.run,
          platform: plan.platform || PLATFORM,
          active: true,
          index: 0,
          jobs: results,
          records: [],
          currentJobId: null,
          minIntervalSeconds: Math.max(0, Number(plan.minIntervalSeconds) || 0),
          maxIntervalSeconds: Math.max(0, Number(plan.maxIntervalSeconds) || 0),
          resumeLocalName: plan.resumeLocalName || "",
          resumeNonLocalName: plan.resumeNonLocalName || "",
        };
        await saveAutoSend(state);
      }
      if (!state.active) {
        if (autoSendCanResume(state, run)) {
          state.active = true;
          state.error = "";
          await saveAutoSend(state);
        } else {
          setStatus("自动发送已完成");
          return;
        }
      }
      await autoSendCurrent(state);
    } catch (err) {
      const msg = String((err && err.message) || err);
      if (state) {
        state.error = msg;
        state.active = false;
        await saveAutoSend(state);
      }
      setStatus(`自动发送出错：${msg}`);
      console.error("[jobbot] autoSendInit", err);
    }
  }

  /**
   * 保存发送预检状态。
   * @param {object} state 自动任务状态对象。
  */
  async function savePreview(state) {
    await chrome.storage.local.set({ [PREVIEW_KEY]: state });
  }

  /**
   * 结束发送预检并导出检查结果。
   * @param {object} state 自动任务状态对象。
  */
  async function finishPreview(state) {
    state.active = false;
    state.finished_at = new Date().toISOString();
    await savePreview(state);
    const missing = state.records.filter(/**
      * 按条件筛选或检查集合元素。
      * @param {*} r r 参数。
      */ (r) => !r.button).length;
    await chrome.runtime.sendMessage({
      type: "download",
      filename: "jobbot-auto-send-preview.json",
      content: JSON.stringify(
        {
          run: state.run,
          total: state.jobs.length,
          missing,
          records: state.records,
          finished_at: state.finished_at,
        },
        null,
        2
      ),
    });
    setStatus(`预检完成：${state.jobs.length} 条，缺按钮 ${missing}`);
  }

  /**
   * 推进发送预检到下一个岗位或完成。
   * @param {object} state 自动任务状态对象。
  */
  async function advancePreview(state) {
    state.index += 1;
    if (state.index >= state.jobs.length) {
      await finishPreview(state);
      return;
    }
    const next = state.jobs[state.index];
    await savePreview(state);
    setStatus(`预检下一条 ${state.index + 1}/${state.jobs.length}`);
    await sleep(500);
    location.href =
      next.job.url + `#jobbot_auto=auto_preview&jobbot_run=${encodeURIComponent(state.run)}`;
  }

  /**
   * 检查当前岗位的沟通按钮并记录预检结果。
   * @param {object} state 自动任务状态对象。
  */
  async function previewCurrent(state) {
    const current = state.jobs[state.index];
    ensurePanel();
    setJob(current.job);
    setGreeting(current.greeting);
    setStatus(`预检 ${state.index + 1}/${state.jobs.length}`);
    await sleep(1000);
    const candidates = qa(".btn-startchat, .op-btn-chat").filter(visible);
    const button = candidates.find(/**
      * 按条件筛选或检查集合元素。
      * @param {Element} el 目标 DOM 元素。
      */ (el) =>
      ["立即沟通", "继续沟通"].some(/**
        * 按条件筛选或检查集合元素。
        * @param {*} label label 参数。
        */ (label) => text(el).includes(label))
    );
    state.records.push({
      job: current.job,
      greeting: current.greeting,
      button: button ? text(button) : "",
      button_class: button ? button.className : "",
      buttons_found: candidates.map(/**
        * 将集合元素转换为所需数据。
        * @param {Element} el 目标 DOM 元素。
        */ (el) => text(el)),
      url: location.href,
      time: new Date().toISOString(),
    });
    await savePreview(state);
    await advancePreview(state);
  }

  /**
   * 从自动计划初始化或恢复发送预检。
   * @param {URLSearchParams} params URL 查询参数。
  */
  async function autoPreviewInit(params) {
    const run = params.get("jobbot_run") || "";
    const stored = await chrome.storage.local.get([PREVIEW_KEY, AUTO_KEY]);
    let state = stored[PREVIEW_KEY];
    if (!state || state.run !== run) {
      const results = (stored[AUTO_KEY] && stored[AUTO_KEY].results) || [];
      if (!results.length) {
        setStatus("没有自动计划结果，请先运行 auto_plan");
        return;
      }
      state = { run: run || stored[AUTO_KEY].run, active: true, index: 0, jobs: results, records: [] };
      await savePreview(state);
    }
    if (!state.active) {
      setStatus("预检已完成");
      return;
    }
    await previewCurrent(state);
  }

  /**
   * 探测沟通按钮弹窗并导出页面 HTML。
  */
  async function modalProbe() {
    ensurePanel();
    await waitFor(".btn-startchat, .op-btn-chat", 15000);
    const button = findChatButton();
    if (!button) {
      setStatus("未找到沟通按钮");
      await downloadHtml();
      return;
    }
    setStatus(`探测弹窗：点击${button.label}`);
    button.el.click();
    await sleep(2500);
    const modal = qa(".dialog-wrap, .dialog-container").find(visible);
    if (modal) {
      const continueButton = Array.from(
        modal.querySelectorAll("a,button,div,span")
      ).find(/**
        * 按条件筛选或检查集合元素。
        * @param {Element} el 目标 DOM 元素。
        */ (el) => visible(el) && text(el).includes("继续沟通"));
      if (continueButton) {
        setStatus("点击继续沟通");
        continueButton.click();
        await sleep(2000);
      }
    }
    setStatus("导出弹窗 HTML…");
    await downloadHtml();
  }

  /**
   * 处理聊天页的待发送会话或手动确认流程。
  */
  async function handleChatPage() {
    const { pendingChat, chatDumpRequested } = await chrome.storage.local.get([
      "pendingChat",
      "chatDumpRequested",
    ]);
    if (chatDumpRequested) {
      await chrome.storage.local.remove("chatDumpRequested");
      await sleep(3000);
      await downloadHtml();
      return;
    }
    if (!pendingChat || !pendingChat.job || Date.now() - pendingChat.created > 600000) return;
    state.job = pendingChat.job;
    state.greeting = pendingChat.greeting;
    state.auto = pendingChat.auto;
    setJob(state.job);
    setGreeting(state.greeting);
    if (pendingChat.auto === "send") {
      setStatus("聊天页：自动发送…");
      let sendState = null;
      if (pendingChat.autoSend) {
        const stored = await chrome.storage.local.get(AUTO_SEND_KEY);
        sendState = stored[AUTO_SEND_KEY];
      }
      await withAutoSendLock(sendState || { run: `pending:${pendingChat.job.id}` }, /**
        * 在发送锁内执行当前发送步骤。
        */ async () => {
        if (sendState) sendState = await waitForAutoSendTurn(sendState);
        const ok = await sendHere(state.greeting);
        if (pendingChat.autoSend) {
          if (sendState && sendState.active) {
            await autoSendAdvance(
              sendState,
              ok,
              ok ? "" : "未确认到消息气泡"
            );
          } else {
            await finish(ok ? "sent" : "unconfirmed", ok ? "" : "未确认到消息气泡");
          }
        } else {
          await finish(ok ? "sent" : "unconfirmed", ok ? "" : "未确认到消息气泡");
        }
      });
    } else {
      setStatus("聊天页：请确认后点击发送");
      /**
       * 处理面板发送按钮点击。
      */
      q("#jb-send", panelEl).onclick = async () => {
        const ok = await sendHere(state.greeting);
        await finish(ok ? "sent" : "unconfirmed", ok ? "" : "未确认到消息气泡");
      };
    }
  }

  /**
   * 执行旧的单岗位自动计划、发送或聊天恢复模式。
   * @param {string} mode 自动运行模式。
  */
  async function runAuto(mode) {
    if (IS_51JOB) {
      if (!location.pathname.startsWith("/pc/search")) return;
    } else if (!location.pathname.includes("/web/geek/job")) return;
    const resumeModes = ["resume_chat_dump", "resume_chat"];
    const guardKey = `jobbot_auto_${mode}`;
    const guard = await chrome.storage.local.get(guardKey);
    if (guard[guardKey] && Date.now() - guard[guardKey] < 600000) return;
    await chrome.storage.local.set({ [guardKey]: Date.now() });

    ensurePanel();
    setStatus(`自动模式：${mode}`);
    await waitFor(CARD, 20000);
    const card = pickCard();
    if (!card) {
      setStatus("未找到职位卡");
      return;
    }
    card.scrollIntoView({ block: "center" });
    if (!card.classList.contains("active")) {
      card.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, view: window }));
      await sleep(1500);
    } else {
      await sleep(300);
    }
    const job = extractJob(card);
    state.job = job;
    setJob(job);
    log(`职位：${job.title} / ${job.company} / ${job.salary}`);
    if (!job.title) {
      setStatus("职位信息不完整");
      return;
    }
    if (job.alreadyChat && !resumeModes.includes(mode)) {
      setStatus("职位已沟通");
      return;
    }
    if (mode === "chatdump") {
      const button = findChatButton();
      if (!button) {
        setStatus("未找到沟通按钮");
        return;
      }
      await chrome.storage.local.set({ chatDumpRequested: true });
      button.el.click();
      setStatus("已打开聊天页，等待导出 HTML…");
      await sleep(3000);
      if (location.pathname.includes("/chat")) await handleChatPage();
      return;
    }
    if (resumeModes.includes(mode)) {
      const button = findChatButton();
      if (!button || !button.already) {
        setStatus("未找到「继续沟通」，已停止（不会点击立即沟通）");
        return;
      }
      if (mode === "resume_chat_dump") {
        await chrome.storage.local.set({ chatDumpRequested: true });
        button.el.click();
        setStatus("已打开聊天页，等待导出 HTML…");
        await sleep(3000);
        if (location.pathname.includes("/chat")) await handleChatPage();
        return;
      }
      const greeting = await makeGreeting(job);
      if (!greeting) return;
      state.auto = "send";
      await chrome.storage.local.set({
        pendingChat: {
          job,
          greeting,
          auto: "send",
          created: Date.now(),
          status: "opened",
        },
      });
      button.el.click();
      setStatus("已打开聊天页，等待发送 AI 招呼…");
      await sleep(3000);
      if (await sendHere(greeting)) {
        await finish("sent", "");
      }
      return;
    }
    const greeting = await makeGreeting(job);
    if (!greeting) return;
    if (mode === "plan") {
      await chrome.runtime.sendMessage({
        type: "download",
        filename: "jobbot-extension-plan.json",
        content: JSON.stringify({ job, greeting, mode, time: new Date().toISOString() }, null, 2),
      });
      setStatus("计划已导出（未发送）");
      return;
    }
    if (mode === "send") {
      state.auto = "send";
      await openChat(job, greeting, "send");
    }
  }

  /**
   * 在智联聊天页恢复并完成待发送招呼语。
  */
  async function zhaopinChatResume() {
    const stored = await chrome.storage.local.get(["pendingChat", AUTO_SEND_KEY]);
    const pending = stored.pendingChat;
    const sendState = stored[AUTO_SEND_KEY];
    if (!pending || !pending.autoSend || !sendState || !sendState.active) return;
    if (await stopForPlatformGuard(sendState, saveAutoSend)) return;
    const ok = await sendHere(pending.greeting);
    await autoSendAdvance(
      sendState,
      ok,
      ok ? "" : "智联聊天页未确认到消息气泡",
      ok ? "sent" : "failed"
    );
  }

  /**
   * 判断当前页面是否为对应平台的职位搜索页。
  */
  function isSearchPage() {
    if (IS_51JOB) return location.hostname === "we.51job.com" && location.pathname.startsWith("/pc/search");
    return IS_ZHAOPIN
      ? location.pathname === "/" || location.pathname.startsWith("/jobs/")
      : location.pathname.includes("/web/geek/job");
  }

  /**
   * 判断当前页面是否为对应平台的职位详情页。
  */
  function isDetailPage() {
    if (IS_51JOB) return location.hostname === "jobs.51job.com" && /\/[^/]+\/[^/]+\.html/.test(location.pathname);
    return IS_ZHAOPIN ? location.pathname.includes("/jobdetail/") : location.pathname.includes("/job_detail/");
  }

  /**
   * 解析 URL 模式并分发内容脚本入口。
  */
  async function init() {
    ensurePanel();
    const params = new URLSearchParams(location.hash.replace(/^#/, ""));
    const auto = params.get("jobbot_auto");
    if (IS_51JOB && location.pathname.includes("applysuccess.php")) {
      await job51ApplySuccess();
      return;
    }
    if (auto === "dump") {
      setStatus("导出页面 HTML…");
      await sleep(2500);
      await downloadHtml();
      return;
    }
    if (auto === "auto_plan") {
      if (isSearchPage()) {
        await autoPlan(new URLSearchParams(location.hash.replace(/^#/, "")));
        return;
      }
    }
    if (auto === "auto_send" && (isDetailPage() || (IS_51JOB && isSearchPage()))) {
      await autoSendInit(new URLSearchParams(location.hash.replace(/^#/, "")));
      return;
    }
    if (auto === "auto_preview" && isDetailPage()) {
      await autoPreviewInit(new URLSearchParams(location.hash.replace(/^#/, "")));
      return;
    }
    if (auto === "modal_probe" && isDetailPage()) {
      await modalProbe();
      return;
    }
    if (IS_ZHAOPIN && location.hostname === "i.zhaopin.com" && location.pathname.startsWith("/im")) {
      await zhaopinChatResume();
      return;
    }
    if (location.pathname.includes("/web/geek/chat")) {
      if (auto === "chat_dump") {
        setStatus("导出聊天页 HTML…");
        await sleep(3000);
        await downloadHtml();
        return;
      }
      if (auto === "chat_send") {
        await chrome.storage.local.remove("chatDumpRequested");
        await chatSend(jobFromHash());
        return;
      }
      if (auto === "chat_send_text") {
        const params = new URLSearchParams(location.hash.replace(/^#/, ""));
        const greeting = params.get("jobbot_greeting") || "";
        if (!greeting) {
          setStatus("缺少 jobbot_greeting");
          return;
        }
        await chrome.storage.local.remove("chatDumpRequested");
        await chatSend(jobFromHash(), greeting);
        return;
      }
      if (auto === "chat_select_dump") {
        await chatSelectDump();
        return;
      }
      if (auto === "chat_input_probe") {
        await chatInputProbe();
        return;
      }
      if (auto === "chat_resend") {
        await chatResend();
        return;
      }
      await handleChatPage();
      return;
    }
    if (
      auto === "plan" ||
      auto === "send" ||
      auto === "chatdump" ||
      auto === "resume_chat" ||
      auto === "resume_chat_dump"
    ) {
      if (isSearchPage()) {
        await runAuto(auto);
        return;
      }
    }
    setStatus("待命");
  }

  init().catch(/**
    * 捕获异步失败并执行降级或记录处理。
    * @param {Error} error 捕获到的错误对象。
    */ (error) => {
    console.error(error);
    try {
      setStatus(`错误：${error}`);
    } catch (_) {}
    // 只进 console 的失败等于没失败——我读不到磁盘以外的东西，你只能手抄报错
    //（18:18 那场就是这么停在 `cards-ok` 上、`active` 再没人置回 false 的）。
    try {
      chrome.storage.local.set({
        jobbotLastError: {
          at: new Date().toISOString(),
          extVersion: EXT_VERSION,
          path: location.pathname,
          error: String((error && error.stack) || error).split("\n").slice(0, 3).join(" | ").slice(0, 400),
        },
      });
    } catch (_) {}
  });
})();
