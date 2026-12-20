// The dashboard page. It only draws: which statuses are columns, how quiet is too quiet and
// where a card may move all come from the server, so the rules live in one place.

import { onChange } from "./actions.js";
import { fetchDashboard } from "./api.js";
import { renderBoard } from "./board.js";
import { renderRejections, renderSources, renderStages, renderWeekly } from "./charts.js";
import { $ } from "./dom.js";
import { isDragging } from "./drag.js";
import { initDrawer } from "./drawer.js";
import { fmtLongDay, fmtTime } from "./format.js";
import { renderKpis, renderToday } from "./summary.js";

// Changes made by talking to the assistant show up without reloading.
const REFRESH_MS = 30000;
const RESIZE_SETTLE_MS = 150;

let lastAnalytics = null;

async function load() {
  try {
    const data = await fetchDashboard();
    render(data);
    $("error").hidden = true;
    $("updated").textContent = `Updated ${fmtTime(new Date())}`;
  } catch (err) {
    $("error").textContent =
      `Could not load the data: ${err.message}. Is the dashboard still running?`;
    $("error").hidden = false;
  }
}

function render({ demo, read_only: readOnly, summary, board, analytics }) {
  $("demo").hidden = !demo;
  $("drag-hint").hidden = readOnly;
  $("today").textContent = fmtLongDay(summary.today);
  renderKpis(analytics, summary);
  renderToday(summary);
  renderBoard(board, summary.today);
  lastAnalytics = analytics;
  renderWeekly(analytics);
  renderSources(analytics);
  renderRejections(analytics);
  renderStages(analytics, board.columns);
}

let resizeTimer = 0;
window.addEventListener("resize", () => {
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(() => {
    if (lastAnalytics) renderWeekly(lastAnalytics);
  }, RESIZE_SETTLE_MS);
});
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) load();
});
setInterval(() => {
  if (!document.hidden && !isDragging()) load();
}, REFRESH_MS);

onChange(load);
initDrawer();
load();
