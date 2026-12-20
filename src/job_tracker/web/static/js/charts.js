// The analytics charts. Each has a table view under it, so no number depends on colour.

import { $, el, svg } from "./dom.js";
import { fmtDay, label, pct, plural, sourceName } from "./format.js";
import { withTip } from "./tooltip.js";

// The weekly chart's geometry, in SVG units.
const WEEKLY = {
  minWidth: 320,
  padding: 34,
  height: 210,
  left: 28,
  bottom: 22,
  top: 8,
  maxBar: 36,
};
const CORNER = 4; // rounded data ends
const GAP = 2; // surface gap between stacked segments

// -- frame -------------------------------------------------------------------------------

function chartFrame(id, title, sub, body, table) {
  const fig = $(id);
  fig.replaceChildren(
    el("figcaption", { text: title }),
    el("p", { class: "sub", text: sub }),
    body,
  );
  if (table) fig.append(el("details", {}, el("summary", { text: "Show as table" }), table));
}

function dataTable(head, rows) {
  return el(
    "table",
    {},
    el(
      "thead",
      {},
      el(
        "tr",
        {},
        head.map((h) => el("th", { text: h })),
      ),
    ),
    el(
      "tbody",
      {},
      rows.map((r) =>
        el(
          "tr",
          {},
          r.map((c) => el("td", { text: c })),
        ),
      ),
    ),
  );
}

const empty = (text) => el("p", { class: "empty", text });

// -- applications per week: stacked columns ------------------------------------------------

export function renderWeekly(analytics) {
  const periods = analytics.by_period;
  const title = "Applications per week";
  if (!periods.length) {
    chartFrame("weekly", title, "", empty("No applications sent yet"));
    return;
  }
  const legend = el(
    "ul",
    { class: "legend small" },
    el("li", {}, el("span", { class: "swatch s1" }), "replied"),
    el("li", {}, el("span", { class: "swatch rest" }), "no reply yet"),
  );
  chartFrame(
    "weekly",
    title,
    "By the week they were sent",
    el("div", {}, legend, weeklyChart(periods)),
    dataTable(
      ["Week of", "Sent", "Replied", "Reply rate"],
      periods.map((p) => [fmtDay(p.key), p.applied, p.responded, pct(p.response_rate)]),
    ),
  );
}

function weeklyChart(periods) {
  const { left, top, bottom, height: H } = WEEKLY;
  const W = Math.max(WEEKLY.minWidth, Math.round($("weekly").clientWidth - WEEKLY.padding));
  const max = Math.max(...periods.map((p) => p.applied), 1);
  const step = niceStep(max);
  const yMax = Math.ceil(max / step) * step;
  const plotH = H - bottom - top;
  const y = (v) => top + plotH - (v / yMax) * plotH;
  const slot = (W - left) / periods.length;
  const barW = Math.min(WEEKLY.maxBar, slot * 0.6);
  const root = svg("svg", {
    viewBox: `0 0 ${W} ${H}`,
    role: "img",
    "aria-label": "Applications sent per week, split by whether they got a reply",
  });
  for (let v = 0; v <= yMax; v += step) {
    root.append(
      svg("line", { class: v ? "gridline" : "baseline", x1: left, x2: W, y1: y(v), y2: y(v) }),
    );
    root.append(svg("text", { x: left - 6, y: y(v) + 4, "text-anchor": "end" }, v));
  }
  periods.forEach((p, i) => {
    const x = left + slot * i + (slot - barW) / 2;
    root.append(weeklyBar(p, x, barW, y));
    const hit = svg("rect", {
      x: left + slot * i,
      y: top,
      width: slot,
      height: plotH,
      fill: "transparent",
    });
    root.append(
      withTip(hit, `Week of ${fmtDay(p.key)}`, [
        `${p.applied} sent`,
        `${p.responded} replied (${pct(p.response_rate)})`,
      ]),
    );
    if (periods.length <= 12 || i % 2 === 0) {
      root.append(
        svg("text", { x: x + barW / 2, y: H - 6, "text-anchor": "middle" }, fmtDay(p.key)),
      );
    }
  });
  return root;
}

// Replied anchored to the baseline, the rest (no reply) on top, a surface gap between.
function weeklyBar(period, x, width, y) {
  const replied = period.responded;
  const rest = period.applied - replied;
  const bar = svg("g");
  if (rest > 0) {
    const yTop = y(period.applied);
    const height = y(replied) - yTop - (replied ? GAP : 0);
    bar.append(roundTop(x, yTop, width, Math.max(height, 1), "var(--rest)"));
  }
  if (replied > 0) {
    const yTop = y(replied);
    bar.append(
      rest > 0
        ? svg("rect", { x, y: yTop, width, height: y(0) - yTop, fill: "var(--series-1)" })
        : roundTop(x, yTop, width, y(0) - yTop, "var(--series-1)"),
    );
  }
  return bar;
}

// A rectangle (x, y, w, h in SVG units) with its top corners rounded.
function roundTop(x, y, w, h, fill) {
  const radius = Math.min(CORNER, w / 2, h);
  const path =
    `M${x},${y + h} V${y + radius} Q${x},${y} ${x + radius},${y} ` +
    `H${x + w - radius} Q${x + w},${y} ${x + w},${y + radius} V${y + h} Z`;
  return svg("path", { d: path, fill });
}

// A round axis step giving at most five gridlines.
function niceStep(max) {
  for (const s of [1, 2, 5, 10, 20, 50, 100]) if (max / s <= 5) return s;
  return 200;
}

// -- horizontal bar lists --------------------------------------------------------------------

function barList(rows) {
  const max = Math.max(...rows.map((r) => r.value), 0) || 1;
  return el(
    "ul",
    { class: "bars" },
    rows.map((r) => {
      const fill = el("div", { class: "fill" });
      fill.style.width = `${(r.value / max) * 100}%`;
      return withTip(
        el(
          "li",
          {},
          el("span", { class: "name", text: r.name, title: r.name }),
          el("div", { class: "track" }, fill),
          el("span", { class: "val" }, el("b", { text: r.shown }), r.note ? ` ${r.note}` : ""),
        ),
        r.name,
        r.tip,
      );
    }),
  );
}

function barChart(id, title, sub, rows, emptyText, table) {
  chartFrame(
    id,
    title,
    sub,
    rows.length ? barList(rows) : empty(emptyText),
    rows.length ? table : null,
  );
}

export function renderSources(analytics) {
  const groups = [
    ...analytics.by_source.filter((g) => g.applied > 0).map((g) => [sourceName(g.key), g]),
    ...analytics.by_tag.filter((g) => g.applied > 0).map((g) => [`#${g.key}`, g]),
  ];
  const rows = groups.map(([name, g]) => ({
    name,
    value: g.response_rate,
    shown: pct(g.response_rate),
    note: `· ${g.responded} of ${g.applied}`,
    tip: [`${g.applied} sent, ${g.responded} replied`, `${g.interviews} reached an interview`],
  }));
  barChart(
    "sources",
    "Reply rate by source and tag",
    "Small groups swing a lot: mind the counts",
    rows,
    "No applications sent yet",
    dataTable(
      ["Group", "Sent", "Replied", "Reply rate"],
      groups.map(([name, g]) => [name, g.applied, g.responded, pct(g.response_rate)]),
    ),
  );
}

export function renderRejections(analytics) {
  const entries = Object.entries(analytics.rejections_by_stage).sort((a, b) => b[1] - a[1]);
  const total = entries.reduce((n, [, c]) => n + c, 0);
  const stageName = (s) =>
    s === "applied" ? "On the CV" : s === "unknown" ? "Unknown" : `After ${label(s).toLowerCase()}`;
  const rows = entries.map(([stage, count]) => ({
    name: stageName(stage),
    value: count,
    shown: count,
    note: `· ${pct(count / total)}`,
    tip: [`${plural(count, "rejection")} of ${total}`],
  }));
  barChart(
    "rejections",
    "Where rejections come",
    total ? plural(total, "rejection") : "",
    rows,
    "No rejections so far",
    dataTable(
      ["Stage", "Rejections"],
      entries.map(([s, c]) => [stageName(s), c]),
    ),
  );
}

// ``stages``: the steps of the process, in order, as the board has them.
export function renderStages(analytics, stages) {
  const entries = stages
    .filter((s) => analytics.days_in_stage[s]?.count)
    .map((s) => [s, analytics.days_in_stage[s]]);
  const rows = entries.map(([stage, days]) => ({
    name: label(stage),
    value: days.median_days,
    shown: `${days.median_days} d`,
    note: `· ${plural(days.count, "move")}`,
    tip: [
      `median ${days.median_days} days`,
      `from ${days.min_days} to ${days.max_days} days`,
      `based on ${plural(days.count, "application")}`,
    ],
  }));
  barChart(
    "stages",
    "Time in each stage",
    "Median days before moving on",
    rows,
    "No stage changes yet",
    dataTable(
      ["Stage", "Median days", "Min", "Max", "Based on"],
      entries.map(([s, days]) => [
        label(s),
        days.median_days,
        days.min_days,
        days.max_days,
        days.count,
      ]),
    ),
  );
}
