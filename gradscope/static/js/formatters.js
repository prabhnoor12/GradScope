export function severity(value) { return ["critical", "error", "warning", "info"].includes(String(value).toLowerCase()) ? String(value).toLowerCase() : "info"; }
export function dateFromNs(value) { const date = new Date(Number(value) / 1000000); return Number.isNaN(date.getTime()) ? "unknown time" : date.toLocaleString(); }
export function score(value) { return value == null ? "—" : `${value}/100`; }
