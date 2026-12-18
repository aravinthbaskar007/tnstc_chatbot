/**
 * Main UI & API wiring for TNSTC AI.
 * Uses a single API_BASE constant from data-api-base and never hardcodes transport data or UI text.
 */
(function () {
  "use strict";

  const API_BASE = (document.body && document.body.dataset.apiBase) || "";
  let publicConfig = null;
  let lastRoutesData = null;
  let lastSchedulesData = null;
  let lastFaresData = null;
  let lastStopsData = null;

  function t(key) {
    if (window.TNSTC_I18N && typeof window.TNSTC_I18N.t === "function") {
      return window.TNSTC_I18N.t(key);
    }
    return key;
  }

  function lang() {
    if (window.TNSTC_I18N && typeof window.TNSTC_I18N.getLanguage === "function") {
      return window.TNSTC_I18N.getLanguage();
    }
    return "en";
  }

  function pickLocale(obj, baseField) {
    if (!obj) return "";
    const suffix = lang() === "ta" ? "_ta" : "_en";
    return obj[baseField + suffix] || obj[baseField + "_en"] || "";
  }

  function showToast(message, isError = false) {
    const region = document.getElementById("toastRegion");
    if (!region || !message) return;
    const toast = document.createElement("div");
    toast.className = isError ? "toast toast--error" : "toast";
    toast.textContent = message;
    region.appendChild(toast);
    window.setTimeout(() => {
      toast.remove();
    }, 4500);
  }

  window.TNSTC_UI = {
    API_BASE,
    showToast,
    getConfig: () => publicConfig,
  };

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function createVerificationBadge(isVerified) {
    const badge = el(
      "span",
      isVerified ? "badge badge--verified" : "badge badge--demo",
      isVerified ? t("disclaimer.badge_verified") : t("disclaimer.badge_demo")
    );
    return badge;
  }

  function renderState(container, message, isError = false) {
    if (!container) return;
    container.replaceChildren();
    const box = el("div", isError ? "state-box state-box--error" : "state-box", message);
    container.appendChild(box);
  }

  async function apiGet(path) {
    const response = await fetch(`${API_BASE}${path}`);
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const msg = (data && data.error && data.error.message) || t("bus_info.error_fetch");
      throw new Error(msg);
    }
    return data;
  }

  // ---------------------------------------------------------------------------
  // Mobile Navigation
  // ---------------------------------------------------------------------------
  function initNavbar() {
    const toggle = document.getElementById("navToggle");
    const menu = document.getElementById("navMenu");
    if (!toggle || !menu) return;

    toggle.addEventListener("click", () => {
      const expanded = toggle.getAttribute("aria-expanded") === "true";
      toggle.setAttribute("aria-expanded", expanded ? "false" : "true");
      menu.classList.toggle("is-open", !expanded);
    });

    menu.querySelectorAll("a").forEach((link) => {
      link.addEventListener("click", () => {
        menu.classList.remove("is-open");
        toggle.setAttribute("aria-expanded", "false");
      });
    });

    const startBtn = document.getElementById("startChattingBtn");
    if (startBtn) {
      startBtn.addEventListener("click", () => {
        window.setTimeout(() => {
          const input = document.getElementById("chatInput");
          if (input) input.focus();
        }, 250);
      });
    }
  }

  // ---------------------------------------------------------------------------
  // Tabs
  // ---------------------------------------------------------------------------
  function initTabs() {
    const tabButtons = document.querySelectorAll(".tab-btn[data-tab]");
    if (!tabButtons.length) return;

    const panelMap = {
      routes: document.getElementById("panelRoutes"),
      schedules: document.getElementById("panelSchedules"),
      fares: document.getElementById("panelFares"),
      stops: document.getElementById("panelStops"),
    };

    tabButtons.forEach((btn) => {
      btn.addEventListener("click", () => {
        const target = btn.getAttribute("data-tab");
        tabButtons.forEach((b) => {
          const active = b === btn;
          b.classList.toggle("is-active", active);
          b.setAttribute("aria-selected", active ? "true" : "false");
        });
        Object.entries(panelMap).forEach(([name, panel]) => {
          if (!panel) return;
          const active = name === target;
          panel.classList.toggle("is-active", active);
          panel.hidden = !active;
        });
      });
    });
  }

  // ---------------------------------------------------------------------------
  // Dynamic Autocomplete Datalist & Hero Stats from API
  // ---------------------------------------------------------------------------
  function populateStopDatalist(stops) {
    const datalist = document.getElementById("stopOptionsList");
    if (!datalist || !Array.isArray(stops)) return;
    datalist.replaceChildren();
    const seen = new Set();

    stops.forEach((stop) => {
      const candidates = [stop.name_en, stop.name_ta, ...(stop.aliases || [])];
      candidates.forEach((value) => {
        const trimmed = String(value || "").trim();
        if (!trimmed || seen.has(trimmed.toLowerCase())) return;
        seen.add(trimmed.toLowerCase());
        const opt = document.createElement("option");
        opt.value = trimmed;
        datalist.appendChild(opt);
      });
    });
  }

  function populateBusTypeSelects(busTypes) {
    if (!Array.isArray(busTypes)) return;
    ["schedBusType", "fareBusType"].forEach((selectId) => {
      const sel = document.getElementById(selectId);
      if (!sel) return;
      const firstOption = sel.querySelector("option[value='']");
      const preservedValue = sel.value;
      sel.replaceChildren();
      if (firstOption) sel.appendChild(firstOption);
      busTypes.forEach((bt) => {
        const opt = document.createElement("option");
        opt.value = bt;
        opt.textContent = bt;
        sel.appendChild(opt);
      });
      if (preservedValue) sel.value = preservedValue;
    });
  }

  async function loadStartupMetadata() {
    try {
      const cfg = await apiGet("/api/config");
      publicConfig = cfg;
      populateBusTypeSelects(cfg.bus_types || []);
      window.dispatchEvent(new CustomEvent("tnstc:configloaded", { detail: cfg }));
      renderBookingSection();
    } catch (err) {
      console.error("Failed to fetch /api/config:", err);
    }

    try {
      const health = await apiGet("/api/health");
      const counts = (health.database && health.database.counts) || {};
      const routesEl = document.getElementById("statRoutesCount");
      const stopsEl = document.getElementById("statStopsCount");
      if (routesEl && counts.routes !== undefined) routesEl.textContent = String(counts.routes);
      if (stopsEl && counts.bus_stops !== undefined) stopsEl.textContent = String(counts.bus_stops);
    } catch (_err) {
      // Non-fatal
    }

    try {
      const stopsPayload = await apiGet("/api/stops?kind=intercity&limit=200");
      populateStopDatalist(stopsPayload.stops || []);
    } catch (_err) {
      // Non-fatal
    }
  }

  // ---------------------------------------------------------------------------
  // Route Search Renderer
  // ---------------------------------------------------------------------------
  function renderRoutes(routes) {
    const container = document.getElementById("routeResults");
    if (!container) return;
    lastRoutesData = routes;
    container.replaceChildren();

    if (!routes || !routes.length) {
      renderState(container, t("bus_info.empty_routes"));
      return;
    }

    routes.forEach((route) => {
      const card = el("article", "result-card");

      const head = el("div", "result-card__head");
      const title = el("h3", "result-card__title", pickLocale(route, "route_name"));
      head.appendChild(title);
      head.appendChild(createVerificationBadge(route.is_verified === 1));
      card.appendChild(head);

      const meta = el("div", "result-meta");

      const mOrigin = el("div", "result-meta-item");
      mOrigin.appendChild(el("strong", null, t("bus_info.label_from")));
      mOrigin.appendChild(document.createTextNode(pickLocale(route.origin, "name")));
      meta.appendChild(mOrigin);

      const mDest = el("div", "result-meta-item");
      mDest.appendChild(el("strong", null, t("bus_info.label_to")));
      mDest.appendChild(document.createTextNode(pickLocale(route.destination, "name")));
      meta.appendChild(mDest);

      const mVia = el("div", "result-meta-item");
      mVia.appendChild(el("strong", null, t("bus_info.field_via")));
      mVia.appendChild(document.createTextNode(pickLocale(route, "via") || "-"));
      meta.appendChild(mVia);

      const mDist = el("div", "result-meta-item");
      mDist.appendChild(el("strong", null, t("bus_info.field_distance")));
      mDist.appendChild(
        document.createTextNode(
          route.distance_km ? `${route.distance_km} ${t("bus_info.km_unit")}` : "-"
        )
      );
      meta.appendChild(mDist);

      const mDur = el("div", "result-meta-item");
      mDur.appendChild(el("strong", null, t("bus_info.field_duration")));
      mDur.appendChild(document.createTextNode(pickLocale(route, "estimated_duration") || "-"));
      meta.appendChild(mDur);

      card.appendChild(meta);

      // Schedules attached to route
      if (Array.isArray(route.schedules) && route.schedules.length) {
        const list = el("ul", "mini-schedule-list");
        route.schedules.forEach((s) => {
          const li = el("li", "mini-schedule-item");
          const left = el(
            "span",
            null,
            `${s.service_number} • ${pickLocale(s, "service_name")} (${s.bus_type})`
          );
          const fareText =
            s.fare_inr !== null && s.fare_inr !== undefined
              ? `₹${Number(s.fare_inr).toFixed(0)}`
              : t("bus_info.fare_not_verified");
          const right = el(
            "strong",
            null,
            `${s.departure_time} → ${s.arrival_time || "-"} | ${fareText}`
          );
          li.appendChild(left);
          li.appendChild(right);
          list.appendChild(li);
        });
        card.appendChild(list);
      } else {
        card.appendChild(el("p", "result-provenance", t("bus_info.schedule_none")));
      }

      const prov = el("div", "result-provenance");
      prov.appendChild(el("span", null, `${t("bus_info.field_source")}: ${route.source}`));
      prov.appendChild(el("span", null, `${t("bus_info.field_updated")}: ${route.last_updated}`));
      card.appendChild(prov);

      container.appendChild(card);
    });
  }

  // ---------------------------------------------------------------------------
  // Schedules Renderer (Desktop Table + Mobile Cards)
  // ---------------------------------------------------------------------------
  function renderSchedules(schedules) {
    const container = document.getElementById("scheduleResults");
    if (!container) return;
    lastSchedulesData = schedules;
    container.replaceChildren();

    if (!schedules || !schedules.length) {
      renderState(container, t("bus_info.empty_schedules"));
      return;
    }

    // Desktop Table
    const desktopWrap = el("div", "schedules-desktop");
    const table = el("table", "data-table");
    const thead = document.createElement("thead");
    const headRow = document.createElement("tr");
    [
      t("bus_info.field_route"),
      t("bus_info.field_service"),
      t("bus_info.field_bus_type"),
      t("bus_info.field_departure"),
      t("bus_info.field_arrival"),
      t("bus_info.field_days"),
      t("bus_info.field_fare"),
      t("bus_info.field_source"),
    ].forEach((heading) => {
      headRow.appendChild(el("th", null, heading));
    });
    thead.appendChild(headRow);
    table.appendChild(thead);

    const tbody = document.createElement("tbody");
    schedules.forEach((s) => {
      const tr = document.createElement("tr");
      tr.appendChild(el("td", null, pickLocale(s, "route_name")));
      tr.appendChild(el("td", null, `${s.service_number} — ${pickLocale(s, "service_name")}`));
      tr.appendChild(el("td", null, s.bus_type));
      tr.appendChild(el("td", null, s.departure_time));
      tr.appendChild(el("td", null, s.arrival_time || "-"));
      tr.appendChild(el("td", null, s.operating_days));

      const fareTd = document.createElement("td");
      if (s.fare_inr !== null && s.fare_inr !== undefined) {
        fareTd.textContent = `₹${Number(s.fare_inr).toFixed(0)}`;
      } else {
        fareTd.appendChild(el("span", "badge badge--unverified-fare", t("bus_info.fare_not_verified")));
      }
      tr.appendChild(fareTd);

      const srcTd = document.createElement("td");
      srcTd.appendChild(createVerificationBadge(s.is_verified === 1));
      srcTd.appendChild(document.createTextNode(` ${s.last_updated}`));
      tr.appendChild(srcTd);

      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    desktopWrap.appendChild(table);
    container.appendChild(desktopWrap);

    // Mobile Cards
    const mobileWrap = el("div", "schedules-mobile");
    schedules.forEach((s) => {
      const card = el("article", "result-card");
      const head = el("div", "result-card__head");
      head.appendChild(el("h3", "result-card__title", pickLocale(s, "route_name")));
      head.appendChild(createVerificationBadge(s.is_verified === 1));
      card.appendChild(head);

      const meta = el("div", "result-meta");
      const addMeta = (label, val) => {
        const item = el("div", "result-meta-item");
        item.appendChild(el("strong", null, label));
        item.appendChild(document.createTextNode(val));
        meta.appendChild(item);
      };
      addMeta(t("bus_info.field_service"), `${s.service_number} (${s.bus_type})`);
      addMeta(t("bus_info.field_departure"), s.departure_time);
      addMeta(t("bus_info.field_arrival"), s.arrival_time || "-");
      addMeta(t("bus_info.field_days"), s.operating_days);
      addMeta(
        t("bus_info.field_fare"),
        s.fare_inr !== null && s.fare_inr !== undefined
          ? `₹${Number(s.fare_inr).toFixed(0)}`
          : t("bus_info.fare_not_verified")
      );
      card.appendChild(meta);

      const prov = el("div", "result-provenance");
      prov.appendChild(el("span", null, `${t("bus_info.field_source")}: ${s.source}`));
      prov.appendChild(el("span", null, `${t("bus_info.field_updated")}: ${s.last_updated}`));
      card.appendChild(prov);

      mobileWrap.appendChild(card);
    });
    container.appendChild(mobileWrap);
  }

  // ---------------------------------------------------------------------------
  // Fares Renderer
  // ---------------------------------------------------------------------------
  function renderFares(fares) {
    const container = document.getElementById("fareResults");
    if (!container) return;
    lastFaresData = fares;
    container.replaceChildren();

    if (!fares || !fares.length) {
      renderState(container, t("bus_info.empty_fares"));
      return;
    }

    fares.forEach((f) => {
      const card = el("article", "result-card");
      const head = el("div", "result-card__head");
      head.appendChild(el("h3", "result-card__title", `${pickLocale(f, "route_name")} — ${f.bus_type}`));
      head.appendChild(createVerificationBadge(f.is_verified === 1));
      card.appendChild(head);

      const meta = el("div", "result-meta");
      const mFrom = el("div", "result-meta-item");
      mFrom.appendChild(el("strong", null, t("bus_info.label_from")));
      mFrom.appendChild(document.createTextNode(pickLocale(f, "origin_name")));
      meta.appendChild(mFrom);

      const mTo = el("div", "result-meta-item");
      mTo.appendChild(el("strong", null, t("bus_info.label_to")));
      mTo.appendChild(document.createTextNode(pickLocale(f, "destination_name")));
      meta.appendChild(mTo);

      const mFare = el("div", "result-meta-item");
      mFare.appendChild(el("strong", null, t("bus_info.field_fare")));
      if (f.fare_inr !== null && f.fare_inr !== undefined) {
        mFare.appendChild(document.createTextNode(`₹${Number(f.fare_inr).toFixed(0)}`));
        if (!f.fare_verified) {
          mFare.appendChild(document.createTextNode(" "));
          mFare.appendChild(el("span", "badge badge--demo", t("disclaimer.badge_demo")));
        }
      } else {
        mFare.appendChild(el("span", "badge badge--unverified-fare", t("bus_info.fare_not_verified")));
      }
      meta.appendChild(mFare);

      card.appendChild(meta);

      const note = pickLocale(f, "concession_note");
      if (note) {
        card.appendChild(el("p", null, note));
      }

      const prov = el("div", "result-provenance");
      prov.appendChild(el("span", null, `${t("bus_info.field_source")}: ${f.source}`));
      prov.appendChild(el("span", null, `${t("bus_info.field_updated")}: ${f.last_updated}`));
      card.appendChild(prov);

      container.appendChild(card);
    });
  }

  // ---------------------------------------------------------------------------
  // Bus Stops Renderer
  // ---------------------------------------------------------------------------
  function renderStops(stops) {
    const container = document.getElementById("stopResults");
    if (!container) return;
    lastStopsData = stops;
    container.replaceChildren();

    if (!stops || !stops.length) {
      renderState(container, t("bus_info.empty_stops"));
      return;
    }

    stops.forEach((st) => {
      const card = el("article", "result-card");
      const head = el("div", "result-card__head");
      head.appendChild(el("h3", "result-card__title", pickLocale(st, "name")));
      head.appendChild(createVerificationBadge(st.is_verified === 1));
      card.appendChild(head);

      const meta = el("div", "result-meta");
      const addMeta = (label, val) => {
        const item = el("div", "result-meta-item");
        item.appendChild(el("strong", null, label));
        item.appendChild(document.createTextNode(val || "-"));
        meta.appendChild(item);
      };
      addMeta(t("bus_info.field_district"), pickLocale(st, "district"));
      addMeta(t("bus_info.field_facilities"), pickLocale(st, "facilities"));
      addMeta(t("bus_info.field_travel_info"), pickLocale(st, "travel_info"));
      card.appendChild(meta);

      if (Array.isArray(st.routes) && st.routes.length) {
        const routesWrap = el("div", "result-meta-item");
        routesWrap.appendChild(el("strong", null, t("bus_info.field_serving_routes")));
        const routeNames = st.routes.map((r) => pickLocale(r, "route_name")).join(" • ");
        routesWrap.appendChild(document.createTextNode(routeNames));
        card.appendChild(routesWrap);
      }

      const prov = el("div", "result-provenance");
      prov.appendChild(el("span", null, `${t("bus_info.field_source")}: ${st.source}`));
      prov.appendChild(el("span", null, `${t("bus_info.field_updated")}: ${st.last_updated}`));
      card.appendChild(prov);

      container.appendChild(card);
    });
  }

  // ---------------------------------------------------------------------------
  // Search Form Handlers
  // ---------------------------------------------------------------------------
  async function loadAllRoutes() {
    const container = document.getElementById("routeResults");
    if (!container) return;
    renderState(container, t("bus_info.loading"));
    try {
      const data = await apiGet("/api/routes");
      renderRoutes(data.routes || []);
    } catch (err) {
      renderState(container, err.message || t("bus_info.error_fetch"), true);
    }
  }

  async function loadSchedules(params = {}) {
    const container = document.getElementById("scheduleResults");
    if (!container) return;
    renderState(container, t("bus_info.loading"));
    const qs = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v) qs.set(k, v);
    });
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    try {
      const data = await apiGet(`/api/schedules${suffix}`);
      renderSchedules(data.schedules || []);
    } catch (err) {
      renderState(container, err.message || t("bus_info.error_fetch"), true);
    }
  }

  async function loadFares(params = {}) {
    const container = document.getElementById("fareResults");
    if (!container) return;
    renderState(container, t("bus_info.loading"));
    const qs = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v) qs.set(k, v);
    });
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    try {
      const data = await apiGet(`/api/fares${suffix}`);
      renderFares(data.fares || []);
    } catch (err) {
      renderState(container, err.message || t("bus_info.error_fetch"), true);
    }
  }

  async function loadStops(q = "") {
    const container = document.getElementById("stopResults");
    if (!container) return;
    renderState(container, t("bus_info.loading"));
    const suffix = q ? `?q=${encodeURIComponent(q)}` : "";
    try {
      const data = await apiGet(`/api/stops${suffix}`);
      renderStops(data.stops || []);
    } catch (err) {
      renderState(container, err.message || t("bus_info.error_fetch"), true);
    }
  }

  function initBusInfoForms() {
    const routeForm = document.getElementById("routeSearchForm");
    if (routeForm) {
      const fromInput = document.getElementById("routeFrom");
      const toInput = document.getElementById("routeTo");
      const dateInput = document.getElementById("routeDate");
      const swapBtn = document.getElementById("swapRouteBtn");
      const resetBtn = document.getElementById("routeResetBtn");

      if (swapBtn && fromInput && toInput) {
        swapBtn.addEventListener("click", () => {
          const tmp = fromInput.value;
          fromInput.value = toInput.value;
          toInput.value = tmp;
        });
      }

      if (resetBtn) {
        resetBtn.addEventListener("click", () => {
          routeForm.reset();
          loadAllRoutes();
        });
      }

      routeForm.addEventListener("submit", async (evt) => {
        evt.preventDefault();
        const fromVal = (fromInput && fromInput.value.trim()) || "";
        const toVal = (toInput && toInput.value.trim()) || "";
        const dateVal = (dateInput && dateInput.value.trim()) || "";
        const container = document.getElementById("routeResults");

        if (!fromVal && !toVal) {
          renderState(container, t("bus_info.error_route_params"), true);
          return;
        }

        renderState(container, t("bus_info.loading"));
        const qs = new URLSearchParams();
        if (fromVal) qs.set("from", fromVal);
        if (toVal) qs.set("to", toVal);
        if (dateVal) qs.set("date", dateVal);

        try {
          const data = await apiGet(`/api/routes/search?${qs.toString()}`);
          renderRoutes(data.routes || []);
        } catch (err) {
          renderState(container, err.message || t("bus_info.error_fetch"), true);
        }
      });

      loadAllRoutes();
    }

    const schedForm = document.getElementById("scheduleSearchForm");
    if (schedForm) {
      document.getElementById("schedResetBtn")?.addEventListener("click", () => {
        schedForm.reset();
        loadSchedules();
      });
      schedForm.addEventListener("submit", (evt) => {
        evt.preventDefault();
        loadSchedules({
          from: document.getElementById("schedFrom")?.value.trim(),
          to: document.getElementById("schedTo")?.value.trim(),
          date: document.getElementById("schedDate")?.value.trim(),
          bus_type: document.getElementById("schedBusType")?.value.trim(),
        });
      });
      loadSchedules();
    }

    const fareForm = document.getElementById("fareSearchForm");
    if (fareForm) {
      document.getElementById("fareResetBtn")?.addEventListener("click", () => {
        fareForm.reset();
        loadFares();
      });
      fareForm.addEventListener("submit", (evt) => {
        evt.preventDefault();
        loadFares({
          from: document.getElementById("fareFrom")?.value.trim(),
          to: document.getElementById("fareTo")?.value.trim(),
          bus_type: document.getElementById("fareBusType")?.value.trim(),
        });
      });
      loadFares();
    }

    const stopForm = document.getElementById("stopSearchForm");
    if (stopForm) {
      document.getElementById("stopResetBtn")?.addEventListener("click", () => {
        stopForm.reset();
        loadStops();
      });
      stopForm.addEventListener("submit", (evt) => {
        evt.preventDefault();
        loadStops(document.getElementById("stopQueryInput")?.value.trim() || "");
      });
      loadStops();
    }
  }

  // ---------------------------------------------------------------------------
  // Dynamic Booking Steps, About Lists, Services Cards
  // ---------------------------------------------------------------------------
  function renderBookingSection() {
    const grid = document.getElementById("bookingStepsGrid");
    if (grid) {
      grid.replaceChildren();
      const steps = t("booking.steps");
      if (Array.isArray(steps)) {
        steps.forEach((step) => {
          const card = el("article", "card step-card");
          card.appendChild(el("span", "step-card__num", step.num));
          card.appendChild(el("h3", null, step.title));
          card.appendChild(el("p", null, step.desc));
          grid.appendChild(card);
        });
      }
    }

    const linkArea = document.getElementById("bookingLinkArea");
    if (linkArea) {
      linkArea.replaceChildren();
      const url = publicConfig && publicConfig.booking_url ? publicConfig.booking_url.trim() : "";
      if (url) {
        const anchor = el("a", "btn btn-secondary", t("booking.official_cta"));
        anchor.href = url;
        anchor.target = "_blank";
        anchor.rel = "noopener noreferrer";
        linkArea.appendChild(anchor);
      } else {
        linkArea.appendChild(el("p", "result-provenance", t("booking.no_url_notice")));
      }
    }
  }

  function renderAboutAndServicesPages() {
    const principlesList = document.getElementById("aboutPrinciplesList");
    if (principlesList) {
      principlesList.replaceChildren();
      const items = t("about_page.principles");
      if (Array.isArray(items)) {
        items.forEach((txt) => principlesList.appendChild(el("li", null, txt)));
      }
    }

    const limitationsList = document.getElementById("aboutLimitationsList");
    if (limitationsList) {
      limitationsList.replaceChildren();
      const items = t("about_page.limitations");
      if (Array.isArray(items)) {
        items.forEach((txt) => limitationsList.appendChild(el("li", null, txt)));
      }
    }

    const servicesGrid = document.getElementById("servicesCardsGrid");
    if (servicesGrid) {
      servicesGrid.replaceChildren();
      const cards = t("services_page.cards");
      if (Array.isArray(cards)) {
        cards.forEach((c) => {
          const card = el("article", "card step-card");
          card.appendChild(el("h3", null, c.title));
          card.appendChild(el("p", null, c.desc));
          servicesGrid.appendChild(card);
        });
      }
    }
  }

  // ---------------------------------------------------------------------------
  // Contact Form
  // ---------------------------------------------------------------------------
  function initContactForm() {
    const form = document.getElementById("contactForm");
    if (!form) return;

    const feedback = document.getElementById("contactFeedback");
    const submitBtn = document.getElementById("contactSubmitBtn");

    form.addEventListener("submit", async (evt) => {
      evt.preventDefault();
      if (feedback) {
        feedback.textContent = "";
        feedback.className = "form-feedback";
      }

      const name = document.getElementById("contactName")?.value.trim() || "";
      const email = document.getElementById("contactEmail")?.value.trim() || "";
      const subject = document.getElementById("contactSubject")?.value.trim() || "";
      const message = document.getElementById("contactMessage")?.value.trim() || "";

      if (!name || !email || !subject || !message || !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) {
        if (feedback) {
          feedback.textContent = t("contact.error_validation");
          feedback.classList.add("is-error");
        }
        return;
      }

      if (submitBtn) {
        submitBtn.disabled = true;
        submitBtn.textContent = t("contact.sending");
      }

      try {
        const res = await fetch(`${API_BASE}/api/contact`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ name, email, subject, message, language: lang() }),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
          const errMsg = (data.error && data.error.message) || t("contact.error_submit");
          throw new Error(errMsg);
        }

        form.reset();
        if (feedback) {
          feedback.textContent = t("contact.success");
          feedback.classList.add("is-success");
        }
        showToast(t("contact.success"));
      } catch (err) {
        if (feedback) {
          feedback.textContent = err.message || t("contact.error_submit");
          feedback.classList.add("is-error");
        }
        showToast(err.message || t("contact.error_submit"), true);
      } finally {
        if (submitBtn) {
          submitBtn.disabled = false;
          submitBtn.textContent = t("contact.btn_submit");
        }
      }
    });
  }

  // Re-render dynamic API-backed lists when language toggles
  window.addEventListener("tnstc:languagechange", () => {
    if (lastRoutesData) renderRoutes(lastRoutesData);
    if (lastSchedulesData) renderSchedules(lastSchedulesData);
    if (lastFaresData) renderFares(lastFaresData);
    if (lastStopsData) renderStops(lastStopsData);
    renderBookingSection();
    renderAboutAndServicesPages();
  });

  document.addEventListener("DOMContentLoaded", () => {
    initNavbar();
    initTabs();
    loadStartupMetadata();
    initBusInfoForms();
    initContactForm();
    renderBookingSection();
    renderAboutAndServicesPages();
  });
})();
