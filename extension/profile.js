/**
 * @file 扩展候选人档案占位；运行 jobbot sync-profile 后由当前工作区配置生成。
 */

/**
 * 挂载未配置标记，防止扩展误用其他用户的简历。
 * @param {object} root 接收全局对象的扩展环境。
 */
(function (root) {
  root.JOBBOT_PROFILE = {
    configured: false,
    error: "请先运行 jobbot sync-profile，从 config/profile.yaml 生成本使用者档案",
  };
})(typeof self !== "undefined" ? self : window);
