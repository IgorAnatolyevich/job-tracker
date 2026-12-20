// The board: a column per step of the process, a drop zone per closing status, and the
// closed applications below. Which statuses those are, how quiet a card is and where it may
// move all come from the server.

import { session } from "./api.js";
import { $, el, onActivate } from "./dom.js";
import { dropZone, endDrag, startDrag } from "./drag.js";
import { openApp } from "./drawer.js";
import { fmtDay, label, whenLabel } from "./format.js";

// Card style and marker per attention level.
const LEVEL = { none: "", quiet: "warn", stale: "crit" };
const ICON = { none: "", quiet: "● ", stale: "▲ " };

export function renderBoard(board, today) {
  // Items arrive quietest first.
  const byStatus = Object.fromEntries([...board.columns, ...board.closed].map((s) => [s, []]));
  for (const item of board.items) byStatus[item.application.status]?.push(item);
  $("legend-quiet").textContent = `quiet ${board.quiet_after}–${board.stale_after - 1} days`;
  $("legend-stale").textContent = `quiet ${board.stale_after}+ days`;
  $("board").style.setProperty("--columns", board.columns.length);
  $("board").replaceChildren(...board.columns.map((s) => column(s, byStatus[s], today)));
  $("dropzones").replaceChildren(
    ...board.closed.map((s) =>
      dropZone(el("div", { class: "dropzone" }, el("span", { text: `Move to ${label(s)}` })), s),
    ),
  );
  renderClosed(board.closed, byStatus, today);
}

function column(status, items, today) {
  return dropZone(
    el(
      "div",
      { class: "column" },
      el("h3", {}, label(status), el("span", { class: "count", text: items.length })),
      items.map((item) => card(item, today)),
    ),
    status,
  );
}

function renderClosed(statuses, byStatus, today) {
  const items = statuses
    .flatMap((s) => byStatus[s])
    .sort((a, b) => b.last_activity.localeCompare(a.last_activity));
  const counts = statuses
    .filter((s) => byStatus[s].length)
    .map((s) => `${byStatus[s].length} ${label(s).toLowerCase()}`)
    .join(", ");
  $("closed-summary").textContent = items.length ? `Closed: ${counts}` : "Closed: none yet";
  $("closed").replaceChildren(...items.map((item) => card(item, today)));
}

function card(item, today) {
  const app = item.application;
  const movable = !session.readOnly && item.moves.length > 0;
  const open = () => openApp(app.id);
  // A div acting as a button: Firefox does not drag <button> elements.
  return el(
    "div",
    {
      class: `app ${LEVEL[item.attention] || ""}`,
      role: "button",
      tabindex: "0",
      draggable: movable ? "true" : null,
      "data-id": app.id,
      onclick: open,
      onkeydown: onActivate(open, { space: true }),
      ondragstart: (e) => startDrag(e, item),
      ondragend: endDrag,
    },
    el("div", { class: "company", text: app.company }),
    el("div", { class: "role", text: app.role }),
    el("div", { class: "meta" }, cardMeta(item, today)),
  );
}

// The next meeting, how long it has been quiet (or where it stands), and the tags.
function cardMeta(item, today) {
  const app = item.application;
  const meeting = item.next_interview;
  const meta = [];
  if (meeting) {
    meta.push(
      el("span", {
        class: "next",
        text: `${label(meeting.kind)} ${whenLabel(meeting.scheduled_at, today)}`,
      }),
    );
  }
  if (item.waiting) {
    meta.push(
      el("span", {
        class: "age",
        text: `${ICON[item.attention] || ""}${item.quiet_days} d quiet`,
        title: `No news since ${fmtDay(item.last_activity)}`,
      }),
    );
  } else if (!meeting) {
    const where =
      app.status === "wishlist"
        ? "not sent yet"
        : `${label(app.status)} ${fmtDay(item.last_activity)}`;
    meta.push(el("span", { text: where }));
  }
  for (const tag of app.tags) meta.push(el("span", { class: "tag", text: tag }));
  return meta;
}
