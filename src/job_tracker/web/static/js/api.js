// Talking to the dashboard server.

const TOKEN_HEADER = "X-Tracker-Token";

// Set from /api/dashboard: the token writes must carry, and whether writes are off.
export const session = { token: null, readOnly: true };

async function getJson(path) {
  const response = await fetch(path);
  if (!response.ok) throw new Error(`Server answered ${response.status}`);
  return response.json();
}

async function post(path, body) {
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json", [TOKEN_HEADER]: session.token || "" },
    body: JSON.stringify(body),
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || `Server answered ${response.status}`);
  return data;
}

export async function fetchDashboard() {
  const data = await getJson("/api/dashboard");
  session.token = data.token;
  session.readOnly = data.read_only;
  return data;
}

export const fetchApplication = (id) => getJson(`/api/applications/${id}`);
export const moveStatus = (id, status) => post(`/api/applications/${id}/status`, { status });
// Undo exactly this change: if it is no longer the latest, the server refuses.
export const undoStatus = (id, from, to) => post(`/api/applications/${id}/undo`, { from, to });
