/* Traffic Watch dashboard */
(() => {
  "use strict";

  const COLORS = {
    L: "#1f5fcc",   // blue - the accent share of the palette
    M: "#7d838c",   // grey
    H: "#1c1f24",   // near black grey
    none: "#cfd2d7",
  };
  const NAMES = { L: "Light", M: "Moderate", H: "Heavy" };
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  const state = {
    view: "overview",
    overview: null,
    segmentId: null,
    segment: null,
    accidents: null,
    cameraTimer: null,
    stillTimer: null,
    cameraInfoTimer: null,
    toastTimer: null,
    alertId: 0,
    map: null,
    layers: { roads: true, cameras: true, hotspots: true },
    layerGroups: {},
    roadQuery: "",
    levelFilter: "all",
  };

  function toast(message, accent = false) {
    const el = $("#toast");
    if (!el) return;
    el.textContent = message;
    el.className = `toast is-open${accent ? " is-accent" : ""}`;
    if (state.toastTimer) clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(() => {
      el.classList.remove("is-open");
    }, 3000);
  }

  /* ---------------------------------------------------------- helpers */
  async function api(path, options) {
    const res = await fetch(path, options);
    if (res.status === 204) return null;
    const text = await res.text();
    let data = null;
    try { data = text ? JSON.parse(text) : null; } catch { data = null; }
    if (!res.ok) throw new Error((data && data.error) || `Request failed (${res.status})`);
    return data;
  }

  const postJson = (path, body) =>
    api(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
    });

  function pct(value) {
    if (value === null || value === undefined || Number.isNaN(value)) return "—";
    return `${Math.round(value * 100)}%`;
  }

  function timeAgo(iso) {
    if (!iso) return "No reading yet";
    const then = new Date(iso).getTime();
    const mins = Math.round((Date.now() - then) / 60000);
    if (mins < 1) return "Just now";
    if (mins < 60) return `${mins} min ago`;
    const hrs = Math.round(mins / 60);
    if (hrs < 24) return `${hrs} h ago`;
    return `${Math.round(hrs / 24)} d ago`;
  }

  function clock(iso) {
    if (!iso) return "—";
    return new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  }

  function levelTag(level) {
    if (!level) return `<span class="level-tag level-none">No data</span>`;
    return `<span class="level-tag level-${level}"><i></i>${NAMES[level]}</span>`;
  }

  function escapeHtml(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, (c) => (
      { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
    ));
  }

  /* ---------------------------------------------------------- navigation */
  function setView(name, opts = {}) {
    state.view = name;
    $$(".nav-item").forEach((b) => b.classList.toggle("is-active", b.dataset.view === name));
    $$(".view").forEach((v) => v.classList.toggle("is-active", v.id === `view-${name}`));
    if (!opts.silent) history.replaceState(null, "", `#${name}`);
    if (name !== "road") stopStillPolling();
    if (name === "overview") {
      refreshOverview();
      setTimeout(() => state.map && state.map.invalidateSize(), 60);
    }
    if (name === "road") refreshSegment();
    if (name === "accidents") refreshAccidents();
    if (name === "method") refreshMethod();
    if (name === "data") refreshData();
  }

  /* ---------------------------------------------------------- overview */
  async function refreshOverview() {
    try {
      const [data, alerts] = await Promise.all([api("/api/overview"), api("/api/alerts")]);
      state.overview = data;
      renderOverview(data);
      renderAlerts(alerts.alerts);
      const dot = $("#live-dot");
      dot.classList.remove("off");
      dot.classList.add("on");
      $("#live-text").textContent = "Connected";
    } catch (err) {
      $("#live-dot").classList.remove("on");
      $("#live-dot").classList.add("off");
      $("#live-text").textContent = "Server not reachable";
      console.error(err);
    }
  }

  function renderOverview(data) {
    const roads = data.roads.filter((r) => r.level);
    const heavy = data.counts.H || 0;
    const soon = roads.filter((r) => r.prediction.heavy_risk >= data.warn_threshold);
    const hottest = [...data.hotspots].sort((a, b) => b.count - a.count)[0];
    const averageVehicles = roads.length
      ? Math.round(roads.reduce((s, r) => s + (r.vehicles || 0), 0) / roads.length)
      : 0;

    $("#overview-stats").innerHTML = `
      <div class="stat">
        <div class="stat-label">Roads reporting</div>
        <div class="stat-value">${roads.length}<small>/ ${data.roads.length}</small></div>
        <div class="stat-foot">${heavy ? `${heavy} heavy right now` : "None heavy right now"}</div>
      </div>
      <div class="stat">
        <div class="stat-label">Vehicles in view</div>
        <div class="stat-value">${data.total_vehicles.toLocaleString()}</div>
        <div class="stat-foot">Average ${averageVehicles} per road</div>
      </div>
      <div class="stat">
        <div class="stat-label">May turn heavy</div>
        <div class="stat-value">${soon.length}</div>
        <div class="stat-foot">Roads over ${pct(data.warn_threshold)} heavy chance</div>
      </div>
      <div class="stat is-accent">
        <div class="stat-label">Accident records</div>
        <div class="stat-value">${data.total_accidents.toLocaleString()}</div>
        <div class="stat-foot">${hottest ? `${hottest.count} in the busiest spot` : "No spots found"}</div>
      </div>`;

    $("#overview-stamp").textContent = `Updated ${clock(data.generated_at)}`;

    const live = data.live_cameras || [];
    $("#map-hint").classList.toggle("off", live.length === 0);
    $("#map-hint-text").textContent = live.length
      ? `Live camera counting on ${live.length} road${live.length > 1 ? "s" : ""}`
      : "No camera running. Levels below come from stored readings.";

    // watch list
    const watch = [...roads]
      .sort((a, b) => b.prediction.heavy_risk - a.prediction.heavy_risk)
      .slice(0, 5);
    $("#watch-hint").textContent = "Sorted by heavy chance";
    $("#watch-list").innerHTML = watch.length
      ? watch.map((r) => `
        <li>
          <button class="watch-item" data-road="${r.id}">
            <span class="watch-name">${escapeHtml(r.name)}</span>
            <span class="watch-risk">${pct(r.prediction.heavy_risk)}</span>
            <span class="watch-meta">Now ${NAMES[r.level]} · next ${r.prediction.next_best_name}</span>
            <span class="risk-track"><i class="risk-fill ${r.prediction.heavy_risk >= data.warn_threshold ? "high" : ""}" style="width:${Math.max(2, r.prediction.heavy_risk * 100)}%"></i></span>
          </button>
        </li>`).join("")
      : `<li class="empty-note">No readings yet. Start a camera on the Roads page.</li>`;
    $$("#watch-list [data-road]").forEach((btn) => {
      btn.addEventListener("click", () => {
        selectRoad(btn.dataset.road);
        setView("road");
      });
    });

    // roads table
    renderRoadsTable();

    drawMap(data);
  }

  function renderRoadsTable() {
    const data = state.overview;
    if (!data) return;
    const q = state.roadQuery.trim().toLowerCase();
    const filtered = data.roads.filter((r) => {
      if (state.levelFilter !== "all" && r.level !== state.levelFilter) return false;
      if (q && !r.name.toLowerCase().includes(q) && !r.area.toLowerCase().includes(q)) return false;
      return true;
    });
    const tbody = $("#roads-table tbody");
    tbody.innerHTML = filtered.length
      ? filtered.map((r) => `
      <tr class="clickable" data-road="${r.id}">
        <td>
          <div class="road-name">${escapeHtml(r.name)}</div>
          <div class="road-area">${escapeHtml(r.area)}</div>
        </td>
        <td class="num">${r.vehicles == null ? "—" : r.vehicles}</td>
        <td>${levelTag(r.level)}</td>
        <td class="num">${pct(r.prediction.heavy_risk)}</td>
        <td>${timeAgo(r.updated)}</td>
        <td class="num"><button class="row-action" data-camera="${r.id}" title="Open the camera for this road">Camera</button></td>
      </tr>`).join("")
      : `<tr><td colspan="6" class="empty-note">No roads match your filter.</td></tr>`;
    $$("#roads-table tbody tr[data-road]").forEach((tr) => {
      tr.addEventListener("click", () => {
        selectRoad(tr.dataset.road);
        setView("road");
      });
    });
    $$("#roads-table [data-camera]").forEach((btn) => {
      btn.addEventListener("click", async (ev) => {
        ev.stopPropagation();
        selectRoad(btn.dataset.camera);
        setView("road");
        await startCamera("demo");
      });
    });
  }

  function renderAlerts(alerts) {
    $("#alert-count").textContent = alerts.length;
    if (!alerts.length) {
      $("#alert-list").innerHTML = `<li class="empty-note">No alerts right now. Heavy traffic and high heavy-chance guesses appear here.</li>`;
      return;
    }
    const seen = new Set();
    const unique = alerts.filter((a) => {
      const key = a.message + a.kind;
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    }).slice(0, 6);
    $("#alert-list").innerHTML = unique.map((a) => `
      <li class="alert-item ${a.segment_id ? "clickable" : ""}" data-road="${escapeHtml(a.segment_id || "")}">
        <span class="alert-kind ${a.kind}">${a.kind === "now" ? "Now" : "Next"}</span>
        <div class="alert-body">
          <div class="alert-msg">${escapeHtml(a.message)}</div>
          <div class="alert-time">${timeAgo(a.ts)}</div>
        </div>
      </li>`).join("");
    $$("#alert-list .alert-item[data-road]").forEach((item) => {
      if (!item.dataset.road) return;
      item.addEventListener("click", () => {
        selectRoad(item.dataset.road);
        setView("road");
      });
    });
  }

  /* ---------------------------------------------------------- map */
  function drawMap(data) {
    const liveCameras = new Set(data.live_cameras || []);
    if (!state.map) {
      state.map = L.map("map", {
        center: [13.045, 80.235],
        zoom: 12,
        zoomControl: true,
        attributionControl: true,
        scrollWheelZoom: true,
      });
      L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
        maxZoom: 19,
        attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
      }).addTo(state.map);
      state.layerGroups = {
        roads: L.layerGroup().addTo(state.map),
        cameras: L.layerGroup().addTo(state.map),
        hotspots: L.layerGroup().addTo(state.map),
      };
    }

    const groups = state.layerGroups;
    groups.roads.clearLayers();
    groups.cameras.clearLayers();
    groups.hotspots.clearLayers();

    data.roads.forEach((road) => {
      const colour = COLORS[road.level] || COLORS.none;
      const line = L.polyline(road.coords, {
        color: colour,
        weight: road.level ? 6 : 4,
        opacity: road.level ? 0.92 : 0.55,
        dashArray: road.level ? null : "6 6",
        lineCap: "round",
        lineJoin: "round",
      });
      line.bindPopup(`
        <div class="pop-title">${escapeHtml(road.name)}</div>
        <div class="pop-row"><span>Level</span><b>${road.level ? NAMES[road.level] : "No data"}</b></div>
        <div class="pop-row"><span>Vehicles</span><b>${road.vehicles == null ? "—" : road.vehicles}</b></div>
        <div class="pop-row"><span>Heavy chance next</span><b>${pct(road.prediction.heavy_risk)}</b></div>
        <div class="pop-row"><span>Accidents within 1 km</span><b>${road.nearby_accidents}</b></div>
        <a class="pop-link" href="#road" data-open-road="${road.id}">Open camera</a>
      `);
      line.on("popupopen", (e) => {
        const link = e.popup.getElement().querySelector("[data-open-road]");
        if (link) link.addEventListener("click", (ev) => {
          ev.preventDefault();
          selectRoad(road.id);
          setView("road");
        });
      });
      line.addTo(groups.roads);

      if (road.level) {
        const camera = L.marker(road.camera_point, {
          icon: L.divIcon({
            className: "",
            html: `<div class="camera-badge ${liveCameras.has(road.id) ? "live" : ""}"></div>`,
            iconSize: [20, 20],
            iconAnchor: [10, 10],
          }),
          title: `${road.camera}`,
        });
        camera.bindTooltip(`${road.name} · ${NAMES[road.level]}`, { direction: "top", offset: [0, -10] });
        camera.addTo(groups.cameras);
      }
    });

    data.hotspots.forEach((spot) => {
      const radius = 8 + Math.min(spot.intensity, 1) * 14;
      L.circleMarker([spot.lat, spot.lon], {
        radius,
        color: "#2b2f36",
        weight: 1.5,
        fillColor: "#ffffff",
        fillOpacity: 0.35,
        dashArray: "4 3",
      })
        .bindPopup(`
          <div class="pop-title">${escapeHtml(spot.areas[0] ? spot.areas[0][0] : "Accident spot")}</div>
          <div class="pop-row"><span>Accidents</span><b>${spot.count}</b></div>
          <div class="pop-row"><span>Severe</span><b>${spot.severe}</b></div>
          <div class="pop-row"><span>Main road</span><b>${escapeHtml(spot.roads[0] ? spot.roads[0][0] : "—")}</b></div>
        `)
        .addTo(groups.hotspots);
    });

    Object.entries(state.layers).forEach(([key, on]) => {
      if (!groups[key]) return;
      if (on) groups[key].addTo(state.map);
      else state.map.removeLayer(groups[key]);
    });
  }

  /* ---------------------------------------------------------- road view */
  function selectRoad(id) {
    state.segmentId = id;
    const select = $("#road-select");
    if (select && select.value !== id) select.value = id;
    const methodSelect = $("#method-road");
    if (methodSelect && methodSelect.value !== id) methodSelect.value = id;
  }

  async function refreshSegment() {
    if (!state.segmentId && state.overview) {
      state.segmentId = state.overview.roads[0].id;
    }
    if (!state.segmentId) return;
    try {
      const data = await api(`/api/segment?id=${encodeURIComponent(state.segmentId)}`);
      state.segment = data;
      renderSegment(data);
    } catch (err) {
      console.error(err);
    }
    refreshCameraState();
  }

  function renderSegment(data) {
    const { segment, latest, history, chain, prediction, accuracy } = data;
    $("#camera-road-name").textContent = `${segment.name} · ${segment.area}`;
    $("#reading-total").textContent = (data.readings_total ?? history.length).toLocaleString();

    const level = latest ? latest.level : null;
    $("#road-stats").innerHTML = `
      <div class="stat">
        <div class="stat-label">Vehicles now</div>
        <div class="stat-value">${latest ? latest.vehicles : "—"}<small>of ${segment.capacity} fit</small></div>
        <div class="stat-foot">${latest ? timeAgo(latest.ts) : "No reading yet"}</div>
      </div>
      <div class="stat">
        <div class="stat-label">Level now</div>
        <div class="stat-value">${level ? NAMES[level] : "—"}</div>
        <div class="stat-foot">${latest ? `${Math.round(latest.occupancy * 100)}% of the road's easy capacity` : "Waiting for a camera"}</div>
      </div>
      <div class="stat ${prediction.heavy_risk >= 0.4 ? "is-accent" : ""}">
        <div class="stat-label">Heavy chance next</div>
        <div class="stat-value">${pct(prediction.heavy_risk)}</div>
        <div class="stat-foot">Most likely: ${prediction.next_best_name}</div>
      </div>`;

    // probability bars for the next reading
    $("#prob-bars").innerHTML = ["L", "M", "H"].map((s) => `
      <div class="prob-row">
        <span class="prob-name"><i class="dot dot-${s.toLowerCase()}"></i>${NAMES[s]}</span>
        <span class="prob-track"><span class="prob-fill ${s}" style="width:${Math.max(1, prediction.next[s] * 100)}%"></span></span>
        <span class="prob-value">${pct(prediction.next[s])}</span>
      </div>`).join("");

    $("#prediction-hint").textContent = latest
      ? `Starting from ${NAMES[level]} and ${chain.samples} past transitions.`
      : "No history yet. Start a camera or save a reading.";
    $("#next-best").textContent = prediction.next_best_name;
    const threeEntries = Object.entries(prediction.in_three || {});
    const threeBest = threeEntries.sort((a, b) => b[1] - a[1])[0];
    $("#next-three").textContent = threeBest ? `${NAMES[threeBest[0]]} (${pct(threeBest[1])})` : "—";
    $("#heavy-risk").textContent = pct(prediction.heavy_risk);
    $("#chain-score").textContent = accuracy.accuracy == null
      ? "Needs more readings"
      : `${pct(accuracy.accuracy)} right`;

    // reading chart
    const recent = history.slice(-40);
    const max = Math.max(1, ...recent.map((r) => r.vehicles));
    const avg = recent.length
      ? Math.round(recent.reduce((s, r) => s + r.vehicles, 0) / recent.length)
      : 0;
    $("#reading-spark").innerHTML = recent.length
      ? recent.map((r) => `
          <span class="spark-col ${r.level}" style="height:${Math.max(4, (r.vehicles / max) * 100)}%"
                title="${clock(r.ts)} · ${r.vehicles} vehicles · ${NAMES[r.level]}"></span>`).join("")
      : `<span class="empty-note">No readings saved for this road yet.</span>`;
    $("#spark-axis").innerHTML = recent.length
      ? `<span>${clock(recent[0].ts)}</span><span>avg ${avg} · peak ${max} vehicles</span><span>${clock(recent[recent.length - 1].ts)}</span>`
      : "";

    $("#matrix-wrap").innerHTML = matrixHtml(chain);
    renderThresholdDemo(segment);
  }

  function matrixHtml(chain, compact) {
    const head = chain.states.map((s) => `<th>${NAMES[s]} next</th>`).join("");
    const rows = chain.states.map((a) => {
      const best = chain.states.reduce((m, b) => (chain.matrix[a][b] > chain.matrix[a][m] ? b : m), chain.states[0]);
      const cells = chain.states.map((b) => {
        const v = chain.matrix[a][b];
        const strong = b === best ? "cell-strong" : "";
        return `<td class="${strong}">${v.toFixed(2)}</td>`;
      }).join("");
      return `<tr><th>${NAMES[a]} now</th>${cells}</tr>`;
    }).join("");
    return `<table class="matrix ${compact ? "compact" : ""}">
      <thead><tr><th></th>${head}</tr></thead>
      <tbody>${rows}</tbody>
    </table>`;
  }

  function renderThresholdDemo(segment) {
    const demo = $("#threshold-demo");
    if (!demo) return;
    const low = Math.round(segment.capacity * 0.25);
    const high = Math.round(segment.capacity * 0.55);
    demo.innerHTML = ["L", "M", "H"].map((s) => {
      const range = s === "L" ? `0–${low}` : s === "M" ? `${low + 1}–${high}` : `${high + 1}+`;
      return `<div class="prob-row">
        <span class="prob-name"><i class="dot dot-${s.toLowerCase()}"></i>${NAMES[s]}</span>
        <span class="prob-track"><span class="prob-fill ${s}" style="width:${s === "L" ? 25 : s === "M" ? 30 : 45}%"></span></span>
        <span class="prob-value">${range}</span>
      </div>`;
    }).join("");
  }

  /* ---------------------------------------------------------- camera */
  async function refreshCameraState() {
    let data;
    try { data = await api("/api/camera"); } catch { return; }
    const running = state.segmentId
      ? data.workers.some((w) => w.segment_id === state.segmentId && w.running)
      : false;
    const mine = data.workers.find((w) => w.segment_id === state.segmentId);

    const pill = $("#camera-status");
    const empty = $("#video-empty");
    const img = $("#camera-still");
    const snapBtn = $("#snapshot-now");
    if (running && mine) {
      const levelName = mine.live_level ? NAMES[mine.live_level] : "";
      pill.textContent = levelName ? `Live · ${levelName}` : "Live";
      pill.className = "status-pill live";
      empty.classList.add("hide");
      $("#live-count").textContent = mine.estimate != null ? mine.estimate : mine.detected;
      $("#camera-method").textContent = mine.method;
      $("#start-demo").disabled = mine.source === "demo";
      if (snapBtn) snapBtn.disabled = false;
      if (mine.next_reading_in != null) {
        const srcLabel = mine.video_name ? `Video (${mine.video_name})` : mine.source === "webcam" ? "Webcam" : "Demo junction";
        $("#camera-note").textContent = `${srcLabel} running. Next auto-reading in ${mine.next_reading_in}s.`;
      }
      startStillPolling();
    } else {
      pill.textContent = mine && mine.status === "error" ? "Needs attention" : "Idle";
      pill.className = "status-pill" + (mine && mine.status === "error" ? " err" : "");
      empty.classList.remove("hide");
      empty.innerHTML = mine && mine.error
        ? `<p>Could not use that camera.</p><span>${escapeHtml(mine.error)}</span>`
        : `<p>The camera is off.</p><span>Start the demo camera, use a webcam or upload a traffic video.</span>`;
      $("#live-count").textContent = "—";
      $("#camera-method").textContent = "Not running";
      $("#start-demo").disabled = false;
      if (snapBtn) snapBtn.disabled = true;
      stopStillPolling();
      img.removeAttribute("src");
    }
    $("#use-webcam").title = "Uses a camera attached to the machine running this app";
  }

  function startStillPolling() {
    if (state.stillTimer) return;
    const img = $("#camera-still");
    const tick = () => {
      if (!state.segmentId) return;
      img.src = `/api/camera/still?id=${encodeURIComponent(state.segmentId)}&t=${Date.now()}`;
    };
    tick();
    state.stillTimer = setInterval(tick, 400);
    state.cameraInfoTimer = state.cameraInfoTimer || setInterval(() => {
      if (state.view === "road") refreshCameraState();
    }, 2000);
    state.cameraTimer = state.cameraTimer || setInterval(() => {
      if (state.view === "road") refreshSegment();
    }, 6000);
  }

  function stopStillPolling() {
    if (state.stillTimer) { clearInterval(state.stillTimer); state.stillTimer = null; }
    if (state.cameraInfoTimer) { clearInterval(state.cameraInfoTimer); state.cameraInfoTimer = null; }
    if (state.cameraTimer) { clearInterval(state.cameraTimer); state.cameraTimer = null; }
  }

  async function startCamera(source) {
    try {
      $("#camera-note").textContent = source === "webcam"
        ? "Trying the machine's own camera. If nothing appears, check that it is connected and allowed."
        : "The demo camera draws a small junction in memory, so no hardware is needed.";
      await postJson("/api/camera/start", { id: state.segmentId, source });
      await refreshCameraState();
    } catch (err) {
      $("#camera-status").textContent = "Needs attention";
      $("#camera-status").className = "status-pill err";
      $("#camera-note").textContent = err.message;
    }
  }

  async function stopCamera() {
    try {
      await postJson("/api/camera/stop", { id: state.segmentId });
    } catch (err) { console.error(err); }
    await refreshCameraState();
  }

  /* ---------------------------------------------------------- accidents */
  async function refreshAccidents() {
    try {
      const [data, info] = await Promise.all([api("/api/accidents"), api("/api/data")]);
      state.accidents = data;
      renderAccidents(data);
      const tag = $("#accident-source-tag");
      if (!info.accidents) tag.textContent = "No records";
      else if (info.sample_accidents === info.accidents) tag.textContent = "Sample data";
      else if (info.sample_accidents === 0) tag.textContent = "Your import";
      else tag.textContent = "Sample + import";
    } catch (err) { console.error(err); }
  }

  function renderAccidents(data) {
    const s = data.summary;
    const severity = s.by_severity || {};
    const severe = (severity.Fatal || 0) + (severity.Serious || 0);
    const peakHour = (s.by_hour || []).reduce((best, h) => (h.count > (best ? best.count : -1) ? h : best), null);

    $("#accident-stats").innerHTML = `
      <div class="stat">
        <div class="stat-label">Accidents recorded</div>
        <div class="stat-value">${s.total.toLocaleString()}</div>
        <div class="stat-foot">${s.by_month ? `Over ${s.by_month.length} months` : "No records"}</div>
      </div>
      <div class="stat">
        <div class="stat-label">Severe crashes</div>
        <div class="stat-value">${severe}<small>${s.total ? Math.round((severe / s.total) * 100) : 0}%</small></div>
        <div class="stat-foot">Fatal or serious</div>
      </div>
      <div class="stat">
        <div class="stat-label">Hotspots found</div>
        <div class="stat-value">${s.hotspots.length}</div>
        <div class="stat-foot">${s.total ? `${Math.round(100 * s.hotspots.reduce((a, b) => a + b.count, 0) / s.total)}% of all records` : "—"}</div>
      </div>
      <div class="stat is-accent">
        <div class="stat-label">Busiest hour</div>
        <div class="stat-value">${peakHour ? `${String(peakHour.hour).padStart(2, "0")}:00` : "—"}</div>
        <div class="stat-foot">${peakHour ? `${peakHour.count} accidents` : "—"}</div>
      </div>`;


    $("#hotspot-list").innerHTML = s.hotspots.length
      ? s.hotspots.slice(0, 6).map((h, i) => `
        <li class="hotspot-item clickable" data-lat="${h.lat}" data-lon="${h.lon}" title="View on map">
          <span class="hotspot-rank">${String(i + 1).padStart(2, "0")}</span>
          <div>
            <div class="hotspot-name">${escapeHtml(h.areas[0] ? h.areas[0][0] : `${h.lat.toFixed(3)}, ${h.lon.toFixed(3)}`)}</div>
            <div class="hotspot-meta">${escapeHtml(h.roads[0] ? h.roads[0][0] : "")} · ${h.severe} severe</div>
          </div>
          <div class="hotspot-count">${h.count}<span> crashes</span></div>
          <span class="hotspot-bar"><i style="width:${Math.round(h.intensity * 100)}%"></i></span>
        </li>`).join("")
      : `<li class="empty-note">No hotspots yet. Import accident records on the Data page.</li>`;
    $$("#hotspot-list [data-lat]").forEach((item) => {
      item.addEventListener("click", () => {
        const lat = Number(item.dataset.lat);
        const lon = Number(item.dataset.lon);
        setView("overview");
        setTimeout(() => state.map && state.map.setView([lat, lon], 15), 90);
      });
    });

    const hourMax = Math.max(1, ...(s.by_hour || []).map((h) => h.count));
    $("#hour-chart").innerHTML = (s.by_hour || []).map((h) => `
      <span class="hour-col" title="${String(h.hour).padStart(2, "0")}:00 · ${h.count} accidents">
        <span class="hour-bar ${h.count >= hourMax * 0.85 ? "peak" : ""}" style="height:${Math.max(2, (h.count / hourMax) * 100)}%"></span>
      </span>`).join("");
    $("#hour-labels").innerHTML = Array.from({ length: 24 },
      (_, h) => `<span>${h % 6 === 0 ? h : ""}</span>`).join("");

    renderDonut(severity, s.total);
    renderRanks(s.by_road || []);
    renderWeatherRanks(s.by_weather || []);
    renderMonthChart(s.by_month || []);

    $("#hotspot-table tbody").innerHTML = s.hotspots.length
      ? s.hotspots.map((h) => `
        <tr>
          <td>${escapeHtml(h.areas[0] ? h.areas[0][0] : `${h.lat.toFixed(3)}, ${h.lon.toFixed(3)}`)}
              <div class="road-area">${h.lat.toFixed(4)}, ${h.lon.toFixed(4)}</div></td>
          <td>${escapeHtml(h.roads[0] ? h.roads[0][0] : "—")}</td>
          <td class="num">${h.count}</td>
          <td class="num">${h.severe}</td>
          <td class="num">${h.score.toFixed(1)}</td>
        </tr>`).join("")
      : `<tr><td colspan="5" class="empty-note">No hotspots to show.</td></tr>`;
  }

  function renderDonut(severity, total) {
    const parts = [
      { key: "Minor", colour: "#cfd2d7" },
      { key: "Serious", colour: "#7d838c" },
      { key: "Fatal", colour: "#1c1f24" },
    ];
    const size = 132, stroke = 16, r = (size - stroke) / 2, c = 2 * Math.PI * r;
    let offset = 0;
    const arcs = parts.map((p) => {
      const value = severity[p.key] || 0;
      const share = total ? value / total : 0;
      const dash = share * c;
      const arc = `<circle cx="${size / 2}" cy="${size / 2}" r="${r}" fill="none"
        stroke="${p.colour}" stroke-width="${stroke}"
        stroke-dasharray="${dash} ${c - dash}" stroke-dashoffset="${-offset}"
        transform="rotate(-90 ${size / 2} ${size / 2})"></circle>`;
      offset += dash;
      return arc;
    }).join("");
    $("#severity-donut").innerHTML = `
      <svg class="donut" width="${size}" height="${size}" viewBox="0 0 ${size} ${size}">
        <circle cx="${size / 2}" cy="${size / 2}" r="${r}" fill="none" stroke="#f1f2f4" stroke-width="${stroke}"></circle>
        ${arcs}
        <text x="50%" y="48%" text-anchor="middle" font-size="20" font-weight="600" fill="#1c1f24">${total}</text>
        <text x="50%" y="62%" text-anchor="middle" font-size="10" fill="#7d838c">records</text>
      </svg>
      <ul class="donut-legend">
        ${[...parts].reverse().map((p) => `
          <li>
            <span class="donut-swatch" style="background:${p.colour}"></span>
            <span>${p.key}</span>
            <span class="num">${severity[p.key] || 0}</span>
            <span class="pct">${total ? Math.round(((severity[p.key] || 0) / total) * 100) : 0}%</span>
          </li>`).join("")}
      </ul>`;
  }

  function renderRanks(roads) {
    const top = roads.slice(0, 6);
    const max = Math.max(1, ...top.map((r) => r.count));
    $("#road-ranks").innerHTML = top.length
      ? top.map((r, i) => `
        <li class="rank-row">
          <span class="rank-name">${escapeHtml(r.road)}</span>
          <span class="rank-value">${r.count}</span>
          <span class="rank-track"><i class="rank-fill ${i === 0 ? "top" : ""}" style="width:${(r.count / max) * 100}%"></i></span>
        </li>`).join("")
      : `<li class="empty-note">No records yet.</li>`;
  }

  function renderWeatherRanks(items) {
    const el = $("#weather-ranks");
    if (!el) return;
    const max = Math.max(1, ...items.map((w) => w.count));
    el.innerHTML = items.length
      ? items.map((w, i) => `
        <li class="rank-row">
          <span class="rank-name">${escapeHtml(w.weather)}</span>
          <span class="rank-value">${w.count}</span>
          <span class="rank-track"><i class="rank-fill ${i === 0 ? "top" : ""}" style="width:${(w.count / max) * 100}%"></i></span>
        </li>`).join("")
      : `<li class="empty-note">No weather data yet.</li>`;
  }

  function renderMonthChart(months) {
    const chart = $("#month-chart");
    const labels = $("#month-labels");
    if (!chart || !labels) return;
    const slice = months.slice(-12);
    if (!slice.length) {
      chart.innerHTML = `<span class="empty-note">No monthly records yet.</span>`;
      labels.innerHTML = "";
      return;
    }
    const max = Math.max(1, ...slice.map((m) => m.count));
    chart.innerHTML = slice.map((m) => `
      <span class="month-col" title="${m.month} · ${m.count} accidents">
        <span class="month-bar ${m.count >= max * 0.85 ? "peak" : ""}" style="height:${Math.max(4, (m.count / max) * 100)}%"></span>
      </span>`).join("");
    labels.innerHTML = slice.map((m) => `<span>${m.month.slice(5)}</span>`).join("");
  }

  /* ---------------------------------------------------------- method */
  async function refreshMethod() {
    const id = $("#method-road").value || state.segmentId;
    if (!id) return;
    try {
      const data = await api(`/api/segment?id=${encodeURIComponent(id)}`);
      const chain = data.chain;
      const pred = data.prediction;
      state.segmentId = state.segmentId || id;
      renderThresholdDemo(data.segment);
      $("#method-matrix").innerHTML = matrixHtml(chain, true);
      $("#method-probs").innerHTML = ["L", "M", "H"].map((s) => `
        <div class="prob-row">
          <span class="prob-name"><i class="dot dot-${s.toLowerCase()}"></i>${NAMES[s]}</span>
          <span class="prob-track"><span class="prob-fill ${s}" style="width:${Math.max(1, pred.next[s] * 100)}%"></span></span>
          <span class="prob-value">${pct(pred.next[s])}</span>
        </div>`).join("");
      const acc = data.accuracy;
      const better = acc.accuracy != null && acc.baseline != null
        ? Math.round((acc.accuracy - acc.baseline) * 100)
        : null;
      $("#method-score").innerHTML = `
        <div class="score-cell">
          <span class="mini-label">Transitions used</span>
          <strong>${chain.samples.toLocaleString()}</strong>
        </div>
        <div class="score-cell">
          <span class="mini-label">Right guesses when tested blind</span>
          <strong>${acc.accuracy == null ? "—" : pct(acc.accuracy)}</strong>
        </div>
        <div class="score-cell">
          <span class="mini-label">Always-guess-the-common-level</span>
          <strong>${acc.baseline == null ? "—" : pct(acc.baseline)}</strong>
        </div>`;
      $("#method-score-note").textContent = better == null
        ? "A few more readings are needed before the chain can be tested."
        : better > 0
          ? `On this road the chain beats the always-guess baseline by ${better} percentage points. Read it as a rough signal, not a promise.`
          : `On this road the chain trails the baseline by ${Math.abs(better)} points. More varied readings usually help.`;
    } catch (err) { console.error(err); }
  }

  /* ---------------------------------------------------------- data */
  async function refreshData() {
    try {
      const stats = await api("/api/data");
      const caps = stats.capabilities || {};
      $("#data-kv").innerHTML = `
        <div class="kv-row"><dt>Traffic readings</dt><dd>${stats.readings.toLocaleString()}</dd></div>
        <div class="kv-row"><dt>Accident records</dt><dd>${stats.accidents.toLocaleString()}</dd></div>
        <div class="kv-row"><dt>Of those, sample records</dt><dd>${stats.sample_accidents.toLocaleString()}</dd></div>
        <div class="kv-row"><dt>Roads watched</dt><dd>${$("#road-select").options.length}</dd></div>
        <div class="kv-row"><dt>Database file</dt><dd>data/traffic_watch.db</dd></div>`;
      $("#tool-list").innerHTML = `
        <li><span class="check-mark ${caps.opencv ? "on" : ""}">${caps.opencv ? "✓" : "–"}</span> OpenCV ${caps.opencv ? "ready" : "not installed"}</li>
        <li><span class="check-mark ${caps.yolo ? "on" : ""}">${caps.yolo ? "✓" : "–"}</span> YOLO ${caps.yolo ? "ready" : "not installed"}</li>
        <li><span class="check-mark on">✓</span> SQLite storage</li>
        <li><span class="check-mark on">✓</span> OpenStreetMap tiles</li>`;
    } catch (err) { console.error(err); }
  }

  /* ---------------------------------------------------------- wiring */
  function fillRoadSelects(roads) {
    const options = roads
      .map((r) => `<option value="${r.id}">${escapeHtml(r.name)}</option>`)
      .join("");
    ["#road-select", "#method-road", "#acc-road"].forEach((sel) => {
      const el = $(sel);
      if (el && !el.options.length) {
        el.innerHTML = options;
        if (state.segmentId) el.value = state.segmentId;
      }
    });
    syncAccidentFormRoad();
  }

  function syncAccidentFormRoad() {
    const sel = $("#acc-road");
    if (!sel || !state.overview) return;
    const road = state.overview.roads.find((r) => r.id === sel.value) || state.overview.roads[0];
    if (!road) return;
    const mid = road.camera_point || road.coords[Math.floor(road.coords.length / 2)];
    $("#acc-area").value = road.area || "";
    $("#acc-lat").value = mid[0].toFixed(4);
    $("#acc-lon").value = mid[1].toFixed(4);
  }

  function wire() {
    $$(".nav-item").forEach((btn) =>
      btn.addEventListener("click", () => setView(btn.dataset.view))
    );

    $("#refresh-overview").addEventListener("click", () => {
      refreshOverview();
      toast("Overview refreshed");
    });

    $("#fit-map").addEventListener("click", () => {
      if (state.map) state.map.setView([13.045, 80.235], 12);
    });

    $("#road-search").addEventListener("input", (e) => {
      state.roadQuery = e.target.value;
      renderRoadsTable();
    });

    $$("#level-filter .chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        state.levelFilter = chip.dataset.level;
        $$("#level-filter .chip").forEach((c) => c.classList.toggle("is-on", c === chip));
        renderRoadsTable();
      });
    });

    $$("#map-toggles .chip[data-layer]").forEach((chip) => {
      chip.addEventListener("click", () => {
        const key = chip.dataset.layer;
        state.layers[key] = !state.layers[key];
        chip.classList.toggle("is-on", state.layers[key]);
        if (state.map && state.layerGroups[key]) {
          if (state.layers[key]) state.layerGroups[key].addTo(state.map);
          else state.map.removeLayer(state.layerGroups[key]);
        }
      });
    });

    $("#road-select").addEventListener("change", (e) => {
      selectRoad(e.target.value);
      refreshSegment();
    });

    $("#method-road").addEventListener("change", refreshMethod);

    $("#start-demo").addEventListener("click", () => startCamera("demo"));
    $("#use-webcam").addEventListener("click", () => startCamera("webcam"));
    $("#stop-camera").addEventListener("click", stopCamera);

    $("#snapshot-now").addEventListener("click", async () => {
      try {
        await postJson("/api/camera/snapshot", { id: state.segmentId });
        toast("Reading saved from live camera", true);
        await refreshSegment();
      } catch (err) {
        toast(err.message);
      }
    });

    $("#video-upload").addEventListener("change", async (e) => {
      const file = e.target.files[0];
      if (!file) return;
      const body = new FormData();
      body.append("segment_id", state.segmentId);
      body.append("file", file);
      $("#camera-note").textContent = `Uploading ${file.name}…`;
      try {
        await api("/api/camera/upload", { method: "POST", body });
        toast(`Video started: ${file.name}`, true);
        await refreshCameraState();
      } catch (err) {
        $("#camera-note").textContent = err.message;
        toast(err.message);
      } finally {
        e.target.value = "";
      }
    });

    $("#manual-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const value = Number($("#manual-count").value);
      try {
        await postJson("/api/reading", { segment_id: state.segmentId, vehicles: value });
        $("#camera-note").textContent = "Reading saved. The chain has been updated.";
        toast("Manual reading saved", true);
        await refreshSegment();
      } catch (err) {
        $("#camera-note").textContent = err.message;
        toast(err.message);
      }
    });

    $("#toggle-log-accident").addEventListener("click", () => {
      $("#log-accident-card").classList.toggle("is-hidden");
      syncAccidentFormRoad();
    });
    $("#close-log-accident").addEventListener("click", () => {
      $("#log-accident-card").classList.add("is-hidden");
    });
    $("#acc-road").addEventListener("change", syncAccidentFormRoad);
    $("#accident-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const sel = $("#acc-road");
      const roadName = sel.options[sel.selectedIndex] ? sel.options[sel.selectedIndex].text : "";
      try {
        await postJson("/api/accidents/add", {
          road: roadName,
          area: $("#acc-area").value,
          severity: $("#acc-severity").value,
          weather: $("#acc-weather").value,
          vehicles: Number($("#acc-vehicles").value),
          lat: Number($("#acc-lat").value),
          lon: Number($("#acc-lon").value),
        });
        $("#log-accident-card").classList.add("is-hidden");
        toast("Accident record saved", true);
        await refreshAccidents();
      } catch (err) {
        toast(err.message);
      }
    });

    $("#upload-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const file = $("#csv-file").files[0];
      const msg = $("#import-msg");
      if (!file) return;
      const body = new FormData();
      body.append("file", file);
      msg.textContent = "Uploading…";
      msg.className = "import-msg";
      try {
        const res = await api("/api/accidents/import", { method: "POST", body });
        msg.textContent = `Added ${res.added} records${res.skipped ? `, skipped ${res.skipped}` : ""}.`;
        msg.className = "import-msg ok";
        refreshData();
      } catch (err) {
        msg.textContent = err.message;
        msg.className = "import-msg err";
      }
    });

    $("#load-sample").addEventListener("click", async () => {
      const msg = $("#import-msg");
      try {
        const res = await postJson("/api/accidents/sample");
        msg.textContent = `Sample accidents rebuilt (${res.added} records).`;
        msg.className = "import-msg ok";
        refreshData();
      } catch (err) {
        msg.textContent = err.message;
        msg.className = "import-msg err";
      }
    });

    $("#reset-demo").addEventListener("click", async () => {
      const msg = $("#reset-msg");
      msg.textContent = "Rebuilding…";
      try {
        const res = await postJson("/api/reset");
        msg.textContent = `Done. ${res.traffic.toLocaleString()} readings and ${res.accidents} accidents.`;
        msg.className = "import-msg ok";
        await bootstrapData();
      } catch (err) {
        msg.textContent = err.message;
        msg.className = "import-msg err";
      }
    });

    $("#clear-readings").addEventListener("click", async () => {
      if (!confirm("Clear all traffic readings and alerts? You can rebuild demo data anytime.")) return;
      try {
        await postJson("/api/clear-readings");
        $("#reset-msg").textContent = "Traffic readings cleared.";
        $("#reset-msg").className = "import-msg";
        toast("Traffic readings cleared");
        await refreshSegment();
        refreshData();
      } catch (err) { console.error(err); }
    });

    $("#clear-accidents").addEventListener("click", async () => {
      if (!confirm("Clear all accident records? You can load sample records or import a CSV anytime.")) return;
      try {
        await postJson("/api/accidents/clear");
        $("#reset-msg").textContent = "Accident records cleared.";
        $("#reset-msg").className = "import-msg";
        toast("Accident records cleared");
        refreshData();
      } catch (err) { console.error(err); }
    });

    window.addEventListener("hashchange", () => {
      const view = location.hash.replace("#", "") || "overview";
      if (view !== state.view) setView(view, { silent: true });
    });

    // Keep the pages fresh, but only the one in front of the user.
    setInterval(() => {
      if (document.hidden) return;
      if (state.view === "overview") refreshOverview();
      else if (state.view === "accidents") refreshAccidents();
      else if (state.view === "road" && !state.stillTimer) refreshCameraState();
    }, 15000);
  }

  async function bootstrapData() {
    const data = await api("/api/overview");
    state.overview = data;
    fillRoadSelects(data.roads);
    if (!state.segmentId) state.segmentId = data.roads[0].id;
    renderOverview(data);
    const alerts = await api("/api/alerts");
    renderAlerts(alerts.alerts);
    $("#method-road").value = state.segmentId;
  }

  async function start() {
    wire();
    try {
      await bootstrapData();
    } catch (err) {
      console.error(err);
      $("#live-text").textContent = "Server not reachable";
    }
    const initial = location.hash.replace("#", "") || "overview";
    setView(["overview", "road", "accidents", "method", "data"].includes(initial) ? initial : "overview", { silent: true });
    if (state.view === "overview") setTimeout(() => state.map && state.map.invalidateSize(), 100);
  }

  document.addEventListener("DOMContentLoaded", start);
})();
