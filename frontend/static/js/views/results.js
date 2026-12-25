import { apiRequest, esc, showToast, statusBadge } from "../api.js";

export async function renderResults(container, navigate, params) {
  const sessionId = params?.sessionId;
  if (!sessionId) {
    container.innerHTML = `<div class="empty-state">Select a research session from History to inspect its results.</div>`;
    return;
  }

  const [detail, findingsData, evidenceData] = await Promise.all([
    apiRequest(`/api/research/sessions/${sessionId}`),
    apiRequest(`/api/research/sessions/${sessionId}/findings`),
    apiRequest(`/api/research/sessions/${sessionId}/evidence`),
  ]);

  const findings = findingsData.findings || [];
  const evidence = evidenceData.evidence || [];
  const verified = findings.filter((f) => f.is_verified);
  const gaps = Array.from(new Set(findings.flatMap((f) => (f.structured_data || {}).gaps || [])));
  const platforms = Array.from(new Set(evidence.map((e) => e.source_platform)));

  let activeTab = "summary";
  let filterPlatform = "all";
  let minReliability = 0;

  function draw() {
    const filteredEvidence = evidence.filter(
      (e) => (filterPlatform === "all" || e.source_platform === filterPlatform) && e.reliability_score >= minReliability
    );

    container.innerHTML = `
      <div class="panel">
        <div class="panel-header">
          <div>
            <h2 class="panel-title">${esc(detail.title)}</h2>
            <p class="panel-sub">${esc(detail.problem_statement)}</p>
          </div>
          <div style="display:flex; gap:8px; flex-wrap:wrap;">
            ${statusBadge(detail.status)}
            <button class="btn btn-sm btn-primary" id="res-gen-report">Generate Report</button>
            <button class="btn btn-sm" id="res-gen-handoffs">Generate Handoffs</button>
            <button class="btn btn-sm" id="res-live-btn">Live View</button>
          </div>
        </div>

        <div class="tabs">
          <button class="tab-btn ${activeTab === "summary" ? "active" : ""}" data-tab="summary">Summary &amp; Findings (${findings.length})</button>
          <button class="tab-btn ${activeTab === "sources" ? "active" : ""}" data-tab="sources">Source Explorer (${evidence.length})</button>
          <button class="tab-btn ${activeTab === "intel" ? "active" : ""}" data-tab="intel">Competitor, Tech &amp; Pain Points</button>
          <button class="tab-btn ${activeTab === "gaps" ? "active" : ""}" data-tab="gaps">Gaps &amp; Recommendations</button>
        </div>

        <div id="res-tab-body"></div>
      </div>
    `;

    const body = document.getElementById("res-tab-body");

    if (activeTab === "summary") {
      body.innerHTML = `
        <div class="grid-4" style="margin-bottom:16px;">
          <div class="metric-box"><div class="metric-label">Total Findings</div><div class="metric-value">${findings.length}</div></div>
          <div class="metric-box"><div class="metric-label">Multi-Source Verified</div><div class="metric-value">${verified.length}</div></div>
          <div class="metric-box"><div class="metric-label">Evidence Records</div><div class="metric-value">${evidence.length}</div></div>
          <div class="metric-box"><div class="metric-label">Source Diversity</div><div class="metric-value">${platforms.length} platform(s)</div></div>
        </div>
        ${
          findings.length === 0
            ? `<div class="empty-state">No findings recorded yet for this session.</div>`
            : findings
                .map(
                  (f) => {
                    const cf = f.confidence_factors || {};
                    const cls = f.structured_data?.classification || (f.is_verified ? "verified_fact" : "unverified_claim");
                    const contradictions = f.structured_data?.contradictions || [];
                    return `<div class="metric-box" style="margin-bottom:12px;">
                      <div style="display:flex; justify-content:space-between; gap:8px; flex-wrap:wrap;">
                        <strong>${esc(f.title)}</strong>
                        <div style="display:flex; gap:6px; flex-wrap:wrap;">
                          <span class="badge">${esc(f.finding_type)}</span>
                          <span class="badge info">confidence: ${Number(f.confidence_score).toFixed(2)}</span>
                          ${statusBadge(cls)}
                        </div>
                      </div>
                      <p style="margin:8px 0; color:var(--text-secondary);">${esc(f.summary)}</p>
                      ${
                        cf.rationale
                          ? `<div class="mono muted" style="font-size:11.5px; margin-bottom:6px;">Factors: quality=${Number(cf.source_quality || 0).toFixed(2)}, independence=${Number(cf.independence || 0).toFixed(2)}, corroboration=${Number(cf.corroboration || 0).toFixed(2)}, recency=${Number(cf.recency || 0).toFixed(2)} &mdash; ${esc(cf.rationale)}</div>`
                          : ""
                      }
                      ${
                        contradictions.length > 0
                          ? `<div style="font-size:12px; color:var(--warn,#fbbf24); margin-bottom:6px;"><strong>Contradictions:</strong> ${contradictions.map((c) => esc(c)).join(" | ")}</div>`
                          : ""
                      }
                      ${
                        (f.structured_data?.supporting_urls || []).length > 0
                          ? `<div style="font-size:12px;"><strong>Sources:</strong> ${(f.structured_data.supporting_urls || [])
                              .map((u) => `<a class="link" href="${esc(u)}" target="_blank" rel="noopener noreferrer">${esc(u)}</a>`)
                              .join(" &bull; ")}</div>`
                          : ""
                      }
                    </div>`;
                  }
                )
                .join("")
        }
      `;
    } else if (activeTab === "sources") {
      body.innerHTML = `
        <div style="display:flex; gap:12px; margin-bottom:14px; flex-wrap:wrap;">
          <select class="select" id="src-filter-plat" style="width:200px;">
            <option value="all">All Platforms</option>
            ${platforms.map((p) => `<option value="${esc(p)}" ${filterPlatform === p ? "selected" : ""}>${esc(p)}</option>`).join("")}
          </select>
          <select class="select" id="src-filter-rel" style="width:200px;">
            <option value="0" ${minReliability === 0 ? "selected" : ""}>All Reliability</option>
            <option value="0.6" ${minReliability === 0.6 ? "selected" : ""}>Reliability &ge; 0.60</option>
            <option value="0.8" ${minReliability === 0.8 ? "selected" : ""}>Reliability &ge; 0.80</option>
          </select>
        </div>
        ${
          filteredEvidence.length === 0
            ? `<div class="empty-state">No evidence matches the current filters.</div>`
            : `<div class="table-wrap"><table class="table">
                <thead><tr><th>Platform</th><th>Title &amp; Excerpt</th><th>Type</th><th>Reliability</th></tr></thead>
                <tbody>
                  ${filteredEvidence
                    .map(
                      (e) => `<tr>
                        <td><span class="badge">${esc(e.source_platform)}</span></td>
                        <td>
                          <a class="link" href="${esc(e.url)}" target="_blank" rel="noopener noreferrer"><strong>${esc(e.title || e.url)}</strong></a>
                          <div class="muted" style="font-size:12px; margin-top:4px;">${esc(e.excerpt.slice(0, 220))}</div>
                        </td>
                        <td class="mono">${esc(e.evidence_type)}</td>
                        <td class="mono">${Number(e.reliability_score).toFixed(2)}</td>
                      </tr>`
                    )
                    .join("")}
                </tbody>
              </table></div>`
        }
      `;
      document.getElementById("src-filter-plat")?.addEventListener("change", (ev) => {
        filterPlatform = ev.target.value;
        draw();
      });
      document.getElementById("src-filter-rel")?.addEventListener("change", (ev) => {
        minReliability = Number(ev.target.value);
        draw();
      });
    } else if (activeTab === "intel") {
      const specialized = findings.filter((f) => ["competitor", "technical", "pain_point", "dataset", "academic"].includes(f.finding_type));
      body.innerHTML =
        specialized.length === 0
          ? `<div class="empty-state">No specialized competitor, technical, or pain-point findings recorded for this session.</div>`
          : specialized
              .map(
                (f) => `<div class="metric-box" style="margin-bottom:10px;">
                  <div style="display:flex; justify-content:space-between;"><strong>${esc(f.title)}</strong><span class="badge info">${esc(f.finding_type)}</span></div>
                  <p style="margin:6px 0 0; color:var(--text-secondary);">${esc(f.summary)}</p>
                </div>`
              )
              .join("");
    } else {
      body.innerHTML = `
        <h4 style="margin-top:0;">Identified Research Gaps &amp; Unverified Claims</h4>
        ${
          gaps.length === 0
            ? `<div class="muted" style="margin-bottom:16px;">No explicit gaps flagged.</div>`
            : `<ul>${gaps.map((g) => `<li>${esc(g)}</li>`).join("")}</ul>`
        }
        <h4>Actionable Recommendations</h4>
        ${
          verified.length === 0
            ? `<div class="empty-state">Insufficient multi-source verified findings to issue strong recommendations.</div>`
            : `<ul>${verified.map((v) => `<li><strong>${esc(v.title)}:</strong> ${esc(v.summary)}</li>`).join("")}</ul>`
        }
      `;
    }

    container.querySelectorAll("[data-tab]").forEach((btn) => {
      btn.addEventListener("click", () => {
        activeTab = btn.getAttribute("data-tab");
        draw();
      });
    });

    document.getElementById("res-live-btn")?.addEventListener("click", () => navigate("live", { sessionId }));
    document.getElementById("res-gen-report")?.addEventListener("click", async () => {
      try {
        await apiRequest(`/api/research/sessions/${sessionId}/reports`, { method: "POST" });
        showToast("Report generated.");
        navigate("reports");
      } catch (err) {
        showToast(`Failed: ${err.message}`);
      }
    });
    document.getElementById("res-gen-handoffs")?.addEventListener("click", async () => {
      try {
        await apiRequest(`/api/research/sessions/${sessionId}/handoffs`, { method: "POST", body: JSON.stringify({}) });
        showToast("4-agent handoff packages generated.");
        navigate("handoffs");
      } catch (err) {
        showToast(`Failed: ${err.message}`);
      }
    });
  }

  draw();
}
