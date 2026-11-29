/**
 * @file 扩展后台服务工作线程：桥接地址、AI 任务、页面脚本注入与文件下载。
 */

importScripts("profile.js");

const DEFAULT_BRIDGE_PORT = 8765;

// BEGIN bridgeUrl
/**
 * 根据已配置端口生成本地桥接地址。
 * @param {string} path 桥接接口路径。
*/
async function bridgeUrl(path) {
  const stored = await chrome.storage.local.get("jobbotBridgePort");
  const port = Number(stored.jobbotBridgePort);
  const selected = Number.isInteger(port) && port >= 1 && port <= 65535 ? port : DEFAULT_BRIDGE_PORT;
  return `http://127.0.0.1:${selected}${path}`;
}
// END bridgeUrl

/**
 * 向本地桥接补记一条已发送台账，失败时不影响发送结果。
 * @param {object} body 需要补记的发送台账数据。
*/
async function markSent(body) {
  // 补账用的：消息已经在 BOSS 发出去了才走这里，所以任何失败都不许冒回发送流程——
  // 返回 ok=false 让 content.js 只记一行日志，不改变发送结果、也不重发。
  const controller = new AbortController();
  const timer = setTimeout(/**
    * 在定时器到期后执行回调。
    */ () => controller.abort(), 15000);
  try {
    const response = await fetch(await bridgeUrl("/mark_sent"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      signal: controller.signal,
      body: JSON.stringify(body),
    });
    return await response.json();
  } catch (error) {
    return { ok: false, error: String(error) };
  } finally {
    clearTimeout(timer);
  }
}

/**
 * 请求本地桥接对岗位执行规则评分。
 * @param {object} job 岗位信息。
*/
async function scoreJob(job) {
  const started = Date.now();
  const controller = new AbortController();
  const timer = setTimeout(/**
    * 在定时器到期后执行回调。
    */ () => controller.abort(), 30000);
  try {
    const response = await fetch(await bridgeUrl("/score"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      signal: controller.signal,
      body: JSON.stringify({ job }),
    });
    const data = await response.json();
    return { ...data, elapsed: Date.now() - started };
  } catch (error) {
    return { ok: false, error: String(error), elapsed: Date.now() - started };
  } finally {
    clearTimeout(timer);
  }
}

/**
 * 将文本内容编码为数据 URL 并触发浏览器下载。
 * @param {string} filename 下载文件名。
 * @param {string} content 需要下载的文本内容。
 * @param {string} mime 下载内容的 MIME 类型。
*/
async function download(filename, content, mime) {
  const url =
    `data:${mime || "application/json"};charset=utf-8,` + encodeURIComponent(content);
  await chrome.downloads.download({ url, filename, saveAs: false });
  return { ok: true, filename };
}

/**
 * 确保用于长时间 AI 请求的离屏文档已经创建。
*/
async function ensureOffscreen() {
  if (!(await chrome.offscreen.hasDocument())) {
    await chrome.offscreen.createDocument({
      url: "offscreen.html",
      reasons: ["WORKERS"],
      justification: "Run long local AI requests outside the service worker lifetime",
    });
  }
}

/**
 * 启动离屏 AI 请求并向消息发送方返回请求编号。
 * @param {object} message 扩展运行时消息。
 * @param {Function} sendResponse 用于回复当前消息的回调。
*/
async function startAiResult(message, sendResponse) {
  const requestId = message.requestId || `${Date.now()}-${Math.random().toString(36).slice(2)}`;
  try {
    await ensureOffscreen();
    await chrome.runtime.sendMessage({
      type: "offscreen_ai_request",
      requestId,
      endpoint: message.type,
      job: message.job,
      port: Number(message.port) || 8765,
    });
    sendResponse({ ok: true, started: true, requestId });
  } catch (error) {
    sendResponse({ ok: false, error: String(error), requestId });
  }
}

/**
 * 计算 51job 详情页导航前的随机延迟毫秒数。
 * @param {number} [minNavigationSeconds=2] 导航前最小延迟秒数。
 * @param {number} [maxNavigationSeconds=5] 导航前最大延迟秒数。
 * @param {Function} [random=Math.random] 返回 0 到 1 之间随机数的函数。
*/
function job51DetailDelayMs(minNavigationSeconds = 2, maxNavigationSeconds = 5, random = Math.random) {
  const min = Math.max(0, Number(minNavigationSeconds) || 0);
  const max = Math.max(min, Number(maxNavigationSeconds) || min);
  return Math.round((min + random() * (max - min)) * 1000);
}

/**
 * 在后台标签页加载 51job 详情并提取岗位字段。
 * @param {string} url 目标页面或接口 URL。
 * @param {number} [minNavigationSeconds=2] 导航前最小延迟秒数。
 * @param {number} [maxNavigationSeconds=5] 导航前最大延迟秒数。
*/
async function readJob51Detail(url, minNavigationSeconds = 2, maxNavigationSeconds = 5) {
  await new Promise(/**
    * 定义异步任务并由 Promise 通知完成。
    * @param {Function} resolve Promise 成功回调。
    */ (resolve) => setTimeout(resolve, job51DetailDelayMs(minNavigationSeconds, maxNavigationSeconds)));
  const tab = await chrome.tabs.create({ url, active: false });
  try {
    await new Promise(/**
      * 定义异步任务并由 Promise 通知完成。
      * @param {Function} resolve Promise 成功回调。
      * @param {Function} reject Promise 失败回调。
      */ (resolve, reject) => {
      const timer = setTimeout(/**
        * 在定时器到期后执行回调。
        */ () => {
        chrome.tabs.onUpdated.removeListener(onUpdated);
        reject(new Error("51job 详情页加载超时"));
      }, 25000);
      /**
       * 监听目标标签页更新，在加载完成时解除等待。
       * @param {number} tabId 标签页编号。
       * @param {object} info 标签页更新状态。
      */
      const onUpdated = (tabId, info) => {
        if (tabId !== tab.id || info.status !== "complete") return;
        clearTimeout(timer);
        chrome.tabs.onUpdated.removeListener(onUpdated);
        resolve();
      };
      chrome.tabs.onUpdated.addListener(onUpdated);
      chrome.tabs.get(tab.id).then(/**
        * 异步成功后执行后续处理。
        * @param {object} current 当前标签页状态。
        */ (current) => {
        if (current.status === "complete") {
          clearTimeout(timer);
          chrome.tabs.onUpdated.removeListener(onUpdated);
          resolve();
        }
      });
    });
    const [result] = await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      /**
       * 在详情标签页中提取职位标题、公司、薪资、地区和描述。
      */
      func: async () => {
        /**
         * 读取选择器对应元素的文本并压缩空白。
         * @param {string} selector CSS 选择器。
        */
        const clean = (selector) => (document.querySelector(selector)?.textContent || "")
          .replace(/\s+/g, " ").trim();
        const deadline = Date.now() + 15000;
        let description = clean(".bmsg.job_msg");
        while (!description && Date.now() < deadline) {
          await new Promise(/**
            * 定义异步任务并由 Promise 通知完成。
            * @param {Function} resolve Promise 成功回调。
            */ (resolve) => setTimeout(resolve, 500));
          description = clean(".bmsg.job_msg");
        }
        return {
          title: clean("h1"),
          company: clean(".company-name, .cname"),
          salary: clean(".jTitle strong"),
          area: clean(".msg .type_2"),
          description,
        };
      },
    });
    return { ok: true, ...result.result };
  } finally {
    await chrome.tabs.remove(tab.id).catch(/**
      * 捕获异步失败并执行降级或记录处理。
      */ () => {});
  }
}

chrome.runtime.onMessage.addListener(/**
  * 分发扩展运行时消息并返回请求接收状态。
  * @param {object} message 扩展运行时消息。
  * @param {object} sender 消息发送方上下文。
  * @param {Function} sendResponse 用于回复当前消息的回调。
  */ (message, sender, sendResponse) => {
  if (message.type === "offscreen_ai_result") {
    chrome.storage.local.set({
      [`jobbotAiResult:${message.requestId}`]: { ...message.result, done: true },
    }).then(/**
      * 异步成功后执行后续处理。
      */ () => sendResponse({ ok: true }))
      .catch(/**
        * 捕获异步失败并执行降级或记录处理。
        * @param {Error} error 捕获到的错误对象。
        */ (error) => sendResponse({ ok: false, error: String(error) }));
    return true;
  }
  if (message.type === "ai_greeting" || message.type === "ai_score") {
    startAiResult(message, sendResponse);
    return true;
  }
  if (message.type === "ensure_offscreen") {
    ensureOffscreen()
      .then(/**
        * 异步成功后执行后续处理。
        */ () => sendResponse({ ok: true }))
      .catch(/**
        * 捕获异步失败并执行降级或记录处理。
        * @param {Error} error 捕获到的错误对象。
        */ (error) => sendResponse({ ok: false, error: String(error) }));
    return true;
  }
  if (message.type === "zhaopin_extract") {
    const tabId = sender.tab && sender.tab.id;
    if (tabId === undefined) {
      sendResponse({ ok: false, error: "missing tab id" });
      return false;
    }
    chrome.scripting.executeScript({ target: { tabId }, world: "MAIN", files: ["zhaopin.js"] })
      .then(/**
        * 异步成功后执行后续处理。
        */ () => sendResponse({ ok: true }))
      .catch(/**
        * 捕获异步失败并执行降级或记录处理。
        * @param {Error} error 捕获到的错误对象。
        */ (error) => sendResponse({ ok: false, error: String(error) }));
    return true;
  }
  if (message.type === "job51_read_detail") {
    readJob51Detail(message.url, message.minNavigationSeconds, message.maxNavigationSeconds)
      .then(sendResponse)
      .catch(/**
        * 捕获异步失败并执行降级或记录处理。
        * @param {Error} error 捕获到的错误对象。
        */ (error) => sendResponse({ ok: false, error: String(error) }));
    return true;
  }
  if (message.type === "score_job") {
    ensureOffscreen()
      .then(/**
        * 异步成功后执行后续处理。
        */ () => scoreJob(message.job))
      .then(sendResponse)
      .catch(/**
        * 捕获异步失败并执行降级或记录处理。
        * @param {Error} error 捕获到的错误对象。
        */ (error) => sendResponse({ ok: false, error: String(error) }));
    return true;
  }
  if (message.type === "mark_sent") {
    markSent(message.body).then(sendResponse);
    return true;
  }
  if (message.type === "download") {
    download(message.filename, message.content, message.mime).then(sendResponse);
    return true;
  }
  return false;
});
