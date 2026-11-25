(function () {
  if (window.__jobbotZhaopinLoaded) return;
  window.__jobbotZhaopinLoaded = true;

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
