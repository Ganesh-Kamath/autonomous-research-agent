import { apiRequest, esc, showToast, statusBadge, subscribeSessionEvents } from "../api.js";

const TERMINAL_STATES = new Set(["completed", "partial", "failed", "cancelled"]);
const RESUMABLE_STATES = new Set(["paused", "interrupted", "failed", "created"]);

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

  // Render static shell once to preserve scroll position and text selection
  container.innerHTML = `
    <div class="panel">
      <div class="panel-header">
        <div>
          <h2 class="panel-title" id="lw-title">Loading session...</h2>
          <p class="panel-sub" id="lw-problem"></p>
        </div>
        <div style="display:flex; gap:8px; flex-wrap:wrap; align-items:center;" id="lw-controls">
          <span id="lw-status-badge"></span>
          <button class="btn btn-sm" id="lw-pause">Pause</button>
          <button class="btn btn-sm" id="lw-resume" style="display:none;">Resume</button>
          <button class="btn btn-sm btn-danger" id="lw-cancel">Cancel</button>
          <button class="btn btn-sm btn-primary" id="lw-results">Open Results</button>
        </div>
      </div>

      <div class="grid-4">
        <div class="metric-box"><div class="metric-label">Phase / Checkpoint</div><div class="metric-value" style="font-size:15px;" id="lw-iter">Initializing</div></div>
        <div class="metric-box"><div class="metric-label">Evidence Collected</div><div class="metric-value" id="lw-ev-count">0</div></div>
        <div class="metric-box"><div class="metric-label">Findings</div><div class="metric-value" id="lw-find-count">0</div></div>
        <div class="metric-box"><div class="metric-label">Elapsed (view)</div><div class="metric-value" id="lw-elapsed">0s</div></div>
      </div>

      <div id="lw-active-banner" style="margin-top:12px; display:none;" class="metric-box"></div>
    </div>

    <div class="grid-2">
      <div class="panel">
        <div class="panel-header"><h3 class="panel-title">Live Execution Events (SSE)</h3></div>
        <div class="event-log" id="lw-event-log"><div class="muted">Waiting for agent execution events...</div></div>
      </div>

      <div class="panel">
        <div class="panel-header"><h3 class="panel-title">Research Tracks &amp; Questions</h3></div>
        <div id="lw-tracks-body"><div class="muted">Tracks and questions will appear once planning completes.</div></div>
      </div>
    </div>

    <div class="panel">
      <div class="panel-header"><h3 class="panel-title" id="lw-findings-title">Discovered Findings (0)</h3></div>
      <div id="lw-findings-body"><div class="muted">No synthesized findings yet.</div></div>
    </div>
  `;

  function stopLiveUpdates() {
    if (eventSource) {
      eventSource.close();
      eventSource = null;
    }
    if (pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
  }

  document.getElementById("lw-pause")?.addEventListener("click", async () => {
    try {
      await apiRequest(`/api/research/sessions/${sessionId}/pause`, { method: "POST" });
      showToast("Session paused.");
      await loadSnapshot();
    } catch (err) {
      showToast(`Pause failed: ${err.message}`);
    }
  });
  document.getElementById("lw-resume")?.addEventListener("click", async () => {
    try {
      await apiRequest(`/api/research/sessions/${sessionId}/resume`, { method: "POST" });
      showToast("Session resumed.");
      await loadSnapshot();
    } catch (err) {
      showToast(`Resume failed: ${err.message}`);
    }
  });
  document.getElementById("lw-cancel")?.addEventListener("click", async () => {
    try {
      await apiRequest(`/api/research/sessions/${sessionId}/cancel`, { method: "POST" });
      showToast("Session cancelled.");
      await loadSnapshot();
    } catch (err) {
      showToast(`Cancel failed: ${err.message}`);
    }
  });
  document.getElementById("lw-results")?.addEventListener("click", () => {
    navigate("results", { sessionId });
  });

  async function loadSnapshot() {
    const [detail, statusInfo, findingsData] = await Promise.all([
      apiRequest(`/api/research/sessions/${sessionId}`),
      apiRequest(`/api/research/sessions/${sessionId}/status`),
      apiRequest(`/api/research/sessions/${sessionId}/findings`),
    ]);

    const status = String(statusInfo.status || "").toLowerCase();
    const elapsedSec = Math.floor((Date.now() - startTime) / 1000);
    const iterText = statusInfo.latest_checkpoint ? `Iteration ${statusInfo.latest_checkpoint.iteration}` : "Initializing";

    document.getElementById("lw-title").textContent = detail.title;
    document.getElementById("lw-problem").textContent = detail.problem_statement;
    document.getElementById("lw-status-badge").innerHTML = statusBadge(statusInfo.status);
    document.getElementById("lw-iter").textContent = iterText;
    document.getElementById("lw-ev-count").textContent = String(statusInfo.evidence_count);
    document.getElementById("lw-find-count").textContent = String(statusInfo.findings_count);
    document.getElementById("lw-elapsed").textContent = `${elapsedSec}s`;

    const pauseBtn = document.getElementById("lw-pause");
    const resumeBtn = document.getElementById("lw-resume");
    const cancelBtn = document.getElementById("lw-cancel");
    if (pauseBtn) pauseBtn.style.display = status === "running" || status === "started" ? "" : "none";
    if (resumeBtn) resumeBtn.style.display = RESUMABLE_STATES.has(status) ? "" : "none";
    if (cancelBtn) cancelBtn.style.display = TERMINAL_STATES.has(status) ? "none" : "";

    const activeQ = (detail.questions || []).find((q) => q.status === "in_progress") || (detail.questions || []).find((q) => q.status === "open");
    const latestExec = (detail.executions || [])[0];
    const banner = document.getElementById("lw-active-banner");
    if (banner && (activeQ || latestExec)) {
      banner.style.display = "block";
      banner.innerHTML = `
        ${activeQ ? `<div style="font-size:12.5px;"><strong>Current Question:</strong> ${esc(activeQ.question_text)}</div>` : ""}
        ${latestExec ? `<div style="font-size:12px; margin-top:4px;" class="muted"><strong>Latest Step:</strong> ${esc(latestExec.step_name)} (${esc(latestExec.status)}) ${latestExec.error_message ? "— <span style='color:var(--err,#f87171);'>" + esc(latestExec.error_message) + "</span>" : ""}</div>` : ""}
      `;
    }

    const logEl = document.getElementById("lw-event-log");
    if (logEl) {
      if (events.length === 0 && detail.executions.length === 0) {
        logEl.innerHTML = `<div class="muted">Waiting for agent execution events...</div>`;
      } else {
        logEl.innerHTML = [
          ...events.map((ev) => `<div class="event-item"><span class="event-time">${esc(ev.timestamp?.slice(11, 19) || "")}</span><span><strong>${esc(ev.event)}</strong>: ${esc(JSON.stringify(ev.data))}</span></div>`),
          ...detail.executions.map((ex) => `<div class="event-item"><span class="event-time">${esc(ex.started_at.slice(11, 19))}</span><span><strong>${esc(ex.step_name)}</strong> (${esc(ex.status)}) ${ex.error_message ? "- " + esc(ex.error_message) : ""}</span></div>`),
        ].join("");
      }
    }

    const tracksEl = document.getElementById("lw-tracks-body");
    if (tracksEl) {
      if (detail.tasks.length === 0 && detail.questions.length === 0) {
        tracksEl.innerHTML = `<div class="muted">Tracks and questions will appear once planning completes.</div>`;
      } else {
        tracksEl.innerHTML = `<div style="display:flex; flex-direction:column; gap:8px;">
          ${detail.tasks.map((t) => `<div class="metric-box" style="display:flex; justify-content:space-between; align-items:center;"><span>${esc(t.title)}</span>${statusBadge(t.status)}</div>`).join("")}
          ${detail.questions.map((q) => `<div style="font-size:12.5px; color:var(--text-secondary); padding:6px 0; border-bottom:1px solid var(--border-subtle); display:flex; justify-content:space-between; gap:8px;"><span>&bull; ${esc(q.question_text)}</span>${statusBadge(q.status)}</div>`).join("")}
        </div>`;
      }
    }

    const fTitle = document.getElementById("lw-findings-title");
    if (fTitle) fTitle.textContent = `Discovered Findings (${findingsData.count})`;
    const fBody = document.getElementById("lw-findings-body");
    if (fBody) {
      if (findingsData.findings.length === 0) {
        fBody.innerHTML = `<div class="muted">No synthesized findings yet.</div>`;
      } else {
        fBody.innerHTML = findingsData.findings
          .map(
            (f) => `<div class="metric-box" style="margin-bottom:10px;">
              <div style="display:flex; justify-content:space-between; align-items:center;">
                <strong>${esc(f.title)}</strong>
                ${statusBadge(f.structured_data?.classification || (f.is_verified ? "verified" : "preliminary"))}
              </div>
              <p style="margin:6px 0 0; color:var(--text-secondary);">${esc(f.summary)}</p>
            </div>`
          )
          .join("");
      }
    }

    if (TERMINAL_STATES.has(status)) {
      stopLiveUpdates();
    }
  }

  await loadSnapshot();

  const initialBadge = document.getElementById("lw-status-badge")?.textContent?.toLowerCase() || "";
  if (!TERMINAL_STATES.has(initialBadge.trim())) {
    eventSource = subscribeSessionEvents(sessionId, (ev) => {
      events.unshift(ev);
      if (events.length > 40) events.pop();
      loadSnapshot();
    });
    pollTimer = setInterval(loadSnapshot, 4000);
  }

  return () => stopLiveUpdates();
}
