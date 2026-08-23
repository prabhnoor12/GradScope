import { init as initAuth } from "./features/authentication/authentication.js";
import { init as initRuns } from "./features/runs/runs.js";
import { init as initOverview } from "./features/overview/overview.js";
import { init as initTimeline } from "./features/timeline/timeline.js";
import { init as initComparisons } from "./features/comparisons/comparisons.js";
import { init as initLeaderboards } from "./features/leaderboards/leaderboards.js";
import { init as initIssues } from "./features/issues/issues.js";
import { init as initDatasets } from "./features/datasets/datasets.js";

function initTabs() {
  document.querySelectorAll(".tab").forEach((tab) => tab.addEventListener("click", () => {
    document.querySelectorAll(".tab,.view").forEach((item) => item.classList.remove("active"));
    tab.classList.add("active");
    document.getElementById(tab.dataset.view)?.classList.add("active");
    if (tab.dataset.view === "leaderboards") window.dispatchEvent(new Event("gradscope:view-leaderboards"));
    if (tab.dataset.view === "issues") window.dispatchEvent(new Event("gradscope:view-issues"));
    if (tab.dataset.view === "admin") window.dispatchEvent(new Event("gradscope:view-admin"));
  }));
}

initAuth();
initOverview();
initTimeline();
initComparisons();
initLeaderboards();
initIssues();
initDatasets();
initTabs();
initRuns();
