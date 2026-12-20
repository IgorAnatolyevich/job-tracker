// The headline numbers and today's to-do lists.

import { $, el, onActivate } from "./dom.js";
import { openApp } from "./drawer.js";
import { fmtDay, label, pct, plural, whenLabel } from "./format.js";

export function renderKpis(analytics, summary) {
  const t = analytics.total;
  const waiting = analytics.awaiting_reply;
  const firstReply = analytics.first_response_days;
  const tiles = [
    ["Sent", t.applied, analytics.wishlist ? `${analytics.wishlist} on the wishlist` : ""],
    [
      "Reply rate",
      t.applied ? pct(t.response_rate) : "–",
      `${t.responded} of ${t.applied} replied`,
    ],
    ["Interviews", t.interviews, plural(t.offers, "offer")],
    [
      "Waiting for reply",
      summary.waiting_for_reply,
      waiting.median_days === null ? "" : `median ${waiting.median_days} days so far`,
    ],
    [
      "First reply",
      firstReply.median_days === null ? "–" : `${firstReply.median_days} d`,
      firstReply.count
        ? `median of ${plural(firstReply.count, "reply", "replies")}`
        : "no replies yet",
    ],
  ];
  $("kpis").replaceChildren(
    ...tiles.map(([name, value, sub]) =>
      el(
        "div",
        { class: "card kpi" },
        el("div", { class: "label", text: name }),
        el("div", { class: "value", text: value }),
        el("div", { class: "sub", text: sub }),
      ),
    ),
  );
}

export function renderToday(summary) {
  const meeting = (i, suffix = "") =>
    todoItem(
      i.interview.application_id,
      i.company,
      `${label(i.interview.kind)} ${whenLabel(i.interview.scheduled_at, summary.today)}${suffix}`,
    );
  const soon = summary.interviews_soon.map((i) => meeting(i));
  const record = summary.interviews_to_record.map((i) => meeting(i, ": how did it go?"));
  const follow = summary.follow_ups_due.map((a) =>
    todoItem(a.id, a.company, `follow up (due ${fmtDay(a.follow_up_on)})`),
  );
  $("todo").replaceChildren(
    todoList("Interviews today and tomorrow", soon, "Nothing scheduled"),
    todoList("Interviews to write down", record, "All recorded"),
    todoList(`Follow-ups due (${follow.length})`, follow, "Nothing due"),
  );
}

function todoList(title, items, empty) {
  return el(
    "div",
    { class: "card todo" },
    el("h3", { text: title }),
    el("ul", {}, items.length ? items : [el("li", { class: "empty", text: empty })]),
  );
}

function todoItem(appId, who, what) {
  const open = () => openApp(appId);
  return el(
    "li",
    { tabindex: "0", onclick: open, onkeydown: onActivate(open) },
    el("span", { class: "who", text: who }),
    el("span", { class: "muted", text: ` · ${what}` }),
  );
}
