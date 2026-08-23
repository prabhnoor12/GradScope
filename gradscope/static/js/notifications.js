import { $ } from "./dom.js";
export function setPageState(value, error = false) { const node = $("page-state"); if (node) { node.textContent = value || ""; node.className = error ? "danger" : ""; } }
