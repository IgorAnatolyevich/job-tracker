"use strict";
// Read-only dashboard. Every element is built with textContent: stored text comes from
// job postings and emails and must never be interpreted as HTML.

const OPEN = ["wishlist", "applied", "screening", "interview", "offer"];
const CLOSED = ["rejected", "ghosted", "withdrawn"];
const WAITING = new Set(["applied", "screening", "interview", "offer"]);
const LABEL = {
  wishlist: "Wishlist", applied: "Applied", screening: "Screening", interview: "Interview",
  offer: "Offer", rejected: "Rejected", ghosted: "Ghosted", withdrawn: "Withdrawn",
  hr: "HR call", technical: "Technical", take_home: "Take-home", final: "Final", other: "Meeting",
  unknown: "Unknown",
};
const MEETING = {
  hr: "HR call", technical: "Technical interview", take_home: "Take-home task",
  final: "Final interview", other: "Meeting",
};
const SOURCE = {
  linkedin: "LinkedIn", greenhouse: "Greenhouse", workable: "Workable", recruitee: "Recruitee",
  other: "Company site", none: "No link",
};
const WARN_DAYS = 7;
const CRIT_DAYS = 14;
const SVG = "http://www.w3.org/2000/svg";

const $ = (id) => document.getElementById(id);

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === undefined || value === null || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

function svg(tag, attrs = {}) {
  const node = document.createElementNS(SVG, tag);
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
  return node;
}

const label = (key) => LABEL[key] || key;
const pct = (x) => `${Math.round(x * 100)}%`;
const plural = (n, word, many = `${word}s`) => `${n} ${n === 1 ? word : many}`;
const parseDay = (iso) => new Date(`${iso}T00:00:00`);
const fmtDay = (iso) =>
  parseDay(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short" });
const fmtDateTime = (iso) =>
  new Date(iso).toLocaleString("en-GB", {
    weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit",
  });

function whenLabel(iso, today) {
  const at = new Date(iso);
  const days = Math.round((parseDay(iso.slice(0, 10)) - parseDay(today)) / 86400000);
  const time = at.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
  if (days === 0) return `today ${time}`;
  if (days === 1) return `tomorrow ${time}`;
  if (days === -1) return `yesterday ${time}`;
  return fmtDateTime(iso);
}

function safeUrl(url) {
  try {
    const parsed = new URL(url);
    return parsed.protocol === "https:" || parsed.protocol === "http:" ? parsed.href : null;
  } catch {
    return null;
  }
}

// -- tooltip --------------------------------------------------------------------------

const tooltip = $("tooltip");
function showTip(event, title, lines) {
  tooltip.replaceChildren(el("b", { text: title }), ...lines.map((l) => el("div", { text: l })));
  tooltip.hidden = false;
  const pad = 12;
  const { innerWidth: w, innerHeight: h } = window;
  const rect = tooltip.getBoundingClientRect();
  tooltip.style.left = `${Math.min(event.clientX + pad, w - rect.width - pad)}px`;
  tooltip.style.top = `${Math.min(event.clientY + pad, h - rect.height - pad)}px`;
}
const hideTip = () => { tooltip.hidden = true; };

// -- sections ---------------------------------------------------------------------------

function renderKpis(analytics, summary) {
  const t = analytics.total;
  const waiting = analytics.awaiting_reply;
  const firstReply = analytics.first_response_days;
  const tiles = [
    ["Sent", t.applied, analytics.wishlist ? `${analytics.wishlist} on the wishlist` : ""],
    ["Reply rate", t.applied ? pct(t.response_rate) : "–", `${t.responded} of ${t.applied} replied`],
    ["Interviews", t.interviews, `${plural(t.offers, "offer")}`],
    ["Waiting for reply", summary.waiting_for_reply,
      waiting.median_days === null ? "" : `median ${waiting.median_days} days so far`],
    ["First reply", firstReply.median_days === null ? "–" : `${firstReply.median_days} d`,
      firstReply.count ? `median of ${plural(firstReply.count, "reply", "replies")}` : "no replies yet"],
  ];
  $("kpis").replaceChildren(
    ...tiles.map(([name, value, sub]) =>
      el("div", { class: "card kpi" },
        el("div", { class: "label", text: name }),
        el("div", { class: "value", text: value }),
        el("div", { class: "sub", text: sub })))
  );
}

function todoList(title, items, empty) {
  return el("div", { class: "card todo" },
    el("h3", { text: title }),
    el("ul", {}, items.length ? items : [el("li", { class: "empty", text: empty })]));
}

function todoItem(appId, who, what) {
  return el("li", { tabindex: "0", onclick: () => openApp(appId),
    onkeydown: (e) => { if (e.key === "Enter") openApp(appId); } },
  el("span", { class: "who", text: who }), el("span", { class: "muted", text: ` · ${what}` }));
}

function renderToday(summary) {
  const today = summary.today;
  const soon = summary.interviews_soon.map((i) =>
    todoItem(i.interview.application_id, i.company,
      `${label(i.interview.kind)} ${whenLabel(i.interview.scheduled_at, today)}`));
  const record = summary.interviews_to_record.map((i) =>
    todoItem(i.interview.application_id, i.company,
      `${label(i.interview.kind)} ${whenLabel(i.interview.scheduled_at, today)}: how did it go?`));
  const follow = summary.follow_ups_due.map((a) =>
    todoItem(a.id, a.company, `follow up (due ${fmtDay(a.follow_up_on)})`));
  $("todo").replaceChildren(
    todoList("Interviews today and tomorrow", soon, "Nothing scheduled"),
    todoList("Interviews to write down", record, "All recorded"),
    todoList(`Follow-ups due (${follow.length})`, follow, "Nothing due"),
  );
}

function card(item, today) {
  const app = item.application;
  // A booked interview is not silence, whatever the date of the last status change.
  const level = WAITING.has(app.status) && !item.next_interview
    ? item.quiet_days >= CRIT_DAYS ? "crit" : item.quiet_days >= WARN_DAYS ? "warn" : ""
    : "";
  const meta = [];
  if (item.next_interview) {
    meta.push(el("span", { class: "next",
      text: `${label(item.next_interview.kind)} ${whenLabel(item.next_interview.scheduled_at, today)}` }));
  }
  if (WAITING.has(app.status) && !item.next_interview) {
    const icon = level === "crit" ? "▲ " : level === "warn" ? "● " : "";
    meta.push(el("span", { class: "age", text: `${icon}${item.quiet_days} d quiet`,
      title: `No news since ${fmtDay(item.last_activity)}` }));
  } else if (item.next_interview) {
    // the interview line above says enough
  } else if (app.status === "wishlist") {
    meta.push(el("span", { text: "not sent yet" }));
  } else {
    meta.push(el("span", { text: `${label(app.status)} ${fmtDay(item.last_activity)}` }));
  }
  for (const tag of app.tags) meta.push(el("span", { class: "tag", text: tag }));
  return el("button", { class: `app ${level}`, type: "button", onclick: () => openApp(app.id) },
    el("div", { class: "company", text: app.company }),
    el("div", { class: "role", text: app.role }),
    el("div", { class: "meta" }, meta));
}

function renderBoard(board, today) {
  const byStatus = Object.fromEntries([...OPEN, ...CLOSED].map((s) => [s, []]));
  for (const item of board.items) byStatus[item.application.status]?.push(item);
  // Quietest first in the waiting columns; the wishlist and offers by name.
  for (const s of OPEN) {
    if (!WAITING.has(s)) byStatus[s].sort((a, b) => a.application.company.localeCompare(b.application.company));
  }
  $("board").replaceChildren(
    ...OPEN.map((s) =>
      el("div", { class: "column" },
        el("h3", {}, label(s), el("span", { class: "count", text: byStatus[s].length })),
        byStatus[s].map((item) => card(item, today))))
  );
  const closed = CLOSED.flatMap((s) => byStatus[s])
    .sort((a, b) => b.last_activity.localeCompare(a.last_activity));
  const counts = CLOSED.filter((s) => byStatus[s].length)
    .map((s) => `${byStatus[s].length} ${label(s).toLowerCase()}`).join(", ");
  $("closed-summary").textContent = closed.length ? `Closed: ${counts}` : "Closed: none yet";
  $("closed").replaceChildren(...closed.map((item) => card(item, today)));
}

// -- charts -----------------------------------------------------------------------------

function chartFrame(id, title, sub, body, table) {
  const fig = $(id);
  fig.replaceChildren(el("figcaption", { text: title }), el("p", { class: "sub", text: sub }), body);
  if (table) {
    fig.append(el("details", {}, el("summary", { text: "Show as table" }), table));
  }
}

function dataTable(head, rows) {
  return el("table", {},
    el("thead", {}, el("tr", {}, head.map((h) => el("th", { text: h })))),
    el("tbody", {}, rows.map((r) => el("tr", {}, r.map((c) => el("td", { text: c }))))));
}

function renderWeekly(periods) {
  if (!periods.length) {
    chartFrame("weekly", "Applications per week", "", el("p", { class: "empty", text: "No applications sent yet" }));
    return;
  }
  const W = Math.max(320, Math.round($("weekly").clientWidth - 34)), H = 210, left = 28, bottom = 22, top = 8;
  const max = Math.max(...periods.map((p) => p.applied), 1);
  const step = niceStep(max);
  const yMax = Math.ceil(max / step) * step;
  const plotH = H - bottom - top;
  const slot = (W - left) / periods.length;
  const barW = Math.min(36, slot * 0.6);
  const y = (v) => top + plotH - (v / yMax) * plotH;
  const root = svg("svg", { viewBox: `0 0 ${W} ${H}`, role: "img",
    "aria-label": "Applications sent per week, split by whether they got a reply" });
  for (let v = 0; v <= yMax; v += step) {
    root.append(svg("line", { class: v ? "gridline" : "baseline", x1: left, x2: W, y1: y(v), y2: y(v) }));
    const t = svg("text", { x: left - 6, y: y(v) + 4, "text-anchor": "end" });
    t.textContent = v;
    root.append(t);
  }
  periods.forEach((p, i) => {
    const x = left + slot * i + (slot - barW) / 2;
    const replied = p.responded;
    const rest = p.applied - replied;
    const g = svg("g", {});
    // Remainder (no reply) on top, replied anchored to the baseline; 2px surface gap.
    if (rest > 0) {
      const yTop = y(p.applied);
      const h = y(replied) - yTop - (replied ? 2 : 0);
      g.append(roundTop(x, yTop, barW, Math.max(h, 1), "var(--rest)"));
    }
    if (replied > 0) {
      const yTop = y(replied);
      const shape = rest > 0
        ? svg("rect", { x, y: yTop, width: barW, height: y(0) - yTop, fill: "var(--series-1)" })
        : roundTop(x, yTop, barW, y(0) - yTop, "var(--series-1)");
      g.append(shape);
    }
    const hit = svg("rect", { x: left + slot * i, y: top, width: slot, height: plotH, fill: "transparent" });
    const week = `Week of ${fmtDay(p.key)}`;
    hit.addEventListener("mousemove", (e) =>
      showTip(e, week, [`${p.applied} sent`, `${replied} replied (${pct(p.response_rate)})`]));
    hit.addEventListener("mouseleave", hideTip);
    g.append(hit);
    root.append(g);
    if (periods.length <= 12 || i % 2 === 0) {
      const t = svg("text", { x: x + barW / 2, y: H - 6, "text-anchor": "middle" });
      t.textContent = fmtDay(p.key);
      root.append(t);
    }
  });
  const legend = el("ul", { class: "legend small" },
    el("li", {}, el("span", { class: "swatch s1" }), "replied"),
    el("li", {}, el("span", { class: "swatch rest" }), "no reply yet"));
  const body = el("div", {}, legend, root);
  legend.style.marginBottom = "8px";
  chartFrame("weekly", "Applications per week", "By the week they were sent", body,
    dataTable(["Week of", "Sent", "Replied", "Reply rate"],
      periods.map((p) => [fmtDay(p.key), p.applied, p.responded, pct(p.response_rate)])));
}

function roundTop(x, y, w, h, fill) {
  const r = Math.min(4, w / 2, h);
  const d = `M${x},${y + h} V${y + r} Q${x},${y} ${x + r},${y} H${x + w - r} Q${x + w},${y} ${x + w},${y + r} V${y + h} Z`;
  return svg("path", { d, fill });
}

function niceStep(max) {
  for (const s of [1, 2, 5, 10, 20, 50, 100]) if (max / s <= 5) return s;
  return 200;
}

function barList(rows) {
  const max = Math.max(...rows.map((r) => r.value), 0) || 1;
  return el("ul", { class: "bars" }, rows.map((r) => {
    const fill = el("div", { class: "fill" });
    fill.style.width = `${(r.value / max) * 100}%`;
    const li = el("li", {},
      el("span", { class: "name", text: r.name, title: r.name }),
      el("div", { class: "track" }, fill),
      el("span", { class: "val" }, el("b", { text: r.shown }), r.note ? ` ${r.note}` : ""));
    li.addEventListener("mousemove", (e) => showTip(e, r.name, r.tip));
    li.addEventListener("mouseleave", hideTip);
    return li;
  }));
}

function renderSources(analytics) {
  const groups = analytics.by_source.filter((g) => g.applied > 0);
  const tags = analytics.by_tag.filter((g) => g.applied > 0);
  const rows = (list, prefix) => list.map((g) => ({
    name: prefix ? `#${g.key}` : SOURCE[g.key] || g.key, value: g.response_rate, shown: pct(g.response_rate),
    note: `· ${g.responded} of ${g.applied}`,
    tip: [`${g.applied} sent, ${g.responded} replied`, `${g.interviews} reached an interview`],
  }));
  const all = [...rows(groups, ""), ...rows(tags, "#")];
  chartFrame("sources", "Reply rate by source and tag", "Small groups swing a lot: mind the counts",
    all.length ? barList(all) : el("p", { class: "empty", text: "No applications sent yet" }),
    all.length ? dataTable(["Group", "Sent", "Replied", "Reply rate"],
      [...groups.map((g) => [SOURCE[g.key] || g.key, g.applied, g.responded, pct(g.response_rate)]),
        ...tags.map((g) => [`#${g.key}`, g.applied, g.responded, pct(g.response_rate)])]) : null);
}

function renderRejections(analytics) {
  const entries = Object.entries(analytics.rejections_by_stage).sort((a, b) => b[1] - a[1]);
  const total = entries.reduce((n, [, c]) => n + c, 0);
  const stageName = (s) => (s === "applied" ? "On the CV" : s === "unknown" ? "Unknown" : `After ${label(s).toLowerCase()}`);
  const rows = entries.map(([stage, count]) => ({
    name: stageName(stage), value: count, shown: count, note: `· ${pct(count / total)}`,
    tip: [`${plural(count, "rejection")} of ${total}`],
  }));
  chartFrame("rejections", "Where rejections come", total ? plural(total, "rejection") : "",
    rows.length ? barList(rows) : el("p", { class: "empty", text: "No rejections so far" }),
    rows.length ? dataTable(["Stage", "Rejections"], entries.map(([s, c]) => [stageName(s), c])) : null);
}

function renderStages(analytics) {
  const order = ["applied", "screening", "interview", "offer"];
  const entries = order.filter((s) => analytics.days_in_stage[s]?.count)
    .map((s) => [s, analytics.days_in_stage[s]]);
  const rows = entries.map(([stage, d]) => ({
    name: label(stage), value: d.median_days, shown: `${d.median_days} d`,
    note: `· ${plural(d.count, "move")}`,
    tip: [`median ${d.median_days} days`, `from ${d.min_days} to ${d.max_days} days`, `based on ${plural(d.count, "application")}`],
  }));
  chartFrame("stages", "Time in each stage", "Median days before moving on",
    rows.length ? barList(rows) : el("p", { class: "empty", text: "No stage changes yet" }),
    rows.length ? dataTable(["Stage", "Median days", "Min", "Max", "Based on"],
      entries.map(([s, d]) => [label(s), d.median_days, d.min_days, d.max_days, d.count])) : null);
}

// -- application drawer -----------------------------------------------------------------

const drawer = $("drawer");
const backdrop = $("backdrop");
let lastFocus = null;

async function openApp(id) {
  lastFocus = document.activeElement;
  const response = await fetch(`/api/applications/${id}`);
  if (!response.ok) return;
  const d = await response.json();
  const app = d.application;
  const url = app.url ? safeUrl(app.url) : null;
  const facts = [
    ["Status", el("span", { class: "status", text: label(app.status) })],
    ["Sent", app.applied_on ? fmtDay(app.applied_on) : "not yet"],
    ["Follow up", app.follow_up_on ? fmtDay(app.follow_up_on) : "–"],
    ["Source", app.source ? SOURCE[app.source] || app.source : "–"],
    ["Posting", app.posting_status === "unknown" ? "–" : app.posting_status],
    ["Tags", app.tags.length ? app.tags.join(", ") : "–"],
    ["Link", url ? el("a", { href: url, target: "_blank", rel: "noopener noreferrer", text: new URL(url).host }) : "–"],
  ];
  const events = [
    ...d.history.map((h) => ({ at: h.changed_at, kind: "status",
      text: h.from_status ? `${label(h.from_status)} → ${label(h.to_status)}` : `Added as ${label(h.to_status)}` })),
    ...d.notes.map((n) => ({ at: n.created_at, kind: "note", text: n.text })),
    ...d.interviews.map((i) => ({ at: i.scheduled_at, kind: "interview",
      text: [`${MEETING[i.kind] || "Meeting"}${i.with_whom ? ` with ${i.with_whom}` : ""} (${i.outcome})`, i.notes].filter(Boolean).join("\n") })),
  ].sort((a, b) => new Date(b.at) - new Date(a.at));
  $("drawer-body").replaceChildren(
    el("h2", { text: app.company }),
    el("p", { class: "role", text: app.role }),
    el("dl", { class: "facts" }, facts.flatMap(([k, v]) => [el("dt", { text: k }), el("dd", {}, v)])),
    el("h3", { text: "History" }),
    el("ul", { class: "timeline" }, events.map((e) =>
      el("li", { class: `ev-${e.kind}` },
        el("div", { class: "when", text: fmtDateTime(e.at) }),
        el("div", { class: "text", text: e.text })))),
  );
  drawer.querySelector("h3").style.margin = "0 0 10px";
  drawer.hidden = false;
  backdrop.hidden = false;
  $("close").focus();
}

function closeDrawer() {
  drawer.hidden = true;
  backdrop.hidden = true;
  lastFocus?.focus?.();
}
$("close").addEventListener("click", closeDrawer);
backdrop.addEventListener("click", closeDrawer);
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !drawer.hidden) closeDrawer(); });

// -- loading ----------------------------------------------------------------------------

let lastAnalytics = null;
let resizeTimer = 0;
window.addEventListener("resize", () => {
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(() => { if (lastAnalytics) renderWeekly(lastAnalytics.by_period); }, 150);
});

async function load() {
  try {
    const response = await fetch("/api/dashboard");
    if (!response.ok) throw new Error(`Server answered ${response.status}`);
    const data = await response.json();
    const { summary, board, analytics } = data;
    $("demo").hidden = !data.demo;
    $("today").textContent = parseDay(summary.today).toLocaleDateString("en-GB",
      { weekday: "long", day: "numeric", month: "long", year: "numeric" });
    renderKpis(analytics, summary);
    renderToday(summary);
    renderBoard(board, summary.today);
    lastAnalytics = analytics;
    renderWeekly(analytics.by_period);
    renderSources(analytics);
    renderRejections(analytics);
    renderStages(analytics);
    $("error").hidden = true;
    $("updated").textContent = `Updated ${new Date().toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" })}`;
  } catch (err) {
    $("error").textContent = `Could not load the data: ${err.message}. Is the dashboard still running?`;
    $("error").hidden = false;
  }
}

load();
// Changes made by talking to the assistant show up without reloading.
setInterval(() => { if (!document.hidden) load(); }, 30000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) load(); });
