import { apiRequest, esc, showToast, statusBadge } from "../api.js";

export async function renderHandoffs(container) {
  const [handoffsData, sessions] = await Promise.all([
    apiRequest("/api/handoffs?limit=50"),
    apiRequest("/api/research/sessions?limit=20"),
  ]);
  const handoffs = handoffsData.handoffs || [];

  container.innerHTML = `
    <div class="panel">
      <div class="panel-header">
        <div>
          <h2 class="panel-title">Inter-Agent Handoff Packages</h2>
          <p class="panel-sub">Versioned structured JSON outputs for Developer, UI/UX, QA, and Data agents.</p>
        </div>
      </div>
      <div style="display:flex; gap:10px; align-items:center; flex-wrap:wrap;">
        <select class="select" id="ho-session-select" style="max-width:360px;">
          <option value="">Select a research session to generate handoffs...</option>
          ${sessions.map((s) => `<option value="${esc(s.id)}">${esc(s.title)}</option>`).join("")}
        </select>
        <button class="btn btn-primary btn-sm" id="ho-gen-btn">Generate 4-Agent Handoffs</button>
      </div>
    </div>

    <div class="panel">
      <div class="panel-header"><h3 class="panel-title">Generated Packages (${handoffs.length})</h3></div>
      ${
        handoffs.length === 0
          ? `<div class="empty-state">No handoff packages generated yet.</div>`
          : handoffs
              .map(
                (h) => `<div class="metric-box" style="margin-bottom:12px;">
                  <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px;">
                    <div>
                      <strong>Target Agent: ${esc(h.target_agent.toUpperCase())}</strong>
                      <span class="badge info" style="margin-left:8px;">v${esc(h.schema_version)}</span>
                      <span class="mono muted" style="margin-left:8px;">Session ${esc(h.session_id.slice(0, 8))}</span>
                    </div>
                    <button class="btn btn-sm" data-dl-handoff="${esc(h.id)}">Download JSON</button>
                  </div>
                  <pre class="code-block" style="margin-top:10px; max-height:180px;">${esc(JSON.stringify(h.payload, null, 2))}</pre>
                </div>`
              )
              .join("")
      }
    </div>
  `;

  document.getElementById("ho-gen-btn")?.addEventListener("click", async () => {
    const sid = document.getElementById("ho-session-select").value;
    if (!sid) {
      showToast("Select a research session first.");
      return;
    }
    await apiRequest(`/api/research/sessions/${sid}/handoffs`, { method: "POST", body: JSON.stringify({}) });
    showToast("Handoffs generated.");
    renderHandoffs(container);
  });

  container.querySelectorAll("[data-dl-handoff]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const id = btn.getAttribute("data-dl-handoff");
      const pkg = handoffs.find((x) => x.id === id);
      if (!pkg) return;
      const blob = new Blob([JSON.stringify(pkg.payload, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `handoff_${pkg.target_agent}_v${pkg.schema_version}.json`;
      a.click();
      URL.revokeObjectURL(url);
    });
  });
}

export async function renderBrowserAccess(container) {
  const [browserData, sourcesData] = await Promise.all([
    apiRequest("/api/browser/status"),
    apiRequest("/api/sources"),
  ]);
  const statusMap = Object.fromEntries((browserData.sources || []).map((s) => [s.source_key, s]));
  const sources = sourcesData.sources || [];

  container.innerHTML = `
    <div class="panel">
      <div class="panel-header">
        <div>
          <h2 class="panel-title">Isolated Browser Access Management</h2>
          <p class="panel-sub">Authentication is stored locally in <span class="mono">${esc(browserData.profile.profile_dir)}</span> and is never uploaded or committed to GitHub.</p>
        </div>
        <div style="display:flex; gap:8px; flex-wrap:wrap;">
          <button class="btn btn-primary btn-sm" id="br-setup-btn">Launch Auth Setup</button>
          <button class="btn btn-sm" id="br-check-btn">Check All Sessions</button>
          <button class="btn btn-sm" id="br-refresh-btn">Refresh</button>
        </div>
      </div>

      <div class="table-wrap">
        <table class="table">
          <thead><tr><th>Source</th><th>Status</th><th>Auth Required</th><th>Last Checked</th><th>Detail</th><th>Login</th></tr></thead>
          <tbody>
            ${sources
              .map((s) => {
                const st = statusMap[s.key];
                return `<tr>
                  <td><strong>${esc(s.name)}</strong><div class="mono muted">${esc(s.base_url)}</div></td>
                  <td>${statusBadge(st ? st.status : "unknown")}</td>
                  <td>${s.requires_auth ? "Yes" : "Optional"}</td>
                  <td class="mono">${st && st.last_checked_at ? esc(st.last_checked_at.slice(0, 19).replace("T", " ")) : "Never"}</td>
                  <td class="muted" style="font-size:12px;">${esc(st ? st.detail : "Run Check All Sessions to verify.")}</td>
                  <td><button class="btn btn-sm" data-login-source="${esc(s.key)}">Open Login</button></td>
                </tr>`;
              })
              .join("")}
          </tbody>
        </table>
      </div>
    </div>
  `;

  document.getElementById("br-setup-btn")?.addEventListener("click", async () => {
    try {
      const res = await apiRequest("/api/browser/setup", { method: "POST", body: JSON.stringify({}) });
      showToast(res.message || "Setup browser opened.");
      renderBrowserAccess(container);
    } catch (err) {
      showToast(`Setup failed: ${err.message}`);
    }
  });
  container.querySelectorAll("[data-login-source]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const sourceKey = btn.getAttribute("data-login-source");
      try {
        const res = await apiRequest("/api/browser/setup", {
          method: "POST",
          body: JSON.stringify({ source_key: sourceKey }),
        });
        showToast(res.message || `Opened login for ${sourceKey}.`);
      } catch (err) {
        showToast(`Login launch failed: ${err.message}`);
      }
    });
  });
  document.getElementById("br-check-btn")?.addEventListener("click", async () => {
    showToast("Checking all 7 sources in headless mode...");
    try {
      await apiRequest("/api/browser/check", { method: "POST", body: JSON.stringify({}) });
      showToast("Source access check complete.");
      renderBrowserAccess(container);
    } catch (err) {
      showToast(`Check failed: ${err.message}`);
    }
  });
  document.getElementById("br-refresh-btn")?.addEventListener("click", () => renderBrowserAccess(container));
}

export async function renderSettings(container) {
  const cfg = await apiRequest("/api/settings");
  container.innerHTML = `
    <div class="grid-2">
      <div class="panel">
        <div class="panel-header"><h2 class="panel-title">AI &amp; Database Configuration</h2></div>
        <div style="display:flex; flex-direction:column; gap:10px;">
          <div class="metric-box" style="display:flex; justify-content:space-between;">
            <span>Sarvam AI</span>
            ${statusBadge(cfg.sarvam.configured ? "configured" : "missing_env")}
          </div>
          <div class="metric-box">
            <div class="metric-label">Sarvam Model</div>
            <div class="mono">${esc(cfg.sarvam.model || "Not set (configure SARVAM_MODEL in .env)")}</div>
          </div>
          <div class="metric-box" style="display:flex; justify-content:space-between;">
            <span>Database (${esc(cfg.database.mode)})</span>
            ${statusBadge(cfg.database.ok ? "ok" : "error")}
          </div>
          <div class="metric-box">
            <div class="metric-label">Database Detail</div>
            <div class="mono">${esc(cfg.database.detail)}</div>
          </div>
        </div>
      </div>

      <div class="panel">
        <div class="panel-header"><h2 class="panel-title">Browser &amp; Research Limits</h2></div>
        <div style="display:flex; flex-direction:column; gap:10px;">
          <div class="metric-box">
            <div class="metric-label">Max Concurrent Tabs / Headless</div>
            <div class="mono">${cfg.browser.max_concurrent_tabs} tabs &bull; headless=${cfg.browser.headless}</div>
          </div>
          <div class="metric-box">
            <div class="metric-label">Research Bounds</div>
            <div class="mono">${cfg.research_limits.max_iterations} iters &bull; ${cfg.research_limits.max_execution_seconds}s max &bull; ${cfg.research_limits.per_source_limit}/source</div>
          </div>
          <div class="metric-box">
            <div class="metric-label">Timeouts</div>
            <div class="mono">Nav: ${cfg.browser.navigation_timeout_ms}ms &bull; Tool: ${cfg.research_limits.default_tool_timeout_seconds}s &bull; Exp: ${cfg.research_limits.experiment_timeout_seconds}s</div>
          </div>
        </div>
      </div>
    </div>

    <div class="panel">
      <div class="panel-header"><h3 class="panel-title">Environment Setup (.env)</h3></div>
      <p class="panel-sub">Secrets are never stored in browser storage or displayed in the UI. Configure <span class="mono">.env</span> from <span class="mono">.env.example</span>:</p>
      <pre class="code-block" style="margin-top:10px;">SARVAM_API_KEY=&lt;your-sarvam-key&gt;
SARVAM_MODEL=&lt;your-sarvam-model&gt;
DATABASE_URL=postgresql+asyncpg://USER:PASSWORD@HOST/neondb?sslmode=require</pre>
    </div>
  `;
}
