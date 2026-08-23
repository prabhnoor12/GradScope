import { api } from "../../js/api.js";
import { $, clear, message } from "../../js/dom.js";
import { onRunSelected } from "../../js/state.js";

(() => {
  let currentRun = "";
  async function load(runId) {
    if (!runId) return;
    currentRun = runId;
    const results = await Promise.allSettled([
      api.get(`/runs/${encodeURIComponent(runId)}/health`),
      api.get(`/runs/${encodeURIComponent(runId)}/root-cause`),
      api.get(`/runs/${encodeURIComponent(runId)}/remediation-plan`),
      api.get(`/runs/${encodeURIComponent(runId)}/interventions`),
      api.get(`/runs/${encodeURIComponent(runId)}/incident-timeline?limit=500`),
      api.get(`/runs/${encodeURIComponent(runId)}/incidents`),
    ]);
    if (currentRun !== runId) return;
    const [health, cause, plan, interventions, timeline, incidents] = results;
    const healthValue = health.status === "fulfilled" ? health.value : null;
    $("incident-health").textContent = healthValue ? `${healthValue.score}/100 (${healthValue.level})` : "Unavailable";
    $("incident-confidence").textContent = healthValue ? `${Math.round((healthValue.confidence || 0) * 100)}%` : "Unavailable";
    $("incident-cause").textContent = cause.status === "fulfilled" && cause.value.primary ? cause.value.primary.title : "Insufficient evidence";
    $("incident-conclusion").textContent = cause.status === "fulfilled" ? cause.value.conclusion : "Root-cause evidence is unavailable.";
    renderActions(plan.status === "fulfilled" ? plan.value.actions : []);
    renderHistory(interventions.status === "fulfilled" ? interventions.value : []);
    renderTimeline(timeline.status === "fulfilled" ? timeline.value : []);
    renderReview(incidents.status === "fulfilled" ? incidents.value : []);
  }
  function renderReview(incidents) {
    let panel = $("incident-review");
    if (!panel) { panel=document.createElement("div"); panel.id="incident-review"; panel.className="panel"; $("incident-conclusion")?.after(panel); }
    const incident=incidents[0]; if (!incident) { panel.textContent="No automatically created incident requires review."; return; }
    panel.innerHTML=`<h3>Post-incident review</h3><p class="meta">${incident.incident_id} · ${incident.status} · ${incident.severity}</p><div class="grid two"><textarea id="review-impact" placeholder="Impact"></textarea><textarea id="review-root-cause" placeholder="Confirmed root cause"></textarea><textarea id="review-actions" placeholder="Corrective actions"></textarea><textarea id="review-followup" placeholder="Follow-up and prevention"></textarea></div><button id="save-incident-review">Save review</button>`;
    $("save-incident-review").addEventListener("click", async () => { const button=$("save-incident-review"); button.disabled=true; try { await api.post(`/runs/${encodeURIComponent(currentRun)}/incidents/${encodeURIComponent(incident.incident_id)}/review`,{impact:$("review-impact").value,root_cause:$("review-root-cause").value,corrective_actions:$("review-actions").value,followup:$("review-followup").value}); button.textContent="Review saved"; } catch(e) { message(panel,e.message,true); } finally { button.disabled=false; } });
  }
  function renderActions(actions) {
    const node = clear("incident-actions");
    if (!actions.length) return message(node, "No actions available.");
    actions.forEach((action) => {
      const item = document.createElement("div"); item.className = "row incident-action";
      const body = document.createElement("span"); const title = document.createElement("b"); title.textContent = `${action.priority}. ${action.recommendation}`;
      const meta = document.createElement("span"); meta.className = "meta"; meta.textContent = `Risk: ${action.risk || "unknown"} · Stop: ${action.stop_condition || "not specified"}`;
      body.append(title, document.createElement("br"), meta);
      const button = document.createElement("button"); button.type = "button"; button.className = "secondary"; button.textContent = "Record";
      button.addEventListener("click", async () => { const change = window.prompt("Describe the change you will apply:", action.recommendation); if (!change) return; button.disabled = true; try { await api.post(`/runs/${encodeURIComponent(currentRun)}/interventions`, { action_id: action.action_id, cause_code: action.cause_code, change }); await load(currentRun); } catch (error) { message(node, error.message, true); } finally { button.disabled = false; } });
      item.append(body, button); node.appendChild(item);
    });
  }
  function renderHistory(items) {
    const node = clear("incident-interventions");
    if (!items.length) return message(node, "No interventions recorded.");
    items.forEach((item) => { const row = document.createElement("div"); row.className = "row"; const body = document.createElement("span"); body.textContent = `${item.action_id} — ${item.outcome || "open"} · baseline ${item.baseline_score}${item.followup_score == null ? "" : ` → ${item.followup_score}`}`; row.appendChild(body); if (!item.completed_at) { const button = document.createElement("button"); button.type = "button"; button.className = "secondary"; button.textContent = "Complete"; button.addEventListener("click", async () => { const followup = window.prompt("Optional follow-up run ID (leave blank for this run):", ""); const notes = window.prompt("Validation notes:", ""); button.disabled = true; try { await api.post(`/runs/${encodeURIComponent(currentRun)}/interventions/${encodeURIComponent(item.intervention_id)}/complete`, { followup_run_id: followup || null, notes: notes || null }); await load(currentRun); } catch (error) { message(node, error.message, true); } finally { button.disabled = false; } }); row.appendChild(button); } node.appendChild(row); });
  }
  function renderTimeline(items) { const node = clear("incident-timeline-list"); if (!items.length) return message(node, "No incident events."); items.slice().reverse().forEach((event) => { const row = document.createElement("div"); row.className = `timeline-event ${event.severity || "info"}`; row.textContent = `${event.event_type || "event"} — step ${event.step ?? "—"}${event.message ? ` — ${event.message}` : ""}`; node.appendChild(row); }); }
  onRunSelected(({ runId }) => load(runId));
  const exportButton = document.getElementById("export-incident-report") || (() => { const b = document.createElement("button"); b.id = "export-incident-report"; b.className = "secondary"; b.textContent = "Export report"; document.querySelector("#incidents .panel-head")?.appendChild(b); return b; })();
  exportButton?.addEventListener("click", async () => { if (!currentRun) return; try { const report = await api.get(`/runs/${encodeURIComponent(currentRun)}/incidents`); const incident = report[0]; if (!incident) throw new Error("No incident available for this run."); const data = await api.get(`/runs/${encodeURIComponent(currentRun)}/incidents/${encodeURIComponent(incident.incident_id)}/report`); const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }); const url = URL.createObjectURL(blob); const a = document.createElement("a"); a.href = url; a.download = `${currentRun}-${incident.incident_id}-report.json`; a.click(); URL.revokeObjectURL(url); } catch (error) { message($("incident-conclusion"), error.message, true); } });
  $("refresh-incident")?.addEventListener("click", () => load(currentRun || $("run-select")?.value));
  $("refresh-incident-timeline")?.addEventListener("click", async () => { const runId = currentRun || $("run-select")?.value; if (!runId) return; const focus = $("incident-focus-step")?.value; try { const items = await api.get(`/runs/${encodeURIComponent(runId)}/incident-timeline?limit=500${focus ? `&focus_step=${encodeURIComponent(focus)}&context_steps=50` : ""}`); renderTimeline(items); } catch (error) { message($("incident-timeline-list"), error.message, true); } });
})();
