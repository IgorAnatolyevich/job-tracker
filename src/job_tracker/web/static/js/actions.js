// Changing an application's status from the page, with the result shown in a toast.

import { moveStatus, undoStatus } from "./api.js";
import { label } from "./format.js";
import { toast } from "./toast.js";

// Called after every change, to redraw the page.
let refresh = async () => {};
export const onChange = (fn) => {
  refresh = fn;
};

export async function moveTo(app, status) {
  try {
    await moveStatus(app.id, status);
    await refresh();
    toast(`${app.company}: ${label(app.status)} → ${label(status)}`, "Undo", () =>
      undo(app, app.status, status),
    );
    return true;
  } catch (err) {
    toast(`Could not move ${app.company}: ${err.message}`);
    return false;
  }
}

// Undo exactly the change shown: if someone (the assistant) changed the status meanwhile,
// the server refuses instead of taking back their change.
export async function undo(app, from, to) {
  try {
    const result = await undoStatus(app.id, from, to);
    await refresh();
    toast(`${app.company} is back in ${label(result.application.status)}`);
    return true;
  } catch (err) {
    toast(`Could not undo: ${err.message}`);
    return false;
  }
}
