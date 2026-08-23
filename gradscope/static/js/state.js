export const state = { selectedRunId: "", runs: [], requestId: 0 };
export function selectRun(runId) { state.selectedRunId = runId || ""; state.requestId += 1; window.dispatchEvent(new CustomEvent("gradscope:run-selected", { detail: { runId: state.selectedRunId, requestId: state.requestId } })); }
export function onRunSelected(handler) { window.addEventListener("gradscope:run-selected", (event) => handler(event.detail)); }
