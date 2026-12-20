// The side panel with one application: its facts, where it may move, and its history.

import { moveTo, undo } from "./actions.js";
import { fetchApplication, session } from "./api.js";
import { $, el } from "./dom.js";
import { fmtDateTime, fmtDay, label, meetingName, safeUrl, sourceName } from "./format.js";
import { toast } from "./toast.js";

let lastFocus = null;

export async function openApp(id) {
  lastFocus = document.activeElement;
  let details;
  try {
    details = await fetchApplication(id);
  } catch (err) {
    toast(`Could not open the application: ${err.message}`);
    return;
  }
  const app = details.application;
  $("drawer-body").replaceChildren(
    el("h2", { text: app.company }),
    el("p", { class: "role", text: app.role }),
    facts(app),
    moveControls(app, details.moves, details.history),
    el("h3", { text: "History" }),
    timeline(details),
  );
  $("drawer").hidden = false;
  $("backdrop").hidden = false;
  $("close").focus();
}

function facts(app) {
  const url = app.url ? safeUrl(app.url) : null;
  const link = url
    ? el("a", { href: url, target: "_blank", rel: "noopener noreferrer", text: new URL(url).host })
    : "–";
  const rows = [
    ["Status", el("span", { class: "status", text: label(app.status) })],
    ["Sent", app.applied_on ? fmtDay(app.applied_on) : "not yet"],
    ["Follow up", app.follow_up_on ? fmtDay(app.follow_up_on) : "–"],
    ["Source", app.source ? sourceName(app.source) : "–"],
    ["Posting", app.posting_status === "unknown" ? "–" : app.posting_status],
    ["Tags", app.tags.length ? app.tags.join(", ") : "–"],
    ["Link", link],
  ];
  return el(
    "dl",
    { class: "facts" },
    rows.flatMap(([k, v]) => [el("dt", { text: k }), el("dd", {}, v)]),
  );
}

// Status changes, notes and interviews together, newest first.
function timeline(details) {
  const statusText = (h) =>
    h.from_status
      ? `${label(h.from_status)} → ${label(h.to_status)}`
      : `Added as ${label(h.to_status)}`;
  const meetingText = (i) =>
    [`${meetingName(i.kind)}${i.with_whom ? ` with ${i.with_whom}` : ""} (${i.outcome})`, i.notes]
      .filter(Boolean)
      .join("\n");
  const events = [
    ...details.history.map((h) => ({ at: h.changed_at, kind: "status", text: statusText(h) })),
    ...details.notes.map((n) => ({ at: n.created_at, kind: "note", text: n.text })),
    ...details.interviews.map((i) => ({
      at: i.scheduled_at,
      kind: "interview",
      text: meetingText(i),
    })),
  ].sort((a, b) => new Date(b.at) - new Date(a.at));
  return el(
    "ul",
    { class: "timeline" },
    events.map((e) =>
      el(
        "li",
        { class: `ev-${e.kind}` },
        el("div", { class: "when", text: fmtDateTime(e.at) }),
        el("div", { class: "text", text: e.text }),
      ),
    ),
  );
}

// A button per allowed move, and one to undo the latest change.
function moveControls(app, moves, history) {
  if (session.readOnly) return null;
  const last = history[history.length - 1];
  const reopen = async (done) => {
    if (await done) openApp(app.id);
  };
  const buttons = moves.map((s) =>
    el("button", {
      type: "button",
      class: "pill",
      text: label(s),
      onclick: () => reopen(moveTo(app, s)),
    }),
  );
  const undoButton = last?.from_status
    ? el("button", {
        type: "button",
        class: "pill ghost",
        text: `Undo ${label(last.from_status)} → ${label(last.to_status)}`,
        onclick: () => reopen(undo(app, last.from_status, last.to_status)),
      })
    : null;
  if (!buttons.length && !undoButton) return null;
  return el(
    "div",
    { class: "moves" },
    el("h3", { text: "Move to" }),
    el(
      "div",
      { class: "pills" },
      buttons.length ? buttons : el("span", { class: "muted", text: "Final status" }),
    ),
    undoButton ? el("div", { class: "pills" }, undoButton) : null,
  );
}

function closeDrawer() {
  $("drawer").hidden = true;
  $("backdrop").hidden = true;
  lastFocus?.focus?.();
}

export function initDrawer() {
  $("close").addEventListener("click", closeDrawer);
  $("backdrop").addEventListener("click", closeDrawer);
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !$("drawer").hidden) closeDrawer();
  });
}
