// Dragging a card to another column or to a closing status.

import { moveTo } from "./actions.js";
import { hideTip } from "./tooltip.js";

let dragged = null;

export const isDragging = () => dragged !== null;

const zones = () => document.querySelectorAll("[data-status]");

export function startDrag(event, item) {
  const app = item.application;
  dragged = app;
  event.dataTransfer.effectAllowed = "move";
  event.dataTransfer.setData("text/plain", String(app.id));
  const allowed = new Set(item.moves);
  for (const zone of zones()) {
    const status = zone.dataset.status;
    zone.classList.toggle("can-drop", allowed.has(status));
    zone.classList.toggle("no-drop", !allowed.has(status) && status !== app.status);
  }
  document.body.classList.add("dragging");
  hideTip();
}

export function endDrag() {
  dragged = null;
  document.body.classList.remove("dragging");
  for (const zone of zones()) zone.classList.remove("can-drop", "no-drop", "over");
}

// Make the node accept cards that may move to ``status``.
export function dropZone(node, status) {
  node.dataset.status = status;
  node.addEventListener("dragover", (e) => {
    if (dragged && node.classList.contains("can-drop")) {
      e.preventDefault();
      e.dataTransfer.dropEffect = "move";
      node.classList.add("over");
    }
  });
  node.addEventListener("dragleave", (e) => {
    if (!node.contains(e.relatedTarget)) node.classList.remove("over");
  });
  node.addEventListener("drop", (e) => {
    e.preventDefault();
    const app = dragged;
    endDrag();
    if (app && app.status !== status) moveTo(app, status);
  });
  return node;
}
