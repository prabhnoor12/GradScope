const KEY_STORAGE = "gradscope.apiKey";

export function apiKey() {
  try { return sessionStorage.getItem(KEY_STORAGE) || ""; } catch (_) { return ""; }
}

async function request(path, options = {}) {
  const headers = { Accept: "application/json", ...(options.body ? { "Content-Type": "application/json" } : {}) };
  const key = apiKey();
  if (key) headers["x-gradscope-api-key"] = key;
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), 15000);
  try {
    const response = await fetch(path, { ...options, headers, signal: controller.signal, credentials: "same-origin" });
    if (response.status === 401) throw new Error("Authentication required.");
    if (response.status === 403) throw new Error("You are not authorized to view this data.");
    if (!response.ok) throw new Error(`Request failed (HTTP ${response.status}).`);
    return await response.json();
  } catch (error) {
    if (error.name === "AbortError") throw new Error("The request timed out.");
    throw error;
  } finally { window.clearTimeout(timer); }
}

export const api = {
  get: (path) => request(path),
  post: (path, body) => request(path, { method: "POST", body: JSON.stringify(body) }),
  put: (path, body) => request(path, { method: "PUT", body: JSON.stringify(body) }),
};
