/**
 * @file 候选人档案：向扩展内容脚本提供求职者基本信息、技能与经历。
 */

/**
 * 将候选人档案挂载到扩展全局对象。
 * @param {object} root 接收候选人档案的全局对象。
*/
(function (root) {
  root.JOBBOT_PROFILE = {
    name: "孙文昆",
    age: 42,
    city: "大连",
    years: 21,
    target: "Java 后端工程师",
    expected: "13-26K",
    skills: [
      "Java",
      "Spring Boot",
      "Spring Cloud",
      "微服务",
      "Oracle",
      "PostgreSQL",
      "SQL 优化",
      "Go",
      "Python",
      "Selenium",
      "GCP",
      "ETL",
    ],
    education: {
      school: "中央广播电视大学",
      degree: "本科",
      major: "计算机科学与技术",
      period: "2005-2008",
      note: "非全日制专科/本科，学信网可查，有毕业证无学位证。学历有要求时硬拦，全日制/统招 不投递简历",
    },
    languages: ["日语 N3：可读写，听说有困难", "英语：可阅读资料，听说不流利"],
    weaknesses: [
      "年龄：42 岁，部分岗位有 35 岁及以下的年龄上限",
      "学历：非全日制专科/本科，有毕业证无学位证，达不到「全日制」「须有学位」的要求",
      "外语：日语仅 N3 可读写、听说困难；英语仅可阅读资料，不能流利交流",
    ],
    summary:
      "21年Java后端开发经验，长期服务金融与通信行业客户。擅长Spring Cloud/Spring Boot微服务、" +
      "Oracle与PostgreSQL数据库开发与性能优化，主导过Oracle→PostgreSQL迁移工具和Selenium脚本维护平台。",
    highlights:
      "日本某大型银行手机银行核心模块；Oracle→PostgreSQL迁移准确率>99.97%；" +
      "Selenium脚本维护平台减少回归测试约40%工时；华为HC与MWC数字化保障系统",
    style: "专业、简洁，突出Java后端、数据库迁移与自动化工具经验；不夸大、不编造。",
  };
})(typeof self !== "undefined" ? self : window);
