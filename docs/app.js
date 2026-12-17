(() => {
  "use strict";

  const DATA_URL = "data/status.json";
  const DEFAULT_CENTER = [-23.525, -46.585];
  const DEFAULT_ZOOM = 11;
  const AUTO_REFRESH_MS = 5 * 60 * 1000;

  const state = {
    data: null,
    statusFilter: "ativos",
    monitoredOnly: false,
    searchQuery: "",
    radarVisible: true,
    radarFrameIdx: 0,
    showInactiveOnMap: false,
    saispExpanded: false,
    map: null,
    radarLayer: null,
    cgeLayer: null,
    rainLayer: null,
    markerByPointId: new Map(),
  };

  // ==================== Utilitários ====================

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function norm(str) {
    return String(str ?? "")
      .normalize("NFD")
      .replace(/[\u0300-\u036f]/g, "")
      .toLowerCase();
  }

  function formatRelativeTime(isoUtc) {
    if (!isoUtc) return "";
    const diffMin = Math.max(0, Math.round((Date.now() - Date.parse(isoUtc)) / 60000));
    if (diffMin < 1) return "agora";
    if (diffMin === 1) return "há 1 min";
    if (diffMin < 60) return `há ${diffMin} min`;
    const hours = Math.floor(diffMin / 60);
    const rem = diffMin % 60;
    return rem > 0 ? `há ${hours}h${String(rem).padStart(2, "0")}` : `há ${hours}h`;
  }

  function formatMm(val) {
    const n = Number(val || 0);
    return `${n.toFixed(1).replace(".", ",")} mm`;
  }

  function weatherEmoji(icon) {
    const map = {
      clear: "☀️",
      partly_cloudy: "⛅",
      cloudy: "☁️",
      fog: "🌫️",
      drizzle: "🌦️",
      rain: "🌧️",
      heavy_rain: "⛈️",
      storm: "🌩️",
    };
    return map[icon] || "☁️";
  }

  function precisionLabel(precision) {
    if (precision === "landmark") return "Localização aproximada (trecho/referência)";
    if (precision === "geocoded") return "Localização geocodificada (via/bairro)";
    return "Localização aproximada (centróide da subprefeitura)";
  }

  // ==================== Mapa Leaflet ====================

  function initMap() {
    if (state.map) return;

    state.map = L.map("map", {
      center: DEFAULT_CENTER,
      zoom: DEFAULT_ZOOM,
      minZoom: 9,
      maxZoom: 17,
      zoomControl: true,
    });

    L.tileLayer(
      "https://tile.openstreetmap.org/{z}/{x}/{y}.png",
      {
        maxZoom: 19,
        attribution:
          '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
      }
    ).addTo(state.map);

    state.cgeLayer = L.layerGroup().addTo(state.map);
    state.rainLayer = L.layerGroup().addTo(state.map);
  }

  function updateRadarLayer() {
    if (!state.map) return;

    if (state.radarLayer) {
      state.map.removeLayer(state.radarLayer);
      state.radarLayer = null;
    }

    const radar = state.data?.radar;
    const frames = radar?.frames || [];
    const radarBar = document.getElementById("radar-bar");
    const radarSlider = document.getElementById("radar-slider");
    const radarTime = document.getElementById("radar-time");
    const btnRadar = document.getElementById("btn-toggle-radar");

    if (!frames.length) {
      radarBar.classList.add("hidden");
      btnRadar.textContent = "Radar: Indisponível";
      btnRadar.classList.remove("active");
      btnRadar.disabled = true;
      return;
    }

    btnRadar.disabled = false;
    btnRadar.classList.toggle("active", state.radarVisible);
    btnRadar.setAttribute("aria-pressed", String(state.radarVisible));
    btnRadar.textContent = state.radarVisible ? "Radar: Ligado" : "Radar: Desligado";

    const clampedIdx = Math.min(Math.max(0, state.radarFrameIdx), frames.length - 1);
    state.radarFrameIdx = clampedIdx;
    radarSlider.max = String(frames.length - 1);
    radarSlider.value = String(clampedIdx);

    const frame = frames[clampedIdx];
    radarTime.textContent = frame.time_brt || "--:--";
    radarBar.classList.toggle("hidden", !state.radarVisible);

    if (!state.radarVisible) return;

    // RainViewer plano gratuito entrega dados nativos até z=7; maxNativeZoom: 7 evita tiles vazios ao dar zoom
    state.radarLayer = L.tileLayer(frame.tile_url, {
      opacity: 0.62,
      maxNativeZoom: radar.max_native_zoom || 7,
      maxZoom: 17,
      zIndex: 250,
      attribution: 'Radar &copy; <a href="https://www.rainviewer.com/">RainViewer</a>',
    }).addTo(state.map);
  }

  function renderMapMarkers() {
    if (!state.map || !state.data) return;

    state.cgeLayer.clearLayers();
    state.rainLayer.clearLayers();
    state.markerByPointId.clear();

    // 1. Pontos de medição de chuva (Open-Meteo)
    for (const r of state.data.rain || []) {
      const icon = L.divIcon({
        className: "rain-pin-wrap",
        html: `<div class="rain-pin rain-${esc(r.intensity)}">${esc(r.short_name)} · ${r.rain_1h_mm.toFixed(1).replace(".", ",")} mm/h</div>`,
        iconSize: null,
      });

      const popupHtml = `
        <div style="min-width:190px">
          <strong>${esc(r.name)}</strong><br/>
          <span>${weatherEmoji(r.weather_icon)} ${esc(r.weather_label)} (${r.temperature_c.toFixed(1).replace(".", ",")} °C)</span>
          <hr style="border:none;border-top:1px solid #e2e8f0;margin:6px 0"/>
          <div>Chuva atual (15 min): <strong>${formatMm(r.precip_current_15m_mm)}</strong></div>
          <div>Última 1 hora: <strong>${formatMm(r.rain_1h_mm)}/h</strong></div>
          <div>Acumulado 3h: <strong>${formatMm(r.rain_3h_mm)}</strong></div>
        </div>
      `;

      L.marker([r.lat, r.lon], { icon, zIndexOffset: 100 })
        .bindPopup(popupHtml)
        .addTo(state.rainLayer);
    }

    // 2. Pontos do CGE-SP
    const points = state.data.cge?.points || [];
    for (const p of points) {
      if (!p.ativo && !state.showInactiveOnMap) continue;

      let fillColor = "#64748b";
      let strokeColor = "#334155";
      let radius = 6;
      let fillOpacity = 0.65;

      if (p.ativo && !p.transitavel) {
        fillColor = "#dc2626";
        strokeColor = "#ffffff";
        radius = p.corredor_monitorado ? 10 : 8;
        fillOpacity = 0.92;
      } else if (p.ativo && p.transitavel) {
        fillColor = "#f59e0b";
        strokeColor = "#ffffff";
        radius = p.corredor_monitorado ? 9 : 7.5;
        fillOpacity = 0.9;
      }

      const horario = p.ativo
        ? `Ativo desde ${p.inicio || "--:--"}`
        : `De ${p.inicio || "--:--"} até ${p.fim || "--:--"}`;

      const popupHtml = `
        <div style="min-width:210px">
          <div style="font-size:11px;font-weight:700;text-transform:uppercase;color:${p.ativo ? (p.transitavel ? "#b45309" : "#b91c1c") : "#475569"}">
            ${esc(p.status_label)} ${p.corredor_monitorado ? `• ${esc(p.corredor_tag)}` : ""}
          </div>
          <div style="font-weight:700;margin:3px 0">${esc(p.via || "Via não informada")}</div>
          <div style="font-size:12px">
            ${p.referencia ? `<strong>Ref.:</strong> ${esc(p.referencia)}<br/>` : ""}
            ${p.sentido ? `<strong>Sentido:</strong> ${esc(p.sentido)}<br/>` : ""}
            <strong>Bairro:</strong> ${esc(p.bairro)} (${esc(p.regiao)})<br/>
            <strong>Horário:</strong> ${esc(horario)}
          </div>
          <div style="font-size:11px;color:#64748b;margin-top:5px">${esc(precisionLabel(p.coord_precision))}</div>
        </div>
      `;

      const marker = L.circleMarker([p.lat, p.lon], {
        radius,
        color: strokeColor,
        weight: 2,
        fillColor,
        fillOpacity,
      })
        .bindPopup(popupHtml)
        .addTo(state.cgeLayer);

      state.markerByPointId.set(p.id, marker);
    }
  }

  // ==================== Renderização da UI ====================

  function renderBanner() {
    const d = state.data;
    const banner = document.getElementById("status-banner");
    const risk = d.risk || { level: "verde", label: "Normal", summary: "" };
    const counts = d.cge?.counts || {};
    const saispActive = d.saisp?.active_alerts || [];

    banner.className = `status-banner status-${risk.level || "verde"}`;
    document.getElementById("risk-badge").textContent = `Risco ${risk.label || "Normal"}`;
    document.getElementById("risk-summary").textContent = risk.summary || "Dados carregados.";

    document.getElementById("kpi-intrans").textContent = String(counts.active_intransitavel ?? 0);
    document.getElementById("kpi-trans").textContent = String(counts.active_transitavel ?? 0);

    const maxRain = risk.metrics?.max_rain_1h_mm ?? 0;
    document.getElementById("kpi-rain").textContent = `${Number(maxRain).toFixed(1).replace(".", ",")} mm/h`;

    const criticalRivers = d.saisp?.main_river_critical_count ?? 0;
    document.getElementById("kpi-saisp").textContent =
      criticalRivers > 0
        ? `${criticalRivers} alerta(s)`
        : saispActive.length > 0
          ? `${saispActive.length} atenção`
          : "Normais";

    const rel = formatRelativeTime(d.generated_at_utc);
    document.getElementById("last-updated").textContent =
      `Atualizado em ${d.generated_at_brt || "--"} BRT${rel ? ` (${rel})` : ""}`;

    // Alerta se alguma fonte falhou na última coleta
    const failed = Object.entries(d.source_status || {}).filter(([, v]) => !v.ok);
    const notice = document.getElementById("partial-warning");
    if (failed.length > 0) {
      const names = failed.map(([k]) => k.toUpperCase()).join(", ");
      notice.textContent = `Aviso: indisponibilidade temporária em ${names} na última coleta. As demais fontes continuam ativas.`;
      notice.classList.remove("hidden");
    } else {
      notice.classList.add("hidden");
    }
  }

  function renderRainCards() {
    const grid = document.getElementById("rain-grid");
    const list = state.data?.rain || [];

    if (!list.length) {
      grid.innerHTML = `<div class="card empty-state neutral">Leituras de chuva indisponíveis no momento.</div>`;
      return;
    }

    grid.innerHTML = list
      .map((r) => {
        const pct = Math.min(100, Math.max(6, Math.round((r.rain_1h_mm / 15) * 100)));
        const seriesHtml = (r.hourly_series || [])
          .map((pt) => `<span>${esc(pt.time)}: <strong>${pt.mm.toFixed(1).replace(".", ",")}</strong></span>`)
          .join("");

        return `
          <article class="card rain-card" data-lat="${r.lat}" data-lon="${r.lon}" tabindex="0" role="button" aria-label="Centralizar mapa em ${esc(r.name)}">
            <div class="rain-card-head">
              <div>
                <h3 class="rain-region">${esc(r.name)}</h3>
                <p class="rain-condition">${weatherEmoji(r.weather_icon)} ${esc(r.weather_label)}</p>
              </div>
              <span class="rain-temp">${r.temperature_c.toFixed(1).replace(".", ",")} °C</span>
            </div>
            <div class="rain-metrics">
              <div class="rain-metric">
                <span>15 min</span>
                <strong>${formatMm(r.precip_current_15m_mm)}</strong>
              </div>
              <div class="rain-metric">
                <span>Última 1h</span>
                <strong>${formatMm(r.rain_1h_mm)}</strong>
              </div>
              <div class="rain-metric">
                <span>Últimas 3h</span>
                <strong>${formatMm(r.rain_3h_mm)}</strong>
              </div>
            </div>
            <div class="intensity-bar" title="Intensidade da chuva na última hora">
              <div class="intensity-fill intensity-${esc(r.intensity)}" style="width:${pct}%"></div>
            </div>
            ${seriesHtml ? `<div class="rain-spark">${seriesHtml}</div>` : ""}
          </article>
        `;
      })
      .join("");

    grid.querySelectorAll(".rain-card").forEach((card) => {
      const focusRegion = () => {
        const lat = Number(card.dataset.lat);
        const lon = Number(card.dataset.lon);
        if (state.map && !Number.isNaN(lat) && !Number.isNaN(lon)) {
          state.map.flyTo([lat, lon], 13, { duration: 0.6 });
          document.getElementById("map").scrollIntoView({ behavior: "smooth", block: "center" });
        }
      };
      card.addEventListener("click", focusRegion);
      card.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          focusRegion();
        }
      });
    });
  }

  function renderSaispAlerts() {
    const container = document.getElementById("saisp-container");
    const subEl = document.getElementById("saisp-sub");
    const saisp = state.data?.saisp;
    const alerts = saisp?.active_alerts || [];

    if (!state.data?.source_status?.saisp?.ok) {
      container.innerHTML = `<div class="card empty-state neutral">Avisos do SAISP temporariamente indisponíveis.</div>`;
      return;
    }

    if (!alerts.length) {
      const normCount = saisp?.returned_to_normal_count || 0;
      subEl.textContent = `Avisos hidrológicos públicos das últimas ${saisp?.window_hours || 18}h na bacia do Alto Tietê`;
      container.innerHTML = `
        <div class="empty-state">
          Rios monitorados pelo SAISP sem alerta ativo nas últimas ${saisp?.window_hours || 18}h${normCount > 0 ? ` (${normCount} posto(s) retornaram ao estado normal)` : ""}.
        </div>
      `;
      return;
    }

    const MAX_COLLAPSED = 6;
    const visibleAlerts = state.saispExpanded ? alerts : alerts.slice(0, MAX_COLLAPSED);
    subEl.textContent =
      `${alerts.length} posto(s) em atenção/alerta/emergência nas últimas ${saisp?.window_hours || 18}h ` +
      `(${saisp?.main_river_critical_count || 0} em alerta/emergência nos rios principais)`;

    const cardsHtml = visibleAlerts
      .map((a) => {
        const pillCls =
          a.level === "EMERGENCIA"
            ? "pill-red"
            : a.level === "ALERTA"
              ? "pill-orange"
              : "pill-amber";

        return `
          <article class="card saisp-card level-${esc(a.level)}">
            <div class="saisp-head">
              <span class="saisp-name">${esc(a.station_name)}</span>
              <div class="saisp-meta">
                ${a.main_basin_river ? `<span class="pill pill-blue">Rio principal</span>` : ""}
                <span class="pill ${pillCls}">${esc(a.level)}</span>
                <span>${esc(a.time_brt)}</span>
              </div>
            </div>
            <p class="saisp-msg">${esc(a.message)}</p>
          </article>
        `;
      })
      .join("");

    const toggleHtml =
      alerts.length > MAX_COLLAPSED
        ? `<div class="saisp-toggle-wrap">
             <button id="btn-toggle-saisp" class="ctrl-btn" type="button">
               ${state.saispExpanded ? "Recolher avisos do SAISP" : `Ver todos os ${alerts.length} avisos do SAISP`}
             </button>
           </div>`
        : "";

    container.innerHTML = cardsHtml + toggleHtml;

    const btnToggle = document.getElementById("btn-toggle-saisp");
    if (btnToggle) {
      btnToggle.addEventListener("click", () => {
        state.saispExpanded = !state.saispExpanded;
        renderSaispAlerts();
      });
    }
  }

  function renderCgeList() {
    const listEl = document.getElementById("cge-list");
    const subEl = document.getElementById("cge-sub");
    const points = state.data?.cge?.points || [];
    const counts = state.data?.cge?.counts || {};

    if (!state.data?.source_status?.cge_sp?.ok) {
      listEl.innerHTML = `<div class="empty-state neutral">Não foi possível consultar o CGE-SP na última atualização.</div>`;
      return;
    }

    const q = norm(state.searchQuery);
    const filtered = points.filter((p) => {
      if (state.statusFilter === "ativos" && !p.ativo) return false;
      if (state.statusFilter === "intransitavel" && !(p.ativo && !p.transitavel)) return false;
      if (state.statusFilter === "transitavel" && !(p.ativo && p.transitavel)) return false;
      if (state.statusFilter === "inativos" && p.ativo) return false;
      if (state.monitoredOnly && !p.corredor_monitorado) return false;

      if (q) {
        const hay = norm(`${p.via} ${p.referencia} ${p.bairro} ${p.regiao} ${p.sentido} ${p.corredor_tag}`);
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    subEl.textContent =
      `Exibindo ${filtered.length} de ${counts.total_today ?? points.length} registro(s) de hoje ` +
      `(${counts.active_total ?? 0} ativo(s)) — clique em um item para localizar no mapa`;

    if (!filtered.length) {
      const isCleanActive =
        (state.statusFilter === "ativos" || state.statusFilter === "intransitavel" || state.statusFilter === "transitavel") &&
        !q;

      if (isCleanActive) {
        const scope = state.monitoredOnly ? "nas Marginais, Zona Leste e eixo Guarulhos–SP" : "em São Paulo";
        listEl.innerHTML = `<div class="empty-state">Tudo limpo: nenhum ponto de alagamento neste filtro ${scope} no momento.</div>`;
      } else {
        listEl.innerHTML = `<div class="empty-state neutral">Nenhum ponto encontrado para o filtro ou busca informada.</div>`;
      }
      return;
    }

    listEl.innerHTML = filtered
      .map((p) => {
        let statusPill = "pill-slate";
        if (p.ativo && !p.transitavel) statusPill = "pill-red";
        else if (p.ativo && p.transitavel) statusPill = "pill-amber";

        const timeTxt = p.ativo
          ? `Ativo desde ${p.inicio || "--:--"}`
          : `${p.inicio || "--:--"} – ${p.fim || "--:--"}`;

        return `
          <article class="cge-item ${esc(p.status)}" data-point-id="${esc(p.id)}" data-ativo="${p.ativo}" tabindex="0" role="button">
            <div class="cge-item-top">
              <div class="cge-badges">
                <span class="pill ${statusPill}">${esc(p.status_label)}</span>
                ${p.corredor_monitorado ? `<span class="pill pill-blue">${esc(p.corredor_tag)}</span>` : ""}
                <span class="pill pill-slate">${esc(p.bairro || p.regiao)}</span>
              </div>
              <span class="cge-time">${esc(timeTxt)}</span>
            </div>
            <div class="cge-via">${esc(p.via || "Via não informada")}</div>
            <p class="cge-details">
              ${p.referencia ? `<strong>Ref.:</strong> ${esc(p.referencia)}` : ""}
              ${p.referencia && p.sentido ? " • " : ""}
              ${p.sentido ? `<strong>Sentido:</strong> ${esc(p.sentido)}` : ""}
            </p>
          </article>
        `;
      })
      .join("");

    listEl.querySelectorAll(".cge-item").forEach((item) => {
      const locateOnMap = () => {
        const id = item.dataset.pointId;
        const isAtivo = item.dataset.ativo === "true";

        if (!isAtivo && !state.showInactiveOnMap) {
          state.showInactiveOnMap = true;
          const btn = document.getElementById("btn-toggle-inactive");
          btn.classList.add("active");
          btn.setAttribute("aria-pressed", "true");
          renderMapMarkers();
        }

        const marker = state.markerByPointId.get(id);
        if (marker && state.map) {
          const latlng = marker.getLatLng();
          state.map.flyTo(latlng, 14, { duration: 0.6 });
          marker.openPopup();
          document.getElementById("map").scrollIntoView({ behavior: "smooth", block: "center" });
        }
      };

      item.addEventListener("click", locateOnMap);
      item.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          locateOnMap();
        }
      });
    });
  }

  function renderFooterSources() {
    const wrap = document.getElementById("source-pills");
    const labels = {
      cge_sp: "CGE-SP",
      open_meteo: "Open-Meteo",
      saisp: "SAISP Avisos",
      rainviewer: "RainViewer",
    };

    const entries = Object.entries(state.data?.source_status || {});
    wrap.innerHTML = entries
      .map(([key, info]) => {
        const cls = info.ok ? "pill-green" : "pill-red";
        const icon = info.ok ? "✓" : "✕";
        const title = info.ok ? info.note || "OK" : info.error || "Erro";
        return `<span class="pill ${cls}" title="${esc(title)}">${icon} ${esc(labels[key] || key)}</span>`;
      })
      .join("");
  }

  function renderAll() {
    initMap();
    renderBanner();

    const frames = state.data?.radar?.frames || [];
    state.radarFrameIdx = Math.max(0, frames.length - 1);
    updateRadarLayer();
    renderMapMarkers();

    renderRainCards();
    renderSaispAlerts();
    renderCgeList();
    renderFooterSources();
  }

  // ==================== Carga de Dados e Eventos ====================

  async function loadStatus() {
    try {
      const res = await fetch(`${DATA_URL}?t=${Date.now()}`, { cache: "no-store" });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      state.data = await res.json();
      renderAll();
    } catch (err) {
      console.error("Falha ao carregar status.json:", err);
      document.getElementById("risk-badge").textContent = "Erro ao carregar";
      document.getElementById("risk-summary").textContent =
        "Não foi possível carregar docs/data/status.json. Execute scripts/update_data.py ou tente novamente.";
    }
  }

  function bindEvents() {
    document.getElementById("btn-refresh").addEventListener("click", loadStatus);

    document.getElementById("btn-toggle-radar").addEventListener("click", () => {
      state.radarVisible = !state.radarVisible;
      updateRadarLayer();
    });

    document.getElementById("radar-slider").addEventListener("input", (e) => {
      state.radarFrameIdx = Number(e.target.value);
      updateRadarLayer();
    });

    document.getElementById("btn-toggle-inactive").addEventListener("click", (e) => {
      state.showInactiveOnMap = !state.showInactiveOnMap;
      e.currentTarget.classList.toggle("active", state.showInactiveOnMap);
      e.currentTarget.setAttribute("aria-pressed", String(state.showInactiveOnMap));
      renderMapMarkers();
    });

    document.getElementById("btn-center-map").addEventListener("click", () => {
      if (state.map) state.map.flyTo(DEFAULT_CENTER, DEFAULT_ZOOM, { duration: 0.5 });
    });

    document.querySelectorAll(".filter-chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        document.querySelectorAll(".filter-chip").forEach((c) => c.classList.remove("active"));
        chip.classList.add("active");
        state.statusFilter = chip.dataset.status;
        renderCgeList();
      });
    });

    document.getElementById("chk-monitored-only").addEventListener("change", (e) => {
      state.monitoredOnly = e.target.checked;
      renderCgeList();
    });

    document.getElementById("search-input").addEventListener("input", (e) => {
      state.searchQuery = e.target.value;
      renderCgeList();
    });
  }

  document.addEventListener("DOMContentLoaded", () => {
    bindEvents();
    loadStatus();
    setInterval(loadStatus, AUTO_REFRESH_MS);
  });
})();
