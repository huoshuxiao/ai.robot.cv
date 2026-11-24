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

async function aiScore(job) {
  const started = Date.now();
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 2060000);
  try {
    const response = await fetch(await bridgeUrl("/ai_score"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      signal: controller.signal,
      body: JSON.stringify({ job }),
    });
    const data = await response.json();
    return { ...data, elapsed: data.elapsed ?? (Date.now() - started) / 1000 };
  } catch (error) {
    return { ok: false, error: String(error), ai_applied: false, elapsed: (Date.now() - started) / 1000 };
  } finally {
    clearTimeout(timer);
  }
}

async function aiGreeting(job) {
  const started = Date.now();
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 2060000);
  try {
    const response = await fetch(await bridgeUrl("/ai_greeting"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      signal: controller.signal,
      body: JSON.stringify({ job }),
    });
    const data = await response.json();
    if (!response.ok || !data.ok) {
      // A 档（11-16 用户选）：模板回退时桥给的是 ok:false + 正文（source=template）。
      // 以前这里只回 error，把正文丢了 ⇒ content.js 判 greeting-null、整条候选不进 results，
      // 五道守卫每判回一条模板就少一个可发候选。现在把正文/来源/分数原样透传，让扩展自己决定。
      return {
        ok: false,
        error: data.error || `bridge HTTP ${response.status}`,
        greeting: data.greeting || "",
        source: data.source || "",
        score: data.score,
        minScore: data.min_score,
        passed: data.passed,
        risks: data.risks || [],
        reject_reason: data.reject_reason || "",
        elapsed: Date.now() - started,
      };
    }
    return {
      ok: true,
      greeting: data.greeting,
      source: data.source,
      score: data.score,
      minScore: data.min_score,
      passed: data.passed,
      risks: data.risks || [],
      elapsed: Date.now() - started,
    };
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

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (message.type === "ai_greeting") {
    aiGreeting(message.job).then(sendResponse);
    return true;
  }
  if (message.type === "score_job") {
    scoreJob(message.job).then(sendResponse);
    return true;
  }
  if (message.type === "ai_score") {
    aiScore(message.job).then(sendResponse);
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
