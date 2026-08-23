import { apiKey } from "../../js/api.js";
import { $ } from "../../js/dom.js";
const KEY = "gradscope.apiKey";
export function init() {
  const input = $("api-key"), state = $("auth-state");
  try { input.value = sessionStorage.getItem(KEY) || ""; } catch (_) {}
  if (state) state.textContent = input.value ? "Key loaded for this session" : "Local mode";
  $("save-key")?.addEventListener("click", () => { try { sessionStorage.setItem(KEY, input.value.trim()); state.textContent = input.value ? "Key loaded for this session" : "Local mode"; window.dispatchEvent(new Event("gradscope:auth-changed")); } catch (_) { state.textContent = "Session storage unavailable"; } });
  $("clear-key")?.addEventListener("click", () => { try { sessionStorage.removeItem(KEY); } catch (_) {} input.value = ""; state.textContent = "Local mode"; window.dispatchEvent(new Event("gradscope:auth-changed")); });
}
