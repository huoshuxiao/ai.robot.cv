chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (message.type !== "offscreen_ai_request") return false;
  (async () => {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 3600000);
    let result;
    try {
      const port = Number(message.port) || 8765;
      const response = await fetch(`http://127.0.0.1:${port}/${message.endpoint}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal: controller.signal,
        body: JSON.stringify({ job: message.job }),
      });
      result = await response.json();
    } catch (error) {
      result = { ok: false, error: String(error) };
    } finally {
      clearTimeout(timer);
    }
    await chrome.runtime.sendMessage({
      type: "offscreen_ai_result",
      requestId: message.requestId,
      result,
    });
  })();
  sendResponse({ ok: true });
  return false;
});
