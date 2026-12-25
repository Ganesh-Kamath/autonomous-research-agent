import { apiRequest, esc, showToast, statusBadge, subscribeSessionEvents } from "../api.js";

export async function renderLiveWorkspace(container, navigate, params) {
  const sessionId = params?.sessionId;
  if (!sessionId) {
    container.innerHTML = `<div class="empty-state">Select a research session from Overview or History to view live progress.</div>`;
    return;
  }

  let eventSource = null;
  let pollTimer = null;
  const startTime = Date.now();
  const events = [];

  async function loadSnapshot() {
    const [detail, statusInfo, findingsData] = await Promise.all([
      apiRequest(`/api/research/sessions/${sessionId}`),
      apiRequest(`/api/research/sessions/${sessionId}/status`),
      apiRequest(`/api/research/sessions/${sessionId}/findings`),
    ]);

    const elapsedSec = Math.floor((Date.now() - startTime) / 1000);
    const iterText = statusInfo.latest_checkpoint ? `Iteration ${statusInfo.latest_checkpoint.iteration}` : "Initializing";

    container.innerHTML = `
      <div class="panel">
        <div class="panel-header">
          <div>
            <h2 class="panel-title">${esc(detail.title)}</h2>
            <p class="panel-sub">${esc(detail.problem_statement)}</p>
          </div>
          <div style="display:flex; gap:8px; flex-wrap:wrap;">
            ${statusBadge(statusInfo.status)}
            <button class="btn btn-sm" id="lw-pause">Pause</button>
            <button class="btn btn-sm" id="lw-resume">Resume</button>
            <button class="btn btn-sm btn-danger" id="lw-cancel">Cancel</button>
            <button class="btn btn-sm btn-primary" id="lw-results">Open Results</button>
          </div>
        </div>

        <div class="grid-4">
          <div class="metric-box"><div class="metric-label">Phase / Checkpoint</div><div class="metric-value" style="font-size:15px;">${esc(iterText)}</div></div>
          <div class="metric-box"><div class="metric-label">Evidence Collected</div><div class="metric-value">${statusInfo.evidence_count}</div></div>
          <div class="metric-box"><div class="metric-label">Findings</div><div class="metric-value">${statusInfo.findings_count}</div></div>
          <div class="metric-box"><div class="metric-label">Elapsed (view)</div><div class="metric-value">${elapsedSec}s</div></div>
        </div>
      </div>

      <div class="grid-2">
        <div class="panel">
          <div class="panel-header"><h3 class="panel-title">Live Execution Events (SSE)</h3></div>
          <div class="event-log" id="lw-event-log">
            ${
              events.length === 0 && detail.executions.length === 0
                ? `<div class="muted">Waiting for agent execution events...</div>`
                : [
                    ...events.map((ev) => `<div class="event-item"><span class="event-time">${esc(ev.timestamp?.slice(11, 19) || "")}</span><span><strong>${esc(ev.event)}</strong>: ${esc(JSON.stringify(ev.data))}</span></div>`),
                    ...detail.executions.map((ex) => `<div class="event-item"><span class="event-time">${esc(ex.started_at.slice(11, 19))}</span><span><strong>${esc(ex.step_name)}</strong> (${esc(ex.status)}) ${ex.error_message ? "- " + esc(ex.error_message) : ""}</span></div>`),
                  ].join("")
            }
          </div>
        </div>

        <div class="panel">
          <div class="panel-header"><h3 class="panel-title">Research Tracks &amp; Questions</h3></div>
          ${
            detail.tasks.length === 0 && detail.questions.length === 0
              ? `<div class="muted">Tracks and questions will appear once planning completes.</div>`
              : `<div style="display:flex; flex-direction:column; gap:8px;">
                  ${detail.tasks.map((t) => `<div class="metric-box" style="display:flex; justify-content:space-between;"><span>${esc(t.title)}</span>${statusBadge(t.status)}</div>`).join("")}
                  ${detail.questions.map((q) => `<div style="font-size:12.5px; color:var(--text-secondary); padding:6px 0; border-bottom:1px solid var(--border-subtle);">&bull; ${esc(q.question_text)}</div>`).join("")}
                </div>`
          }
        </div>
      </div>

      <div class="panel">
        <div class="panel-header"><h3 class="panel-title">Discovered Findings (${findingsData.count})</h3></div>
        ${
          findingsData.findings.length === 0
            ? `<div class="muted">No synthesized findings yet.</div>`
            : findingsData.findings
                .map(
                  (f) => `<div class="metric-box" style="margin-bottom:10px;">
                    <div style="display:flex; justify-content:space-between; align-items:center;">
                      <strong>${esc(f.title)}</strong>
                      ${statusBadge(f.is_verified ? "verified" : "preliminary")}
                    </div>
                    <p style="margin:6px 0 0; color:var(--text-secondary);">${esc(f.summary)}</p>
                  </div>`
                )
                .join("")
        }
      </div>
    `;

    document.getElementById("lw-pause")?.addEventListener("click", async () => {
      await apiRequest(`/api/research/sessions/${sessionId}/pause`, { method: "POST" });
      showToast("Session paused.");
      loadSnapshot();
    });
    document.getElementById("lw-resume")?.addEventListener("click", async () => {
      await apiRequest(`/api/research/sessions/${sessionId}/resume`, { method: "POST" });
      showToast("Session resumed.");
      loadSnapshot();
    });
    document.getElementById("lw-cancel")?.addEventListener("click", async () => {
      await apiRequest(`/api/research/sessions/${sessionId}/cancel`, { method: "POST" });
      showToast("Session cancelled.");
      loadSnapshot();
    });
    document.getElementById("lw-results")?.addEventListener("click", () => {
      navigate("results", { sessionId });
    });
  }

  await loadSnapshot();

  eventSource = subscribeSessionEvents(sessionId, (ev) => {
    events.unshift(ev);
    if (events.length > 40) events.pop();
    loadSnapshot();
  });
  pollTimer = setInterval(loadSnapshot, 4000);

  return () => {
    if (eventSource) eventSource.close();
    if (pollTimer) clearInterval(pollTimer);
  };
}
