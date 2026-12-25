import { apiRequest, esc, showToast, statusBadge, triggerDownload } from "../api.js";

const RESUMABLE_STATUSES = new Set(["paused", "interrupted", "failed", "created"]);

function renderSafeMarkdownHtml(mdText) {
  const escaped = esc(mdText || "");
  const lines = escaped.split(/\r?\n/);
  const out = [];
  let inCode = false;
  let inList = false;
  let inTable = false;

  const closeList = () => {
    if (inList) {
      out.push("</ul>");
      inList = false;
    }
  };
  const closeTable = () => {
    if (inTable) {
      out.push("</tbody></table></div>");
      inTable = false;
    }
  };

  const formatInline = (txt) => {
    let s = txt.replace(/`([^`]+)`/g, "<code>$1</code>");
    s = s.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    s = s.replace(/\*([^*]+)\*/g, "<em>$1</em>");
    s = s.replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, '<a class="link" href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
    s = s.replace(/\[(VERIFIED FACT|COMMUNITY OPINION|UNVERIFIED CLAIM|CONFLICTING EVIDENCE)\]/g, '<span class="badge info">$1</span>');
    return s;
  };

  for (const line of lines) {
    if (line.startsWith("```")) {
      closeList();
      closeTable();
      if (!inCode) {
        out.push('<pre class="code-block">');
        inCode = true;
      } else {
        out.push("</pre>");
        inCode = false;
      }
      continue;
    }
    if (inCode) {
      out.push(line + "\n");
      continue;
    }
    if (line.startsWith("|") && line.endsWith("|")) {
      closeList();
      const cells = line.slice(1, -1).split("|").map((c) => c.trim());
      if (cells.every((c) => /^[-:]+$/.test(c))) continue;
      if (!inTable) {
        out.push('<div class="table-wrap"><table class="table"><thead><tr>');
        cells.forEach((c) => out.push(`<th>${formatInline(c)}</th>`));
        out.push("</tr></thead><tbody>");
        inTable = true;
      } else {
        out.push("<tr>");
        cells.forEach((c) => out.push(`<td>${formatInline(c)}</td>`));
        out.push("</tr>");
      }
      continue;
    }
    closeTable();

    if (line.startsWith("### ")) {
      closeList();
      out.push(`<h4 style="margin:14px 0 6px;">${formatInline(line.slice(4))}</h4>`);
    } else if (line.startsWith("## ")) {
      closeList();
      out.push(`<h3 style="margin:18px 0 8px; border-bottom:1px solid var(--border-subtle); padding-bottom:4px;">${formatInline(line.slice(3))}</h3>`);
    } else if (line.startsWith("# ")) {
      closeList();
      out.push(`<h2 style="margin:0 0 12px;">${formatInline(line.slice(2))}</h2>`);
    } else if (/^([-*]|\d+\.)\s+/.test(line)) {
      if (!inList) {
        out.push("<ul style='margin:6px 0 10px 20px;'>");
        inList = true;
      }
      out.push(`<li>${formatInline(line.replace(/^([-*]|\d+\.)\s+/, ""))}</li>`);
    } else if (!line.trim()) {
      closeList();
    } else {
      closeList();
      out.push(`<p style="margin:6px 0; color:var(--text-secondary);">${formatInline(line)}</p>`);
    }
  }
  closeList();
  closeTable();
  if (inCode) out.push("</pre>");
  return out.join("\n");
}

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
                        ${RESUMABLE_STATUSES.has(String(s.status).toLowerCase()) ? `<button class="btn btn-sm" data-resume="${esc(s.id)}">Resume</button>` : ""}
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
      try {
        await apiRequest(`/api/research/sessions/${sid}/resume`, { method: "POST" });
        showToast("Session resumed.");
        navigate("live", { sessionId: sid });
      } catch (err) {
        showToast(`Resume failed: ${err.message}`);
      }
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
          <p class="panel-sub">Preview generated reports inline or download in Markdown, PDF, JSON, CSV, or structured artifacts.</p>
        </div>
      </div>
      ${
        reports.length === 0
          ? `<div class="empty-state">No reports generated yet. Open a completed session's Results page to generate one.</div>`
          : `<div class="table-wrap"><table class="table">
              <thead><tr><th>Report Title</th><th>Evidence / Findings</th><th>Created</th><th>Preview &amp; Exports</th></tr></thead>
              <tbody>
                ${reports
                  .map(
                    (r) => `<tr>
                      <td><strong>${esc(r.title)}</strong><div class="mono muted">Session: ${esc(r.session_id.slice(0, 8))}...</div></td>
                      <td class="mono">${r.evidence_count} ev / ${r.finding_count} findings</td>
                      <td class="mono">${esc(r.created_at.slice(0, 19).replace("T", " "))}</td>
                      <td style="white-space:nowrap;">
                        <button class="btn btn-sm btn-primary" data-preview="${esc(r.session_id)}|${esc(r.id)}">Preview</button>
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
    <div id="rep-preview-modal" style="display:none; position:fixed; inset:0; background:rgba(0,0,0,0.72); z-index:999; padding:24px; overflow:auto;">
      <div class="panel" style="max-width:900px; margin:20px auto; max-height:85vh; overflow:auto;">
        <div class="panel-header">
          <h3 class="panel-title">Report Preview</h3>
          <button class="btn btn-sm" id="rep-preview-close">Close</button>
        </div>
        <div id="rep-preview-body" style="line-height:1.6;"></div>
      </div>
    </div>
  `;

  const modal = document.getElementById("rep-preview-modal");
  const modalBody = document.getElementById("rep-preview-body");
  document.getElementById("rep-preview-close")?.addEventListener("click", () => {
    if (modal) modal.style.display = "none";
  });

  container.querySelectorAll("[data-preview]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const [sid, rid] = btn.getAttribute("data-preview").split("|");
      try {
        const mdText = await apiRequest(`/api/research/sessions/${sid}/reports/${rid}/export?format=markdown`);
        if (modalBody) modalBody.innerHTML = renderSafeMarkdownHtml(mdText);
        if (modal) modal.style.display = "block";
      } catch (err) {
        showToast(`Preview failed: ${err.message}`);
      }
    });
  });

  container.querySelectorAll("[data-exp]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const [sid, rid, fmt] = btn.getAttribute("data-exp").split("|");
      triggerDownload(`/api/research/sessions/${sid}/reports/${rid}/export?format=${fmt}`);
    });
  });
}
