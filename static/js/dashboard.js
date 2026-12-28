/* AIML-Based Traffic Management System — Vadodara Smart Traffic Dashboard
 * Zero fake data: all metrics, charts, and statuses come strictly from Flask API & SocketIO.
 */

(() => {
  const PAGE_TITLES = {
    overview: "Command Overview",
    camera: "Live Camera & AI Detection",
    density: "Traffic Density Analysis",
    signals: "Adaptive Signal Simulation",
    emergency: "Emergency Priority Simulation",
    analytics: "Analytics & Reports",
    history: "Detection History",
    settings: "System Settings",
  };

  let analyticsMode = "all";
  let autoCycleEnabled = true;
  let lastSignalsState = null;
  const charts = {};

  // ------------------------------------------------------------------
  // Helpers
  // ------------------------------------------------------------------
  const $ = (id) => document.getElementById(id);

  function showToast(message, type = "info") {
    const container = $("toastContainer");
    if (!container) return;
    const el = document.createElement("div");
    el.className = `toast-item ${type === "error" ? "err" : type === "success" ? "ok" : ""}`;
    el.textContent = message;
    container.appendChild(el);
    setTimeout(() => el.remove(), 4500);
  }

  function escapeHtml(str) {
    return String(str ?? "").replace(/[&<>"']/g, (m) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[m]));
  }

  function formatTime(iso) {
    if (!iso) return "—";
    try {
      return new Date(iso).toLocaleString();
    } catch {
      return iso;
    }
  }

  function getCsrfToken() {
    return document.querySelector('meta[name="csrf-token"]')?.getAttribute("content") || "";
  }

  async function apiFetch(url, options = {}) {
    const isFormData = options.body instanceof FormData;
    const method = (options.method || "GET").toUpperCase();
    const headers = isFormData ? {} : { "Content-Type": "application/json" };
    if (options.headers) {
      Object.assign(headers, options.headers);
    }
    if (method !== "GET" && method !== "HEAD" && method !== "OPTIONS") {
      const csrfToken = getCsrfToken();
      if (csrfToken) headers["X-CSRF-Token"] = csrfToken;
    }
    const res = await fetch(url, {
      credentials: "same-origin",
      ...options,
      headers,
    });
    if (res.status === 401 && url !== "/api/health") {
      window.location.href = "/login?next=" + encodeURIComponent(window.location.pathname);
      return { ok: false, status: 401, data: { ok: false, error: "Authentication required." } };
    }
    const data = await res.json().catch(() => ({}));
    return { ok: res.ok && data.ok !== false, status: res.status, data };
  }

  function setLevelBadge(el, level) {
    if (!el) return;
    const lv = String(level || "LOW").toUpperCase();
    el.textContent = lv;
    el.className = el.id === "denLevelBadge" ? "badge-level fs-6 " : "badge-level ";
    if (lv === "VERY HIGH") el.className += "level-very-high";
    else if (lv === "HIGH") el.className += "level-high";
    else if (lv === "MEDIUM") el.className += "level-medium";
    else el.className += "level-low";
  }

  // ------------------------------------------------------------------
  // Navigation
  // ------------------------------------------------------------------
  function switchSection(section) {
    if (!PAGE_TITLES[section]) section = "overview";
    document.querySelectorAll(".content-section").forEach((s) => s.classList.remove("active"));
    document.querySelectorAll(".sidebar-nav .nav-item").forEach((n) => n.classList.remove("active"));
    const target = $(`section-${section}`);
    const nav = document.querySelector(`.sidebar-nav .nav-item[data-section="${section}"]`);
    if (target) target.classList.add("active");
    if (nav) nav.classList.add("active");
    $("pageTitle").textContent = PAGE_TITLES[section];
    $("sidebar").classList.remove("open");

    if (section === "analytics") loadAnalytics();
    if (section === "history") loadHistory();
    if (section === "emergency") loadEmergencyHistory();
    if (section === "signals") loadSignals();
    if (section === "density") loadDensityHistoryChart();
  }

  document.querySelectorAll(".sidebar-nav .nav-item").forEach((item) => {
    item.addEventListener("click", (e) => {
      e.preventDefault();
      switchSection(item.dataset.section);
    });
  });

  document.querySelectorAll("[data-jump]").forEach((btn) => {
    btn.addEventListener("click", () => switchSection(btn.dataset.jump));
  });

  $("openSidebarBtn")?.addEventListener("click", () => $("sidebar").classList.add("open"));
  $("closeSidebarBtn")?.addEventListener("click", () => $("sidebar").classList.remove("open"));

  // ------------------------------------------------------------------
  // UI Renderers
  // ------------------------------------------------------------------
  function updateHeaderStatus(stats) {
    const camPill = $("topCameraPill");
    const camText = $("topCameraText");
    const statusLabel = stats.status_label || "CAMERA NOT CONNECTED";
    camText.textContent = statusLabel;
    camPill.className = "status-pill ";
    if (statusLabel.includes("LIVE CAMERA CONNECTED")) {
      camPill.className += "pill-live";
      camPill.querySelector("i").className = "bi bi-broadcast";
    } else if (statusLabel.includes("RECORDED VIDEO")) {
      camPill.className += "pill-demo";
      camPill.querySelector("i").className = "bi bi-film";
    } else if (statusLabel.includes("DISCONNECTED") || statusLabel.includes("ERROR")) {
      camPill.className += "pill-error";
      camPill.querySelector("i").className = "bi bi-exclamation-circle";
    } else {
      camPill.className += "pill-muted";
      camPill.querySelector("i").className = "bi bi-camera-video-off";
    }

    const aiPill = $("topAiPill");
    const aiLabel = stats.ai_status_label || (stats.ai_model?.loaded ? "AI MODEL READY" : "AI MODEL NOT READY");
    $("topAiText").textContent = aiLabel;
    aiPill.className = `status-pill ${aiLabel === "AI MODEL READY" ? "pill-live" : "pill-error"}`;

    $("topFpsText").textContent = `${Number(stats.fps || 0).toFixed(1)} FPS`;

    const isRecordedActive = stats.mode === "RECORDED_VIDEO" && stats.running;
    $("recordedBanner").classList.toggle("d-none", !isRecordedActive);
  }

  function renderStats(stats) {
    if (!stats) return;
    updateHeaderStatus(stats);

    if (stats.location) {
      $("sidebarLocation").textContent = stats.location;
      $("headerLocation").textContent = stats.location;
    }

    const counts = stats.crossings_by_category || {};
    $("kpiActiveVehicles").textContent = stats.active_vehicles ?? 0;
    $("kpiTotalCrossings").textContent = stats.total_crossings ?? 0;
    $("kpiCars").textContent = counts.car ?? 0;
    $("kpiMotorcycles").textContent = counts.motorcycle ?? 0;
    $("kpiBuses").textContent = counts.bus ?? 0;
    $("kpiTrucks").textContent = counts.truck ?? 0;

    $("overviewSourceLabel").textContent = stats.source_label || "No camera connected";
    $("metaMonitoringStatus").textContent = stats.status_label || "CAMERA NOT CONNECTED";
    $("metaFps").textContent = Number(stats.fps || 0).toFixed(1);
    $("metaInferenceMs").textContent = `${Number(stats.inference_ms || 0).toFixed(0)} ms`;
    $("metaLastUpdate").textContent = formatTime(stats.last_update_at);

    // Camera view metrics
    $("camViewSubtitle").textContent = stats.status_label || "CAMERA NOT CONNECTED";
    $("camModeValue").textContent = stats.mode || "NONE";
    $("camFpsValue").textContent = Number(stats.fps || 0).toFixed(1);
    $("camFramesValue").textContent = stats.frames_processed ?? 0;
    $("camUniqueSeenValue").textContent = stats.unique_seen ?? 0;
    $("camActiveValue").textContent = stats.active_vehicles ?? 0;

    const errBox = $("camErrorBox");
    if (stats.last_error) {
      errBox.textContent = stats.last_error;
      errBox.classList.remove("d-none");
    } else {
      errBox.classList.add("d-none");
    }

    // Density overview + dedicated density section
    const d = stats.density || {};
    const dpct = Number(d.density_percentage || 0).toFixed(1);
    const opct = Number(d.occupancy_percentage || 0).toFixed(1);
    $("ovDensityPct").textContent = `${dpct}%`;
    $("ovOccupancyPct").textContent = `${opct}%`;
    $("ovDensityBar").style.width = `${Math.min(100, Number(dpct))}%`;
    setLevelBadge($("ovDensityBadge"), d.density_level);
    $("ovDensityMsg").textContent = d.warning_message || d.scope_note || "Monitored camera field of view only.";

    $("denCount").textContent = d.vehicle_count ?? 0;
    $("denPct").textContent = `${dpct}%`;
    $("denOcc").textContent = `${opct}%`;
    setLevelBadge($("denLevelBadge"), d.density_level);
    $("denLastUpdate").textContent = `Updated: ${formatTime(d.last_update_at)}`;
    if (d.thresholds) {
      $("denThresholdsNote").textContent =
        `Thresholds: LOW ≤ ${d.thresholds.low_max} | MEDIUM ≤ ${d.thresholds.medium_max} | HIGH ≤ ${d.thresholds.high_max}`;
    }
    const congBox = $("congestionAlertBox");
    if (d.congestion_warning && d.warning_message) {
      $("congestionWarningText").textContent = d.warning_message;
      congBox.classList.remove("d-none");
    } else {
      congBox.classList.add("d-none");
    }

    if (Array.isArray(stats.recent_detections)) {
      renderRecentDetections(stats.recent_detections, stats.recent_source);
    }

    if (stats.active_emergency !== undefined) {
      renderEmergencyBanner(stats.active_emergency);
    }
  }

  function renderRecentDetections(rows, sourceNote) {
    const tbody = $("recentDetectionsBody");
    if (sourceNote === "active_session") {
      $("recentSourceNote").textContent = "Showing live unique crossings from current session";
    } else if (sourceNote === "database") {
      $("recentSourceNote").textContent = "Showing most recent crossings stored in MongoDB";
    }
    if (!rows.length) {
      tbody.innerHTML = '<tr><td colspan="7" class="text-center text-secondary py-4">No detections recorded yet. Start the webcam, connect an IP/RTSP camera, or process a recorded demo video.</td></tr>';
      return;
    }
    tbody.innerHTML = rows.map((r) => {
      const modeBadge = r.is_live
        ? '<span class="badge bg-success-subtle text-success border border-success-subtle">LIVE</span>'
        : '<span class="badge bg-warning-subtle text-warning border border-warning-subtle">RECORDED</span>';
      return `<tr>
        <td class="font-monospace">#${escapeHtml(r.tracking_id)}</td>
        <td class="text-capitalize fw-semibold">${escapeHtml(r.category)}</td>
        <td>${(Number(r.confidence || 0) * 100).toFixed(1)}%</td>
        <td>${escapeHtml(r.direction || "—")}</td>
        <td>${modeBadge}</td>
        <td class="text-truncate" style="max-width:190px">${escapeHtml(r.camera_source)}</td>
        <td class="small text-secondary">${escapeHtml(formatTime(r.detected_at))}</td>
      </tr>`;
    }).join("");
  }

  function renderEmergencyBanner(alert) {
    const banner = $("emergencyBanner");
    if (!alert) {
      banner.classList.add("d-none");
      return;
    }
    $("emergencyBannerTitle").textContent =
      `EMERGENCY PRIORITY ACTIVE: ${alert.vehicle_type.toUpperCase()} — ${alert.direction.toUpperCase()} APPROACH (MANUAL SIMULATION)`;
    $("emergencyBannerDesc").textContent = alert.description || "Safe signal transition engaged.";
    banner.classList.remove("d-none");
  }

  function renderSignals(sig) {
    if (!sig || !Array.isArray(sig.directions)) return;
    lastSignalsState = sig;
    autoCycleEnabled = !!sig.auto_cycle_enabled;
    $("sigActiveDir").textContent = sig.active_direction;
    $("sigPhase").textContent = sig.phase;
    $("sigCycleCount").textContent = sig.cycle_count ?? 0;
    $("toggleAutoCycleBtn").innerHTML = `<i class="bi bi-arrow-repeat me-1"></i>Auto: ${autoCycleEnabled ? "ON" : "OFF"}`;

    $("miniSignalsGrid").innerHTML = sig.directions.map((d) => `
      <div class="mini-signal-tile">
        <div>
          <div class="fw-bold small">${escapeHtml(d.direction)}</div>
          <div class="text-secondary" style="font-size:0.68rem">${d.vehicle_count} veh • ${d.remaining_seconds}s</div>
        </div>
        <span class="sig-dot ${escapeHtml(d.state)}"></span>
      </div>
    `).join("");

    $("intersectionVisualizer").innerHTML = sig.directions.map((d) => {
      const cardCls = d.is_emergency_override
        ? "signal-card is-emergency"
        : d.state === "GREEN"
          ? "signal-card is-green"
          : d.state === "YELLOW"
            ? "signal-card is-yellow"
            : "signal-card";
      return `<div class="${cardCls}">
        <div class="traffic-housing">
          <div class="lamp red ${d.state === "RED" ? "on" : ""}"></div>
          <div class="lamp yellow ${d.state === "YELLOW" ? "on" : ""}"></div>
          <div class="lamp green ${d.state === "GREEN" ? "on" : ""}"></div>
        </div>
        <div class="flex-grow-1">
          <div class="d-flex justify-content-between align-items-center">
            <h3 class="h6 mb-0 fw-bold">${escapeHtml(d.direction)} Approach</h3>
            <span class="signal-countdown">${d.remaining_seconds}s</span>
          </div>
          <div class="small text-secondary mt-1">State: <strong class="text-light">${escapeHtml(d.state)}</strong> • Allocated Green: <strong>${d.allocated_green_seconds}s</strong></div>
          <div class="small text-secondary">Vehicles: <strong>${d.vehicle_count}</strong> • Wait Cycles: <strong>${d.wait_cycles}</strong></div>
          <div class="mt-1"><span class="sim-chip">${escapeHtml(d.data_basis)}</span></div>
        </div>
      </div>`;
    }).join("");

    if (Array.isArray(sig.history)) {
      const tbody = $("signalHistoryBody");
      if (!sig.history.length) {
        tbody.innerHTML = '<tr><td colspan="7" class="text-center text-secondary py-3">No signal transition history yet.</td></tr>';
      } else {
        tbody.innerHTML = sig.history.map((h) => `<tr>
          <td class="fw-semibold">${escapeHtml(h.direction)}</td>
          <td>${escapeHtml(h.previous_state)} → <strong>${escapeHtml(h.new_state)}</strong></td>
          <td>${h.green_duration_seconds}s</td>
          <td>${h.vehicle_count_basis}</td>
          <td class="small">${escapeHtml(h.reason)}</td>
          <td class="small text-secondary">${escapeHtml(h.data_basis)}</td>
          <td class="small text-secondary">${escapeHtml(formatTime(h.changed_at))}</td>
        </tr>`).join("");
      }
    }
  }

  // ------------------------------------------------------------------
  // Initial Loaders
  // ------------------------------------------------------------------
  async function loadHealth() {
    const { data } = await apiFetch("/api/health");
    const dbOk = !!data.database_connected;
    const dbDot = $("dbDot");
    dbDot.className = `status-dot ${dbOk ? "ok" : "err"}`;
    $("dbStatusText").textContent = dbOk ? "MongoDB: Connected" : "MongoDB: Not connected";
    if (typeof data.ai_model_ready === "boolean") {
      $("topAiText").textContent = data.ai_model_ready ? "AI MODEL READY" : "AI MODEL NOT READY";
      $("topAiPill").className = `status-pill ${data.ai_model_ready ? "pill-live" : "pill-error"}`;
    }
  }

  async function loadDashboard() {
    const { ok, data } = await apiFetch("/api/dashboard/stats");
    if (ok) {
      renderStats(data);
      if (data.config) {
        $("setCity").value = data.config.city || "Vadodara";
        $("setState").value = data.config.state || "Gujarat";
        $("setCountry").value = data.config.country || "India";
        $("setConf").value = data.config.yolo_confidence ?? 0.35;
        $("setImgSize").value = data.config.yolo_image_size ?? 640;
        $("setFrameSkip").value = data.config.yolo_frame_skip ?? 2;
        $("setLineOrient").value = data.config.line_orientation || "horizontal";
        $("setLinePos").value = data.config.line_position ?? 0.58;
        $("linePosVal").textContent = Number(data.config.line_position ?? 0.58).toFixed(2);
        $("setLowMax").value = data.config.density_thresholds?.low_max ?? 4;
        $("setMediumMax").value = data.config.density_thresholds?.medium_max ?? 10;
        $("setHighMax").value = data.config.density_thresholds?.high_max ?? 18;
        $("rtspConfigStatus").textContent = data.config.rtsp_configured
          ? `Backend stream configured (masked): ${data.config.rtsp_masked_url}`
          : "No backend RTSP URL configured yet.";
      }
    }
  }

  async function loadSignals() {
    const { ok, data } = await apiFetch("/api/signals/status");
    if (ok) renderSignals(data);
  }

  async function loadEmergencyHistory() {
    const { ok, data } = await apiFetch("/api/emergency/history");
    if (!ok) return;
    renderEmergencyBanner(data.active_alert);
    const tbody = $("emergencyHistoryBody");
    const rows = data.history || [];
    if (!rows.length) {
      tbody.innerHTML = '<tr><td colspan="6" class="text-center text-secondary py-4">No emergency events registered.</td></tr>';
      return;
    }
    tbody.innerHTML = rows.map((r) => `<tr>
      <td class="fw-semibold">${escapeHtml(r.vehicle_type)}</td>
      <td>${escapeHtml(r.direction)}</td>
      <td><span class="badge ${r.status === "ACTIVE" ? "bg-danger" : "bg-secondary"}">${escapeHtml(r.status)}</span></td>
      <td>${r.duration_seconds != null ? `${r.duration_seconds}s` : "Active"}</td>
      <td class="small text-secondary">${escapeHtml(formatTime(r.activated_at))}</td>
      <td class="small">${escapeHtml(r.description || "—")}</td>
    </tr>`).join("");
  }

  async function loadHistory() {
    const cat = $("historyCategoryFilter").value;
    const mode = $("historyModeFilter").value;
    const [sesRes, vehRes] = await Promise.all([
      apiFetch("/api/detections/history"),
      apiFetch(`/api/vehicles?limit=150&category=${encodeURIComponent(cat)}&mode=${encodeURIComponent(mode)}`),
    ]);

    const sBody = $("sessionsHistoryBody");
    const sessions = sesRes.data?.sessions || [];
    sBody.innerHTML = sessions.length
      ? sessions.map((s) => `<tr>
          <td class="font-monospace small">${escapeHtml(s.session_code)}</td>
          <td><span class="badge ${s.is_live ? "bg-success-subtle text-success" : "bg-warning-subtle text-warning"}">${escapeHtml(s.detection_mode)}</span></td>
          <td class="text-truncate" style="max-width:180px">${escapeHtml(s.source_label)}</td>
          <td class="small">${escapeHtml(s.model_name)} / ${escapeHtml(s.device_used)}</td>
          <td class="fw-bold">${s.total_crossings}</td>
          <td class="font-monospace small">${s.cars_count}/${s.motorcycles_count}/${s.buses_count}/${s.trucks_count}</td>
          <td>${Number(s.avg_fps || 0).toFixed(1)}</td>
          <td>${escapeHtml(s.status)}</td>
          <td class="small text-secondary">${escapeHtml(formatTime(s.started_at))}</td>
        </tr>`).join("")
      : '<tr><td colspan="9" class="text-center text-secondary py-4">No detection sessions saved in database yet.</td></tr>';

    const vBody = $("allVehiclesBody");
    const vehicles = vehRes.data?.vehicles || [];
    vBody.innerHTML = vehicles.length
      ? vehicles.map((v) => `<tr>
          <td>${v.id}</td>
          <td class="font-monospace">#${v.tracking_id}</td>
          <td class="text-capitalize">${escapeHtml(v.category)}</td>
          <td>${(Number(v.confidence || 0) * 100).toFixed(1)}%</td>
          <td>${escapeHtml(v.crossing_direction || "—")}</td>
          <td><span class="badge ${v.is_live ? "bg-success-subtle text-success" : "bg-warning-subtle text-warning"}">${v.is_live ? "LIVE" : "RECORDED"}</span></td>
          <td class="text-truncate" style="max-width:180px">${escapeHtml(v.camera_source)}</td>
          <td class="small text-secondary">${escapeHtml(formatTime(v.detected_at))}</td>
        </tr>`).join("")
      : '<tr><td colspan="8" class="text-center text-secondary py-4">No vehicle crossings stored yet.</td></tr>';
  }

  // ------------------------------------------------------------------
  // Charts (Chart.js — Dark Navy & Cyan styling)
  // ------------------------------------------------------------------
  function upsertChart(id, type, labels, datasets, extraOpts = {}) {
    const ctx = $(id);
    if (!ctx) return;
    if (charts[id]) {
      charts[id].data.labels = labels;
      charts[id].data.datasets = datasets;
      charts[id].update();
      return;
    }
    charts[id] = new Chart(ctx, {
      type,
      data: { labels, datasets },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: { labels: { color: "#cbd5e1", font: { size: 11 } } },
        },
        scales: type === "doughnut" ? {} : {
          x: { ticks: { color: "#94a3b8", font: { size: 10 } }, grid: { color: "rgba(148,163,184,0.08)" } },
          y: { beginAtZero: true, ticks: { color: "#94a3b8", font: { size: 10 } }, grid: { color: "rgba(148,163,184,0.08)" } },
        },
        ...extraOpts,
      },
    });
  }

  async function loadDensityHistoryChart() {
    const { ok, data } = await apiFetch("/api/traffic/history?limit=40");
    if (!ok) return;
    const rows = data.density_history || [];
    upsertChart(
      "densitySectionChart",
      "line",
      rows.map((r) => (r.measured_at ? new Date(r.measured_at).toLocaleTimeString() : "")),
      [{
        label: "Density % (Camera FOV)",
        data: rows.map((r) => r.density_percentage),
        borderColor: "#22d3ee",
        backgroundColor: "rgba(34,211,238,0.16)",
        fill: true,
        tension: 0.35,
      }],
    );
  }

  async function loadAnalytics() {
    const { ok, data } = await apiFetch(`/api/analytics?mode=${encodeURIComponent(analyticsMode)}`);
    if (!ok) return;
    $("analyticsNote").textContent = data.note || "Live and recorded data separated.";
    $("exportVehiclesCsv").href = `/api/reports/export?type=vehicles&mode=${encodeURIComponent(analyticsMode)}`;
    $("exportSessionsCsv").href = `/api/reports/export?type=sessions&mode=${encodeURIComponent(analyticsMode)}`;
    $("exportDensityCsv").href = `/api/reports/export?type=density&mode=${encodeURIComponent(analyticsMode)}`;

    const cb = data.category_breakdown || {};
    upsertChart("categoryChart", "bar", ["Car", "Motorcycle", "Bus", "Truck"], [{
      label: "Unique Crossings",
      data: [cb.car || 0, cb.motorcycle || 0, cb.bus || 0, cb.truck || 0],
      backgroundColor: ["#22d3ee", "#34d399", "#fbbf24", "#fb7185"],
      borderRadius: 6,
    }]);

    const split = data.live_vs_recorded || {};
    upsertChart("sourceSplitChart", "doughnut", ["Live Camera", "Recorded Video"], [{
      data: [split.live || 0, split.recorded || 0],
      backgroundColor: ["#34d399", "#fbbf24"],
      borderColor: "#0c1730",
      borderWidth: 2,
    }]);

    const hourly = data.hourly_traffic || [];
    upsertChart("hourlyChart", "line", hourly.map((h) => h.hour.slice(11)), [
      { label: "Live", data: hourly.map((h) => h.live), borderColor: "#34d399", tension: 0.3 },
      { label: "Recorded", data: hourly.map((h) => h.recorded), borderColor: "#fbbf24", tension: 0.3 },
    ]);

    const daily = data.daily_traffic || [];
    upsertChart("dailyChart", "bar", daily.map((d) => d.date), [
      { label: "Live", data: daily.map((d) => d.live), backgroundColor: "#34d399" },
      { label: "Recorded", data: daily.map((d) => d.recorded), backgroundColor: "#fbbf24" },
    ]);

    const dt = data.density_trend || [];
    upsertChart("densityAnalyticsChart", "line", dt.map((r) => (r.timestamp ? new Date(r.timestamp).toLocaleTimeString() : "")), [{
      label: "Density %",
      data: dt.map((r) => r.density_percentage),
      borderColor: "#38bdf8",
      backgroundColor: "rgba(56,189,248,0.14)",
      fill: true,
      tension: 0.3,
    }]);

    const sp = data.signal_performance || [];
    upsertChart("signalPerfChart", "bar", sp.map((s) => s.direction), [{
      label: "Avg Green Duration (s)",
      data: sp.map((s) => s.avg_green_seconds),
      backgroundColor: "#06b6d4",
      borderRadius: 6,
    }]);
  }

  // ------------------------------------------------------------------
  // Camera & Video Controls
  // ------------------------------------------------------------------
  async function startWebcam(index) {
    const { ok, data } = await apiFetch("/api/camera/start", {
      method: "POST",
      body: JSON.stringify({ mode: "webcam", device_index: Number(index || 0) }),
    });
    showToast(data.message || data.error || "Action completed", ok ? "success" : "error");
    if (data.camera) renderStats({ ...data.camera, ai_status_label: data.camera.ai_model?.status_label });
  }

  $("quickStartWebcamBtn")?.addEventListener("click", () => startWebcam($("webcamIndexInput").value));
  $("startWebcamBtn")?.addEventListener("click", () => startWebcam($("webcamIndexInput").value));

  async function stopCamera() {
    const { ok, data } = await apiFetch("/api/camera/stop", { method: "POST" });
    showToast(data.message || data.error, ok ? "success" : "error");
    loadDashboard();
  }
  $("quickStopBtn")?.addEventListener("click", stopCamera);
  $("camStopBtn")?.addEventListener("click", stopCamera);

  $("camPauseBtn")?.addEventListener("click", async () => {
    const { ok, data } = await apiFetch("/api/camera/pause", { method: "POST" });
    showToast(data.message || data.error, ok ? "success" : "error");
  });
  $("camResumeBtn")?.addEventListener("click", async () => {
    const { ok, data } = await apiFetch("/api/camera/resume", { method: "POST" });
    showToast(data.message || data.error, ok ? "success" : "error");
  });

  $("connectRtspBtn")?.addEventListener("click", async () => {
    const url = $("rtspUrlInput").value.trim();
    const name = $("rtspNameInput").value.trim();
    const { ok, data } = await apiFetch("/api/camera/connect", {
      method: "POST",
      body: JSON.stringify({ url, name }),
    });
    $("rtspUrlInput").value = ""; // Never keep raw credentials in DOM
    showToast(data.message || data.error, ok ? "success" : "error");
    if (data.camera?.rtsp_masked_url) {
      $("rtspConfigStatus").textContent = `Masked stream URL: ${data.camera.rtsp_masked_url}`;
    }
    loadDashboard();
  });

  $("uploadProcessVideoBtn")?.addEventListener("click", async () => {
    const input = $("videoFileInput");
    const status = $("uploadStatusText");
    if (!input.files?.length) {
      showToast("Please select an MP4, AVI, or MOV video file first.", "error");
      return;
    }
    const fd = new FormData();
    fd.append("video", input.files[0]);
    status.textContent = "Uploading video…";
    const up = await apiFetch("/api/video/upload", { method: "POST", body: fd });
    if (!up.ok) {
      status.textContent = up.data.error || "Upload failed.";
      showToast(status.textContent, "error");
      return;
    }
    status.textContent = `Uploaded ${up.data.original_name}. Starting YOLOv8n processing (NOT LIVE)…`;
    const pr = await apiFetch("/api/video/process", {
      method: "POST",
      body: JSON.stringify({ filename: up.data.filename }),
    });
    status.textContent = pr.ok
      ? "Processing RECORDED VIDEO — NOT LIVE CAMERA"
      : (pr.data.message || pr.data.error || "Processing failed.");
    showToast(status.textContent, pr.ok ? "success" : "error");
    loadDashboard();
  });

  // ------------------------------------------------------------------
  // Signals & Emergency Actions
  // ------------------------------------------------------------------
  $("optimizeSignalsBtn")?.addEventListener("click", async () => {
    const { ok, data } = await apiFetch("/api/signals/optimize", { method: "POST", body: JSON.stringify({}) });
    if (ok) renderSignals(data);
    showToast(data.message || data.error, ok ? "success" : "error");
  });

  $("applyQueueOptimizeBtn")?.addEventListener("click", async () => {
    const counts = {
      North: Number($("queueNorth").value || 0),
      East: Number($("queueEast").value || 0),
      South: Number($("queueSouth").value || 0),
      West: Number($("queueWest").value || 0),
    };
    const { ok, data } = await apiFetch("/api/signals/optimize", {
      method: "POST",
      body: JSON.stringify({ direction_counts: counts }),
    });
    if (ok) renderSignals(data);
    showToast(data.message || data.error, ok ? "success" : "error");
  });

  $("toggleAutoCycleBtn")?.addEventListener("click", async () => {
    const { ok, data } = await apiFetch("/api/signals/auto", {
      method: "POST",
      body: JSON.stringify({ enabled: !autoCycleEnabled }),
    });
    if (ok) renderSignals(data);
  });

  $("applyOverrideBtn")?.addEventListener("click", async () => {
    const { ok, data } = await apiFetch("/api/signals/override", {
      method: "POST",
      body: JSON.stringify({
        direction: $("overrideDir").value,
        state: $("overrideState").value,
      }),
    });
    if (ok) renderSignals(data);
    showToast(data.message || data.error, ok ? "success" : "error");
  });

  $("activateEmergencyBtn")?.addEventListener("click", async () => {
    const { ok, data } = await apiFetch("/api/emergency/activate", {
      method: "POST",
      body: JSON.stringify({
        vehicle_type: $("emgType").value,
        direction: $("emgDirection").value,
        description: $("emgDescription").value.trim(),
      }),
    });
    showToast(data.message || data.error, ok ? "success" : "error");
    if (ok) {
      renderEmergencyBanner(data.alert);
      if (data.signals) renderSignals(data.signals);
      loadEmergencyHistory();
    }
  });

  async function clearEmergency() {
    const { ok, data } = await apiFetch("/api/emergency/clear", { method: "POST" });
    showToast(data.message || data.error, ok ? "success" : "error");
    if (ok) {
      renderEmergencyBanner(null);
      if (data.signals) renderSignals(data.signals);
      loadEmergencyHistory();
    }
  }
  $("clearEmergencyBtn")?.addEventListener("click", clearEmergency);
  $("bannerClearEmergencyBtn")?.addEventListener("click", clearEmergency);

  // Analytics & History filters
  document.querySelectorAll("[data-analytics-mode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-analytics-mode]").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      analyticsMode = btn.dataset.analyticsMode;
      loadAnalytics();
    });
  });

  $("refreshOverviewBtn")?.addEventListener("click", loadDashboard);
  $("refreshAnalyticsBtn")?.addEventListener("click", loadAnalytics);
  $("refreshHistoryBtn")?.addEventListener("click", loadHistory);
  $("refreshEmergencyBtn")?.addEventListener("click", loadEmergencyHistory);
  $("historyCategoryFilter")?.addEventListener("change", loadHistory);
  $("historyModeFilter")?.addEventListener("change", loadHistory);

  // Settings
  $("setLinePos")?.addEventListener("input", (e) => {
    $("linePosVal").textContent = Number(e.target.value).toFixed(2);
  });

  $("saveSettingsBtn")?.addEventListener("click", async () => {
    const payload = {
      city: $("setCity").value.trim(),
      state: $("setState").value.trim(),
      country: $("setCountry").value.trim(),
      monitored_direction: $("setMonitoredDir").value,
      confidence: Number($("setConf").value),
      image_size: Number($("setImgSize").value),
      frame_skip: Number($("setFrameSkip").value),
      line_orientation: $("setLineOrient").value,
      line_position: Number($("setLinePos").value),
      low_max: Number($("setLowMax").value),
      medium_max: Number($("setMediumMax").value),
      high_max: Number($("setHighMax").value),
    };
    const { ok, data } = await apiFetch("/api/settings", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    showToast(data.message || data.error, ok ? "success" : "error");
    if (ok) loadDashboard();
  });

  // ------------------------------------------------------------------
  // Socket.IO Realtime Updates
  // ------------------------------------------------------------------
  function initSocket() {
    if (typeof io === "undefined") {
      $("wsDot").className = "status-dot err";
      $("wsStatusText").textContent = "Realtime: Offline (polling)";
      return;
    }
    const socket = io();
    socket.on("connect", () => {
      $("wsDot").className = "status-dot ok";
      $("wsStatusText").textContent = "Realtime: Connected";
    });
    socket.on("disconnect", () => {
      $("wsDot").className = "status-dot err";
      $("wsStatusText").textContent = "Realtime: Reconnecting…";
    });
    socket.on("traffic_update", (stats) => renderStats(stats));
    socket.on("camera_status", (cam) => {
      if (cam) updateHeaderStatus({ ...cam, ai_status_label: cam.ai_model?.status_label });
    });
    socket.on("signal_update", (sig) => renderSignals(sig));
    socket.on("emergency_alert", (ev) => {
      if (ev?.alert !== undefined) renderEmergencyBanner(ev.alert);
      if (ev?.signals) renderSignals(ev.signals);
    });
  }

  // Boot
  loadHealth();
  loadDashboard();
  loadSignals();
  initSocket();
  setInterval(loadHealth, 20000);
})();
