import { apiRequest, esc, statusBadge } from "./api.js";
import { renderBrowserAccess, renderHandoffs, renderSettings } from "./views/handoffs_browser_settings.js";
import { renderHistory, renderReports, renderSources } from "./views/history_sources_reports.js";
import { renderLiveWorkspace } from "./views/live_workspace.js";
import { renderNewResearch } from "./views/new_research.js";
import { renderOverview } from "./views/overview.js";
import { renderResults } from "./views/results.js";

const VIEW_TITLES = {
  overview: "Overview",
  "new-research": "New Research",
  history: "Research History",
  sources: "Authorised Sources",
  reports: "Reports & Exports",
  handoffs: "Agent Handoffs",
  browser: "Browser Access",
  settings: "Settings",
  live: "Live Research Workspace",
  results: "Research Results",
};

let cleanupCurrentView = null;

async function refreshGlobalHealth() {
  try {
    const status = await apiRequest("/api/status");
    const dot = document.getElementById("health-dot");
    const label = document.getElementById("health-label");
    const meta = document.getElementById("health-meta");
    const badges = document.getElementById("topbar-badges");

    const ok = status.database.ok;
    dot.className = `dot ${ok ? "ok" : "err"}`;
    label.textContent = ok ? "Engine Online" : "DB Degraded";
    meta.textContent = `${status.database.mode} • ${status.registered_tools.length} tools`;

    badges.innerHTML = `
      ${statusBadge(status.database.mode)}
      ${statusBadge(status.sarvam.configured ? "sarvam_ready" : "sarvam_unconfigured")}
    `;
  } catch {
    const dot = document.getElementById("health-dot");
    if (dot) dot.className = "dot err";
    const label = document.getElementById("health-label");
    if (label) label.textContent = "Backend Offline";
  }
}

export async function navigate(view, params = {}) {
  if (typeof cleanupCurrentView === "function") {
    cleanupCurrentView();
    cleanupCurrentView = null;
  }

  document.getElementById("sidebar")?.classList.remove("open");
  document.getElementById("page-title").textContent = VIEW_TITLES[view] || "Research Engine";

  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.classList.toggle("active", btn.getAttribute("data-view") === view);
  });

  const container = document.getElementById("app-content");
  container.innerHTML = `<div class="loading-state">Loading ${esc(VIEW_TITLES[view] || view)}...</div>`;

  try {
    let cleanup = null;
    if (view === "overview") cleanup = await renderOverview(container, navigate);
    else if (view === "new-research") cleanup = await renderNewResearch(container, navigate);
    else if (view === "history") cleanup = await renderHistory(container, navigate);
    else if (view === "sources") cleanup = await renderSources(container);
    else if (view === "reports") cleanup = await renderReports(container, navigate);
    else if (view === "handoffs") cleanup = await renderHandoffs(container);
    else if (view === "browser") cleanup = await renderBrowserAccess(container);
    else if (view === "settings") cleanup = await renderSettings(container);
    else if (view === "live") cleanup = await renderLiveWorkspace(container, navigate, params);
    else if (view === "results") cleanup = await renderResults(container, navigate, params);
    if (typeof cleanup === "function") cleanupCurrentView = cleanup;
  } catch (err) {
    container.innerHTML = `<div class="error-banner"><strong>Failed to load view:</strong> ${esc(err.message)}</div>`;
  }
}

document.querySelectorAll(".nav-item").forEach((btn) => {
  btn.addEventListener("click", () => navigate(btn.getAttribute("data-view")));
});

document.getElementById("mobile-menu-btn")?.addEventListener("click", () => {
  document.getElementById("sidebar")?.classList.add("open");
});
document.getElementById("mobile-close-btn")?.addEventListener("click", () => {
  document.getElementById("sidebar")?.classList.remove("open");
});

refreshGlobalHealth();
navigate("overview");
setInterval(refreshGlobalHealth, 15000);
