import { apiRequest, esc, showToast, statusBadge } from "../api.js";

export async function renderOverview(container, navigate) {
  const [statusData, sessions, reportsData, browserData] = await Promise.all([
    apiRequest("/api/status"),
    apiRequest("/api/research/sessions?limit=8"),
    apiRequest("/api/reports?limit=5"),
    apiRequest("/api/browser/status"),
  ]);

  const stats = statusData.stats || {};
  const totalSessions = stats.total_sessions ?? sessions.length;
  const completedSessions = stats.completed_sessions ?? sessions.filter((s) => s.status === "completed").length;
  const totalReports = stats.total_reports ?? reportsData.count;
  const totalFindings = stats.total_findings ?? 0;
  const totalEvidence = stats.total_evidence ?? 0;
  const authSources = (browserData.sources || []).filter((s) => s.is_authenticated || s.status === "accessible");

  container.innerHTML = `
    <div class="panel">
      <div class="panel-header">
        <div>
          <h2 class="panel-title">Autonomous Deep Research Workspace</h2>
          <p class="panel-sub">Launch a multi-source investigation backed by Sarvam AI, isolated Chromium, and verified evidence tracking.</p>
        </div>
        <button class="btn btn-primary" id="ov-new-btn">New Research</button>
      </div>
      <form id="ov-quick-form" class="grid-2" style="align-items:end;">
        <div class="form-group" style="margin-bottom:0;">
          <label class="field-label" for="ov-problem">Quick Research Prompt</label>
          <input class="input" id="ov-problem" placeholder="e.g. Analyze local-first AI research tools, pain points, and open-source gaps..." required minlength="10" />
        </div>
        <div style="display:flex; gap:10px;">
          <button type="submit" class="btn btn-primary">Start Quick Investigation</button>
          <button type="button" class="btn" id="ov-browser-btn">Check Browser Access</button>
        </div>
      </form>
    </div>

    <div class="grid-4">
      <div class="metric-box">
        <div class="metric-label">Research Sessions</div>
        <div class="metric-value">${totalSessions} <span class="muted" style="font-size:12px;">(${completedSessions} done)</span></div>
      </div>
      <div class="metric-box">
        <div class="metric-label">Evidence / Findings</div>
        <div class="metric-value">${totalEvidence} <span class="muted" style="font-size:12px;">/ ${totalFindings}</span></div>
      </div>
      <div class="metric-box">
        <div class="metric-label">Completed Reports</div>
        <div class="metric-value">${totalReports}</div>
      </div>
      <div class="metric-box">
        <div class="metric-label">Verified Sources</div>
        <div class="metric-value">${authSources.length} / ${statusData.registered_sources.length}</div>
      </div>
    </div>

    <div class="grid-2">
      <div class="panel">
        <div class="panel-header">
          <h3 class="panel-title">Recent Research Sessions</h3>
          <button class="btn btn-sm" id="ov-history-btn">View All</button>
        </div>
        ${
          sessions.length === 0
            ? `<div class="empty-state">No research sessions yet. Start one above.</div>`
            : `<div class="table-wrap"><table class="table">
                <thead><tr><th>Title</th><th>Status</th><th>Action</th></tr></thead>
                <tbody>
                  ${sessions
                    .slice(0, 5)
                    .map(
                      (s) => `<tr>
                        <td><strong>${esc(s.title)}</strong><div class="muted" style="font-size:12px;">${esc(s.problem_statement.slice(0, 75))}...</div></td>
                        <td>${statusBadge(s.status)}</td>
                        <td style="white-space:nowrap;">
                          <button class="btn btn-sm" data-open-live="${esc(s.id)}">Live</button>
                          <button class="btn btn-sm" data-open-results="${esc(s.id)}">Results</button>
                        </td>
                      </tr>`
                    )
                    .join("")}
                </tbody>
              </table></div>`
        }
      </div>

      <div class="panel">
        <div class="panel-header">
          <h3 class="panel-title">Agent Health &amp; Source Status</h3>
          <button class="btn btn-sm" id="ov-settings-btn">Settings</button>
        </div>
        <div style="display:flex; flex-direction:column; gap:10px;">
          <div class="metric-box" style="display:flex; justify-content:space-between; align-items:center;">
            <span>Database (${esc(statusData.database.mode)})</span>
            ${statusBadge(statusData.database.ok ? "ok" : "error")}
          </div>
          <div class="metric-box" style="display:flex; justify-content:space-between; align-items:center;">
            <span>Sarvam AI (${esc(statusData.sarvam.model || "not configured")})</span>
            ${statusBadge(statusData.sarvam.configured ? "ok" : "missing_env")}
          </div>
          <div class="metric-box" style="display:flex; justify-content:space-between; align-items:center;">
            <span>Isolated Browser Profile</span>
            ${statusBadge(statusData.browser.profile_initialized ? "initialized" : "not_initialized")}
          </div>
          <div class="metric-box" style="display:flex; justify-content:space-between; align-items:center;">
            <span>Completed Reports</span>
            <span class="mono">${reportsData.count}</span>
          </div>
        </div>
      </div>
    </div>
  `;

  document.getElementById("ov-new-btn")?.addEventListener("click", () => navigate("new-research"));
  document.getElementById("ov-history-btn")?.addEventListener("click", () => navigate("history"));
  document.getElementById("ov-browser-btn")?.addEventListener("click", () => navigate("browser"));
  document.getElementById("ov-settings-btn")?.addEventListener("click", () => navigate("settings"));

  container.querySelectorAll("[data-open-live]").forEach((btn) => {
    btn.addEventListener("click", () => navigate("live", { sessionId: btn.getAttribute("data-open-live") }));
  });
  container.querySelectorAll("[data-open-results]").forEach((btn) => {
    btn.addEventListener("click", () => navigate("results", { sessionId: btn.getAttribute("data-open-results") }));
  });

  document.getElementById("ov-quick-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const problem = document.getElementById("ov-problem").value.trim();
    if (problem.length < 10) return;
    try {
      const created = await apiRequest("/api/research/sessions", {
        method: "POST",
        body: JSON.stringify({
          title: problem.slice(0, 65),
          problem_statement: problem,
          config_json: { research_mode: "quick", max_iterations: 4, max_execution_seconds: 150 },
        }),
      });
      await apiRequest(`/api/research/sessions/${created.id}/start`, { method: "POST" });
      showToast("Quick research started.");
      navigate("live", { sessionId: created.id });
    } catch (err) {
      showToast(`Failed to start: ${err.message}`);
    }
  });
}
