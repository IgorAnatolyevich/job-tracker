// A short message at the bottom of the page, optionally with one action.

import { $, el } from "./dom.js";

const SHOW_MS = 6000;
const SHOW_WITH_ACTION_MS = 10000;
let timer = 0;

export function toast(message, action, onAction) {
  const box = $("toast");
  const parts = [el("span", { text: message })];
  if (action) {
    parts.push(
      el("button", {
        type: "button",
        text: action,
        onclick: () => {
          box.hidden = true;
          onAction();
        },
      }),
    );
  }
  box.replaceChildren(...parts);
  box.hidden = false;
  clearTimeout(timer);
  timer = setTimeout(
    () => {
      box.hidden = true;
    },
    action ? SHOW_WITH_ACTION_MS : SHOW_MS,
  );
}
