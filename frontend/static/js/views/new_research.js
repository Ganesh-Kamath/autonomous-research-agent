import { apiRequest, esc, showToast } from "../api.js";

const FOCUS_AREAS = [
  "Competitor Intelligence",
  "User Pain Points",
  "Technical Feasibility & GitHub",
  "Academic Literature",
  "Dataset Opportunities",
  "Risks & Constraints",
];

export async function renderNewResearch(container, navigate) {
  const sourcesData = await apiRequest("/api/sources");
  const sources = sourcesData.sources || [];

  container.innerHTML = `
    <div class="panel">
      <div class="panel-header">
        <div>
          <h2 class="panel-title">Create Research Investigation</h2>
          <p class="panel-sub">Define your problem statement. Sensible hackathon defaults are pre-selected.</p>
        </div>
      </div>

      <form id="new-research-form">
        <div class="form-group">
          <label class="field-label" for="nr-title">Research Title</label>
          <input class="input" id="nr-title" placeholder="e.g. Multi-Agent Research Platform Evaluation" required minlength="3" />
        </div>

        <div class="form-group">
          <label class="field-label" for="nr-problem">Problem Statement</label>
          <textarea class="textarea" id="nr-problem" placeholder="Describe the problem, target users, constraints, and what decisions this research should inform..." required minlength="10"></textarea>
        </div>

        <div class="grid-3">
          <div class="form-group">
            <label class="field-label" for="nr-mode">Research Depth</label>
            <select class="select" id="nr-mode">
              <option value="quick">Quick Research (4 iterations, ~2.5 min)</option>
              <option value="comprehensive" selected>Comprehensive Research (8 iterations, ~5 min)</option>
            </select>
          </div>
          <div class="form-group">
            <label class="field-label" for="nr-iters">Max Iterations</label>
            <input class="input" type="number" id="nr-iters" value="8" min="1" max="16" />
          </div>
          <div class="form-group">
            <label class="field-label" for="nr-timeout">Max Duration (seconds)</label>
            <input class="input" type="number" id="nr-timeout" value="300" min="30" max="600" />
          </div>
        </div>

        <div class="form-group">
          <label class="field-label">Authorised Sources</label>
          <div class="checkbox-grid">
            ${sources
              .map(
                (s) => `<label class="chip-check">
                  <input type="checkbox" name="nr-sources" value="${esc(s.key)}" ${s.key !== "linkedin" ? "checked" : ""} />
                  <span>${esc(s.name)}</span>
                </label>`
              )
              .join("")}
          </div>
        </div>

        <div class="form-group">
          <label class="field-label">Focus Areas</label>
          <div class="checkbox-grid">
            ${FOCUS_AREAS.map(
              (area, i) => `<label class="chip-check">
                <input type="checkbox" name="nr-focus" value="${esc(area)}" ${i < 4 ? "checked" : ""} />
                <span>${esc(area)}</span>
              </label>`
            ).join("")}
          </div>
        </div>

        <div style="display:flex; gap:10px; justify-content:flex-end;">
          <button type="button" class="btn" id="nr-cancel-btn">Cancel</button>
          <button type="submit" class="btn btn-primary" id="nr-submit-btn">Start Investigation</button>
        </div>
      </form>
    </div>
  `;

  const modeSelect = document.getElementById("nr-mode");
  const itersInput = document.getElementById("nr-iters");
  const timeoutInput = document.getElementById("nr-timeout");

  modeSelect?.addEventListener("change", () => {
    if (modeSelect.value === "quick") {
      itersInput.value = "4";
      timeoutInput.value = "150";
    } else {
      itersInput.value = "8";
      timeoutInput.value = "300";
    }
  });

  document.getElementById("nr-cancel-btn")?.addEventListener("click", () => navigate("overview"));

  document.getElementById("new-research-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = document.getElementById("nr-submit-btn");
    btn.disabled = true;
    btn.textContent = "Starting...";

    const selectedSources = Array.from(document.querySelectorAll('input[name="nr-sources"]:checked')).map((el) => el.value);
    const selectedFocus = Array.from(document.querySelectorAll('input[name="nr-focus"]:checked')).map((el) => el.value);

    try {
      const created = await apiRequest("/api/research/sessions", {
        method: "POST",
        body: JSON.stringify({
          title: document.getElementById("nr-title").value.trim(),
          problem_statement: document.getElementById("nr-problem").value.trim(),
          config_json: {
            research_mode: modeSelect.value,
            max_iterations: Number(itersInput.value) || 8,
            max_execution_seconds: Number(timeoutInput.value) || 300,
            target_sources: selectedSources,
            focus_areas: selectedFocus,
          },
        }),
      });
      await apiRequest(`/api/research/sessions/${created.id}/start`, { method: "POST" });
      showToast("Autonomous research started.");
      navigate("live", { sessionId: created.id });
    } catch (err) {
      showToast(`Error: ${err.message}`);
      btn.disabled = false;
      btn.textContent = "Start Investigation";
    }
  });
}
