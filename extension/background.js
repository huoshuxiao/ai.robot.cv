importScripts("profile.js");

const DEFAULT_BRIDGE_PORT = 8765;

// BEGIN bridgeUrl
async function bridgeUrl(path) {
  const stored = await chrome.storage.local.get("jobbotBridgePort");
  const port = Number(stored.jobbotBridgePort);
  const selected = Number.isInteger(port) && port >= 1 && port <= 65535 ? port : DEFAULT_BRIDGE_PORT;
  return `http://127.0.0.1:${selected}${path}`;
}
// END bridgeUrl

async function markSent(body) {
  // 补账用的：消息已经在 BOSS 发出去了才走这里，所以任何失败都不许冒回发送流程——
  // 返回 ok=false 让 content.js 只记一行日志，不改变发送结果、也不重发。
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 15000);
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

async function scoreJob(job) {
  const started = Date.now();
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 30000);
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

async function download(filename, content, mime) {
  const url =
    `data:${mime || "application/json"};charset=utf-8,` + encodeURIComponent(content);
  await chrome.downloads.download({ url, filename, saveAs: false });
  return { ok: true, filename };
}

async function ensureOffscreen() {
  if (!(await chrome.offscreen.hasDocument())) {
    await chrome.offscreen.createDocument({
      url: "offscreen.html",
      reasons: ["WORKERS"],
      justification: "Run long local AI requests outside the service worker lifetime",
    });
  }
}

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

function job51DetailDelayMs(minNavigationSeconds = 2, maxNavigationSeconds = 5, random = Math.random) {
  const min = Math.max(0, Number(minNavigationSeconds) || 0);
  const max = Math.max(min, Number(maxNavigationSeconds) || min);
  return Math.round((min + random() * (max - min)) * 1000);
}

async function readJob51Detail(url, minNavigationSeconds = 2, maxNavigationSeconds = 5) {
  await new Promise((resolve) => setTimeout(resolve, job51DetailDelayMs(minNavigationSeconds, maxNavigationSeconds)));
  const tab = await chrome.tabs.create({ url, active: false });
  try {
    await new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        chrome.tabs.onUpdated.removeListener(onUpdated);
        reject(new Error("51job 详情页加载超时"));
      }, 25000);
      const onUpdated = (tabId, info) => {
        if (tabId !== tab.id || info.status !== "complete") return;
        clearTimeout(timer);
        chrome.tabs.onUpdated.removeListener(onUpdated);
        resolve();
      };
      chrome.tabs.onUpdated.addListener(onUpdated);
      chrome.tabs.get(tab.id).then((current) => {
        if (current.status === "complete") {
          clearTimeout(timer);
          chrome.tabs.onUpdated.removeListener(onUpdated);
          resolve();
        }
      });
    });
    const [result] = await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      func: async () => {
        const clean = (selector) => (document.querySelector(selector)?.textContent || "")
          .replace(/\s+/g, " ").trim();
        const deadline = Date.now() + 15000;
        let description = clean(".bmsg.job_msg");
        while (!description && Date.now() < deadline) {
          await new Promise((resolve) => setTimeout(resolve, 500));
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
    await chrome.tabs.remove(tab.id).catch(() => {});
  }
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (message.type === "offscreen_ai_result") {
    chrome.storage.local.set({
      [`jobbotAiResult:${message.requestId}`]: { ...message.result, done: true },
    }).then(() => sendResponse({ ok: true }))
      .catch((error) => sendResponse({ ok: false, error: String(error) }));
    return true;
  }
  if (message.type === "ai_greeting" || message.type === "ai_score") {
    startAiResult(message, sendResponse);
    return true;
  }
  if (message.type === "ensure_offscreen") {
    ensureOffscreen()
      .then(() => sendResponse({ ok: true }))
      .catch((error) => sendResponse({ ok: false, error: String(error) }));
    return true;
  }
  if (message.type === "zhaopin_extract") {
    const tabId = sender.tab && sender.tab.id;
    if (tabId === undefined) {
      sendResponse({ ok: false, error: "missing tab id" });
      return false;
    }
    chrome.scripting.executeScript({ target: { tabId }, world: "MAIN", files: ["zhaopin.js"] })
      .then(() => sendResponse({ ok: true }))
      .catch((error) => sendResponse({ ok: false, error: String(error) }));
    return true;
  }
  if (message.type === "job51_read_detail") {
    readJob51Detail(message.url, message.minNavigationSeconds, message.maxNavigationSeconds)
      .then(sendResponse)
      .catch((error) => sendResponse({ ok: false, error: String(error) }));
    return true;
  }
  if (message.type === "score_job") {
    ensureOffscreen()
      .then(() => scoreJob(message.job))
      .then(sendResponse)
      .catch((error) => sendResponse({ ok: false, error: String(error) }));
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
