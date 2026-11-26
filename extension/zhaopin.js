(function () {
  if (window.__jobbotZhaopinLoaded) return;
  window.__jobbotZhaopinLoaded = true;

  window.addEventListener("jobbot:zhaopin-prechat", (event) => {
    const requestId = event.detail && event.detail.requestId;
    const jobId = String((event.detail && event.detail.jobId) || "");
    let result = { requestId, ok: false, error: "职位页状态尚未加载" };
    try {
      const initial = window.__INITIAL_STATE__;
      const job = initial && initial.jobDetail && initial.jobDetail.detailedPosition;
      if (!job || String(job.positionId) !== jobId || !window.zpWidget) {
        result.error = "职位页会话字段与目标岗位不匹配";
      } else {
        const staff = job.staff || {};
        window.zpWidget.postMessage(
          { widgetName: "job-apply", eventName: "preChat", id: "job-apply-button" },
          {
            cityIds: [job.cityId],
            jobNumbers: [job.number],
            batched: false,
            pageCode: 602,
            rootOrgId: job.companyRootId,
            staffId: staff.id,
            jobId: job.positionId,
            jobTitle: job.name,
            companyId: job.companyId,
            isBeforeChat: !job.hasAppliedPosition,
            isShowAttachmentSelect: false,
            extraReportData: Object.assign(
              { funczone: 402001, is_RPO: Number(job.rpoProxy), hr_list: [staff.id] },
              initial.reportData || {}
            ),
            extraApplyParams: {},
            actionId: (initial.reportData || {}).preactionid,
            refer: initial.passportWidgetRefer,
            jobSource: "RECOMMENDATION",
            jobTypeCode: job.subJobTypeLevel,
            isBlueCreateResume: true,
          }
        );
        result = { requestId, ok: true };
      }
    } catch (error) {
      result = { requestId, ok: false, error: String(error) };
    }
    window.dispatchEvent(new CustomEvent("jobbot:zhaopin-prechat-result", { detail: result }));
  });

  function syncCards() {
    for (const card of document.querySelectorAll(".job-card")) {
      const job = card.__vue__ && card.__vue__.job;
      if (!job) continue;
      const base = (job.jobDetailData && job.jobDetailData.position && job.jobDetailData.position.base) || {};
      const desc = (job.jobDetailData && job.jobDetailData.position && job.jobDetailData.position.desc) || {};
      const id = String(job.jobId || base.positionNumber || "");
      let address = job.workCity || "";
      try {
        address = JSON.parse(job.cardCustomJson || "{}").address || address;
      } catch (_) {}
      card.setAttribute("data-jobbot-job", JSON.stringify({
        id,
        url: job.positionURL || job.positionUrl || (id ? `https://www.zhaopin.com/jobdetail/${id}.htm` : ""),
        title: job.name || base.positionName || "",
        company: job.companyName || "",
        salary: job.salaryReal || job.salary60 || base.salary || "",
        area: address,
        tags: Array.from(new Set([...(job.jobSkillTags || []), ...(desc.labels || [])])),
        description: desc.description || job.jobDescription || "",
        alreadyChat: Boolean(job.hasAppliedPosition),
      }));
    }
  }

  syncCards();
  const observer = new MutationObserver(syncCards);
  observer.observe(document.documentElement, { childList: true, subtree: true });
  window.setInterval(syncCards, 1000);
})();
