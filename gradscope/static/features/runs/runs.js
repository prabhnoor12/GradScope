import { api } from "../../js/api.js";
import { $, message } from "../../js/dom.js";
import { state, selectRun } from "../../js/state.js";
import { setPageState } from "../../js/notifications.js";
export async function loadRuns() { try { setPageState("Loading runs..."); const data = await api.get("/runs?limit=100"); state.runs = Array.isArray(data) ? data : []; const select = $("run-select"); select.replaceChildren(); state.runs.forEach((run) => select.add(new Option(`${run.name || run.run_id} - ${run.status || "unknown"}`, run.run_id))); selectRun(select.value); setPageState(state.runs.length ? "Ready" : "No runs available"); } catch (error) { message($("failure-context"), error.message, true); setPageState(error.message, true); } }
export function init() { $("run-select")?.addEventListener("change", (event) => selectRun(event.target.value)); $("refresh-runs")?.addEventListener("click", loadRuns); window.addEventListener("gradscope:auth-changed", loadRuns); loadRuns(); }
