/**
 * Centralized API client, SSE helper, and safe DOM/download utilities.
 */

export async function apiRequest(path, options = {}) {
  const config = {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  };
  const res = await fetch(path, config);
  const contentType = res.headers.get("content-type") || "";
  const isJson = contentType.includes("application/json");
  const body = isJson ? await res.json() : await res.text();
  if (!res.ok) {
    const detail = isJson ? body.detail || JSON.stringify(body) : body;
    throw new Error(detail || `HTTP ${res.status}`);
  }
  return body;
}

export function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

export function statusBadge(status) {
  const s = String(status || "unknown").toLowerCase();
  if (
    [
      "completed",
      "authenticated",
      "accessible",
      "fallback_accessible",
      "ok",
      "verified",
      "verified_fact",
      "neon_postgres",
      "sarvam_ready",
      "configured",
      "initialized",
      "answered",
    ].includes(s)
  ) {
    return `<span class="badge ok">${esc(status)}</span>`;
  }
  if (
    [
      "running",
      "started",
      "resumed",
      "in_progress",
      "sqlite_dev",
    ].includes(s)
  ) {
    return `<span class="badge info">${esc(status)}</span>`;
  }
  if (
    [
      "paused",
      "interrupted",
      "partial",
      "preliminary",
      "login_required",
      "pending",
      "created",
      "unknown",
      "not_initialized",
      "open",
      "unverified",
      "unverified_claim",
      "community_opinion",
      "conflicting_evidence",
    ].includes(s)
  ) {
    return `<span class="badge warn">${esc(status)}</span>`;
  }
  return `<span class="badge err">${esc(status)}</span>`;
}

export function showToast(message) {
  const container = document.getElementById("toast-container");
  if (!container) return;
  const el = document.createElement("div");
  el.className = "toast";
  el.textContent = message;
  container.appendChild(el);
  setTimeout(() => el.remove(), 3500);
}

export function subscribeSessionEvents(sessionId, onEvent) {
  const source = new EventSource(`/api/research/sessions/${sessionId}/events`);
  const types = ["started", "planning", "tool_call", "synthesizing", "completed", "partial", "failed", "paused", "cancelled"];
  for (const t of types) {
    source.addEventListener(t, (e) => {
      try {
        onEvent(JSON.parse(e.data));
      } catch {
        onEvent({ event: t, data: { raw: e.data } });
      }
    });
  }
  source.onerror = () => {
    // Browser auto-reconnects unless closed
  };
  return source;
}

export function triggerDownload(url, fallbackFilename) {
  const a = document.createElement("a");
  a.href = url;
  if (fallbackFilename) a.download = fallbackFilename;
  document.body.appendChild(a);
  a.click();
  a.remove();
}
