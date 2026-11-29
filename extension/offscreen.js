/**
 * @file 离屏文档：在服务工作线程生命周期之外执行长时间本地 AI 请求。
 */

chrome.runtime.onMessage.addListener(/**
  * 分发扩展运行时消息并返回请求接收状态。
  * @param {object} message 扩展运行时消息。
  * @param {object} _sender 消息发送方上下文（本脚本未使用）。
  * @param {Function} sendResponse 用于回复当前消息的回调。
  */ (message, _sender, sendResponse) => {
  if (message.type !== "offscreen_ai_request") return false;
  (/**
    * 执行离屏 AI 请求并回传结果。
    */ async () => {
    const controller = new AbortController();
    const timer = setTimeout(/**
      * 在定时器到期后执行回调。
      */ () => controller.abort(), 3600000);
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
