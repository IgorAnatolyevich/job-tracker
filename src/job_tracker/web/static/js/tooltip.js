// The hover tooltip of charts.

import { $, el } from "./dom.js";

const PAD = 12;

export function showTip(event, title, lines) {
  const tip = $("tooltip");
  tip.replaceChildren(el("b", { text: title }), ...lines.map((l) => el("div", { text: l })));
  tip.hidden = false;
  const rect = tip.getBoundingClientRect();
  tip.style.left = `${Math.min(event.clientX + PAD, window.innerWidth - rect.width - PAD)}px`;
  tip.style.top = `${Math.min(event.clientY + PAD, window.innerHeight - rect.height - PAD)}px`;
}

export const hideTip = () => { $("tooltip").hidden = true; };

// Show a tooltip while the pointer is over the node.
export function withTip(node, title, lines) {
  node.addEventListener("mousemove", (e) => showTip(e, title, lines));
  node.addEventListener("mouseleave", hideTip);
  return node;
}
