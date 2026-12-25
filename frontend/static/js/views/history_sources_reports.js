import { apiRequest, esc, showToast, statusBadge, triggerDownload } from "../api.js";

export async function renderHistory(container, navigate) {
  const sessions = await apiRequest("/api/research/sessions?limit=50");
  container.innerHTML = `
    <div class="panel">
      <div class="panel-header">
        <div>
          <h2 class="panel-title">Research History</h2>
          <p class="panel-sub">All persisted research sessions. Resume interrupted runs or inspect results.</p>
        </div>
        <button class="btn btn-primary btn-sm" id="hist-new-btn">New Research</button>
      </div>
      ${
        sessions.length === 0
          ? `<div class="empty-state">No research sessions found.</div>`
          : `<div class="table-wrap"><table class="table">
              <thead><tr><th>Title</th><th>Status</th><th>Created</th><th>Actions</th></tr></thead>
              <tbody>
                ${sessions
                  .map(
                    (s) => `<tr>
                      <td><strong>${esc(s.title)}</strong><div class="muted" style="font-size:12px;">${esc(s.problem_statement.slice(0, 90))}</div></td>
                      <td>${statusBadge(s.status)}</td>
                      <td class="mono">${esc(s.created_at.slice(0, 19).replace("T", " "))}</td>
                      <td style="white-space:nowrap;">
                        <button class="btn btn-sm" data-live="${esc(s.id)}">Live</button>
                        <button class="btn btn-sm" data-results="${esc(s.id)}">Results</button>
                        <button class="btn btn-sm" data-resume="${esc(s.id)}">Resume</button>
                      </td>
                    </tr>`
                  )
                  .join("")}
              </tbody>
            </table></div>`
      }
    </div>
  `;

  document.getElementById("hist-new-btn")?.addEventListener("click", () => navigate("new-research"));
  container.querySelectorAll("[data-live]").forEach((b) =>
    b.addEventListener("click", () => navigate("live", { sessionId: b.getAttribute("data-live") }))
  );
  container.querySelectorAll("[data-results]").forEach((b) =>
    b.addEventListener("click", () => navigate("results", { sessionId: b.getAttribute("data-results") }))
  );
  container.querySelectorAll("[data-resume]").forEach((b) =>
    b.addEventListener("click", async () => {
      const sid = b.getAttribute("data-resume");
      await apiRequest(`/api/research/sessions/${sid}/resume`, { method: "POST" });
      showToast("Session resumed.");
      navigate("live", { sessionId: sid });
    })
  );
}

export async function renderSources(container) {
  const data = await apiRequest("/api/sources");
  const sources = data.sources || [];
  container.innerHTML = `
    <div class="panel">
      <div class="panel-header">
        <div>
          <h2 class="panel-title">Authorised Research Sources (${data.count})</h2>
          <p class="panel-sub">Dedicated adapters with polite rate limiting and optional official API integration.</p>
        </div>
      </div>
      <div class="grid-2">
        ${sources
          .map(
            (s) => `<div class="metric-box">
              <div style="display:flex; justify-content:space-between; align-items:center;">
                <strong>${esc(s.name)}</strong>
                <span class="badge ${s.supports_official_api ? "ok" : "info"}">${s.supports_official_api ? "API + Browser" : "Browser"}</span>
              </div>
              <div class="mono muted" style="margin-top:6px;">${esc(s.base_url)}</div>
              <div style="margin-top:8px; font-size:12px; color:var(--text-secondary);">
                Key: <span class="mono">${esc(s.key)}</span> &bull;
                Auth required: <strong>${s.requires_auth ? "Yes" : "Optional"}</strong> &bull;
                Rate limit: ${s.rate_limit_seconds}s
              </div>
            </div>`
          )
          .join("")}
      </div>
    </div>
  `;
}

export async function renderReports(container, navigate) {
  const data = await apiRequest("/api/reports?limit=50");
  const reports = data.reports || [];
  container.innerHTML = `
    <div class="panel">
      <div class="panel-header">
        <div>
          <h2 class="panel-title">Reports &amp; Exports (${data.count})</h2>
          <p class="panel-sub">Download generated research reports in Markdown, PDF, JSON, CSV, or structured artifacts.</p>
        </div>
      </div>
      ${
        reports.length === 0
          ? `<div class="empty-state">No reports generated yet. Open a completed session's Results page to generate one.</div>`
          : `<div class="table-wrap"><table class="table">
              <thead><tr><th>Report Title</th><th>Evidence / Findings</th><th>Created</th><th>Exports</th></tr></thead>
              <tbody>
                ${reports
                  .map(
                    (r) => `<tr>
                      <td><strong>${esc(r.title)}</strong><div class="mono muted">Session: ${esc(r.session_id.slice(0, 8))}...</div></td>
                      <td class="mono">${r.evidence_count} ev / ${r.finding_count} findings</td>
                      <td class="mono">${esc(r.created_at.slice(0, 19).replace("T", " "))}</td>
                      <td style="white-space:nowrap;">
                        <button class="btn btn-sm" data-exp="${esc(r.session_id)}|${esc(r.id)}|markdown">MD</button>
                        <button class="btn btn-sm" data-exp="${esc(r.session_id)}|${esc(r.id)}|pdf">PDF</button>
                        <button class="btn btn-sm" data-exp="${esc(r.session_id)}|${esc(r.id)}|json">JSON</button>
                        <button class="btn btn-sm" data-exp="${esc(r.session_id)}|${esc(r.id)}|csv">CSV</button>
                        <button class="btn btn-sm" data-exp="${esc(r.session_id)}|${esc(r.id)}|artifacts">Artifacts</button>
                      </td>
                    </tr>`
                  )
                  .join("")}
              </tbody>
            </table></div>`
      }
    </div>
  `;

  container.querySelectorAll("[data-exp]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const [sid, rid, fmt] = btn.getAttribute("data-exp").split("|");
      triggerDownload(`/api/research/sessions/${sid}/reports/${rid}/export?format=${fmt}`);
    });
  });
}
