/* Dashboardkaart van Stroomvoorspeller. Geen build-stap, geen externe pakketten.
 * Vindt de sensoren van de integratie zelf; de enige instelling is `days` (3 t/m 7). */

const HOUR = 3600000;
const BACK = 2; // uren terug, zodat je ziet waar je vandaan komt
const DEFAULT_DAYS = 4;
const TZ = "Europe/Amsterdam"; // de prijzen gelden per Nederlandse dag

const COLORS = {
  negative: "#7048e8",
  very_cheap: "#0f9d58",
  cheap: "#5cb85c",
  normal: "#e0a100",
  pricey: "#ee7b1c",
  very_pricey: "#dc3545",
};
const NO_LEVEL = "#8a94a3";

const TEXT = {
  nl: {
    title: "Stroomprijs", now: "Nu", fixed: "Vaste prijs", forecast: "Voorspelling",
    range: "waarschijnlijk", days: "Aantal dagen", low: "laagste", high: "hoogste",
    missing: "Geen prijzen gevonden. Staat de integratie Stroomvoorspeller aan, en zijn de sensoren Prijs nu en Prijsverwachting ingeschakeld?",
    description: "Stroomprijs van nu tot 7 dagen vooruit: vaste prijzen en voorspelling.",
    levels: { negative: "Negatief", very_cheap: "Heel goedkoop", cheap: "Goedkoop", normal: "Normaal", pricey: "Duur", very_pricey: "Heel duur" },
  },
  en: {
    title: "Electricity price", now: "Now", fixed: "Fixed price", forecast: "Forecast",
    range: "likely", days: "Number of days", low: "lowest", high: "highest",
    missing: "No prices found. Is the Stroomvoorspeller integration running, and are the Price now and Price forecast sensors enabled?",
    description: "Electricity price up to 7 days ahead: fixed prices and forecast.",
    levels: { negative: "Negative", very_cheap: "Very cheap", cheap: "Cheap", normal: "Normal", pricey: "Pricey", very_pricey: "Very pricey" },
  },
};

const language = (hass) => hass?.locale?.language || hass?.language || navigator.language || "nl";
const text = (hass) => (language(hass).startsWith("nl") ? TEXT.nl : TEXT.en);
const clampDays = (value) => Math.min(7, Math.max(3, Math.round(Number(value)) || DEFAULT_DAYS));
const escape = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

/** Sensor van de integratie, los van taal of een eigen entiteitsnaam. */
function findState(hass, key) {
  for (const entry of Object.values(hass.entities || {})) {
    if (entry.platform === "stroomvoorspeller" && entry.translation_key === key && hass.states[entry.entity_id]) {
      return hass.states[entry.entity_id];
    }
  }
  return undefined;
}

/** Vaste prijzen en voorspelling als één reeks uren, van 2 uur terug tot `days` dagen vooruit. */
function collect(price, forecast, days, now) {
  const current = Math.floor(now / HOUR) * HOUR;
  const from = current - BACK * HOUR;
  const until = current + days * 24 * HOUR;
  const byTime = new Map();
  const add = (list, isForecast) => {
    for (const h of Array.isArray(list) ? list : []) {
      const t = Date.parse(h.start);
      if (!Number.isFinite(t) || !Number.isFinite(h.all_in) || t < from || t >= until || byTime.has(t)) continue;
      byTime.set(t, { t, price: h.all_in, level: h.level, forecast: isForecast, low: h.all_in_low, high: h.all_in_high });
    }
  };
  add(price?.attributes.today, false);
  add(price?.attributes.tomorrow, false);
  add(forecast?.attributes.hours, true);
  return [...byTime.values()].sort((a, b) => a.t - b.t);
}

/** Ronde stappen op de prijs-as. */
function axis(min, max) {
  const step = [0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1].find((s) => (max - min) / s <= 5) || 2;
  const lo = Math.floor(min / step + 1e-9) * step;
  const hi = Math.max(lo + step, Math.ceil(max / step - 1e-9) * step);
  const ticks = [];
  for (let i = 0; lo + i * step <= hi + 1e-9; i++) ticks.push(lo + i * step);
  return { lo, hi, ticks };
}

class StroomvoorspellerCard extends HTMLElement {
  static getStubConfig() {
    return { days: DEFAULT_DAYS };
  }

  static getConfigElement() {
    return document.createElement("stroomvoorspeller-card-editor");
  }

  setConfig(config) {
    if (config.days !== undefined && !(Number(config.days) >= 3 && Number(config.days) <= 7)) {
      throw new Error("days: 3 - 7");
    }
    this._days = clampDays(config.days);
    this._update(true);
  }

  set hass(hass) {
    this._hass = hass;
    this._update(false);
  }

  getCardSize() {
    return 6;
  }

  getGridOptions() {
    return { columns: 12, rows: 6, min_columns: 6, min_rows: 5 };
  }

  connectedCallback() {
    if (!this.shadowRoot) this._build();
    this._observer = new ResizeObserver(() => this._draw());
    this._observer.observe(this._chart);
    // De nu-lijn schuift ook als er geen sensor verandert.
    this._timer = setInterval(() => this._update(true), 60000);
    this._update(true);
  }

  disconnectedCallback() {
    this._observer?.disconnect();
    clearInterval(this._timer);
  }

  _build() {
    this.attachShadow({ mode: "open" }).innerHTML = `
      <style>
        :host { display: block; height: 100%; }
        ha-card { height: 100%; box-sizing: border-box; display: flex; flex-direction: column; padding: 16px; overflow: hidden; }
        .head { display: flex; flex-wrap: wrap; align-items: baseline; justify-content: space-between; gap: 2px 12px; }
        .title { font-size: 16px; font-weight: 500; color: var(--primary-text-color); }
        .price { font-size: 20px; font-weight: 500; color: var(--primary-text-color); font-variant-numeric: tabular-nums; }
        .price small { font-size: 13px; font-weight: 400; color: var(--secondary-text-color); }
        .dot { display: inline-block; width: 10px; height: 10px; border-radius: 50%; margin: 0 4px 0 8px; }
        .detail { min-height: 18px; margin-top: 4px; font-size: 13px; line-height: 18px; color: var(--secondary-text-color); font-variant-numeric: tabular-nums; }
        .chart { position: relative; flex: 1 1 0; min-height: 190px; margin-top: 4px; }
        svg { position: absolute; inset: 0; width: 100%; height: 100%; touch-action: pan-y; outline: none; border-radius: 4px; }
        svg:focus-visible { box-shadow: 0 0 0 2px var(--primary-color); }
        text { font-size: 11px; fill: var(--secondary-text-color); font-family: inherit; }
        text.extreme { font-weight: 600; fill: var(--primary-text-color); paint-order: stroke; stroke: var(--ha-card-background, var(--card-background-color, #fff)); stroke-width: 3px; }
        .grid { stroke: var(--divider-color, #ddd); }
        .now { stroke: var(--primary-text-color); stroke-width: 1.5; }
        .key { display: inline-block; width: 18px; border-top: 2px solid var(--secondary-text-color); vertical-align: middle; margin-right: 5px; }
        .key.dash { border-top-style: dashed; margin-left: 14px; }
        .empty { margin: auto; color: var(--secondary-text-color); text-align: center; }
        [hidden] { display: none !important; }
      </style>
      <ha-card>
        <div class="head"><span class="title"></span><span class="price"></span></div>
        <div class="detail"></div>
        <div class="chart"><svg tabindex="0" role="img"></svg></div>
        <div class="empty" hidden></div>
      </ha-card>`;
    const $ = (s) => this.shadowRoot.querySelector(s);
    this._title = $(".title");
    this._price = $(".price");
    this._detail = $(".detail");
    this._chart = $(".chart");
    this._svg = $("svg");
    this._empty = $(".empty");
    const point = (e) => {
      if (!this._scale) return;
      const x = e.clientX - this._svg.getBoundingClientRect().left;
      const t = this._scale.time(x);
      this._select(this._hours.findIndex((h) => t >= h.t && t < h.t + HOUR));
    };
    this._svg.addEventListener("pointermove", point);
    this._svg.addEventListener("pointerdown", point);
    this._svg.addEventListener("pointerleave", (e) => e.pointerType === "mouse" && this._select(-1));
    this._svg.addEventListener("blur", () => this._select(-1));
    this._svg.addEventListener("keydown", (e) => {
      const step = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
      if (!step || !this._hours?.length) return;
      e.preventDefault();
      const start = this._selected >= 0 ? this._selected + step : this._hours.findIndex((h) => h.t + HOUR > Date.now());
      this._select(Math.min(this._hours.length - 1, Math.max(0, start)));
    });
  }

  _update(force) {
    if (!this._hass || !this.shadowRoot || !this._days) return;
    const price = findState(this._hass, "price");
    const forecast = findState(this._hass, "forecast");
    const look = `${language(this._hass)}`;
    // Home Assistant roept dit bij elke verandering in huis aan; alleen tekenen als er iets voor ons is.
    if (!force && price === this._lastPrice && forecast === this._lastForecast && look === this._look) return;
    this._lastPrice = price;
    this._lastForecast = forecast;
    this._look = look;

    const t = text(this._hass);
    const selected = this._hours?.[this._selected]?.t;
    this._hours = collect(price, forecast, this._days, Date.now());
    this._selected = this._hours.findIndex((h) => h.t === selected);
    const empty = !this._hours.length;
    this._empty.hidden = !empty;
    this._chart.hidden = this._detail.hidden = empty;
    this._empty.textContent = t.missing;
    this._title.textContent = t.title;

    const value = Number(price?.state);
    const level = price?.attributes.level;
    this._price.innerHTML = price && Number.isFinite(value) && price.state !== ""
      ? `${this._euro(value)} <small>/kWh${t.levels[level] ? `<span class="dot" style="background:${COLORS[level]}"></span>${t.levels[level]}` : ""}</small>`
      : "";
    this._draw();
  }

  _euro(value) {
    return escape(new Intl.NumberFormat(language(this._hass), { style: "currency", currency: "EUR" }).format(value));
  }

  _date(t, options) {
    return new Intl.DateTimeFormat(language(this._hass), { timeZone: TZ, ...options }).format(t);
  }

  _draw() {
    if (!this._hours?.length || !this._hass) return;
    const width = this._chart.clientWidth;
    const height = this._chart.clientHeight;
    if (!width || !height) return;
    const hours = this._hours;
    const t = text(this._hass);

    const left = 42, right = 6, top = 22, bottom = 20;
    const first = hours[0].t;
    const last = hours[hours.length - 1].t + HOUR;
    const { lo, hi, ticks } = axis(
      Math.min(...hours.map((h) => (h.forecast ? h.low ?? h.price : h.price))),
      Math.max(...hours.map((h) => (h.forecast ? h.high ?? h.price : h.price))),
    );
    const x = (time) => left + ((time - first) / (last - first)) * (width - left - right);
    const y = (p) => top + ((hi - p) / (hi - lo)) * (height - top - bottom);
    this._scale = { x, y, time: (px) => first + ((px - left) / (width - left - right)) * (last - first), top, floor: height - bottom };
    const n = (v) => v.toFixed(1);
    const floor = height - bottom;

    // Eén verloop met harde overgangen kleurt lijn en vlak per uur.
    let stops = "";
    let previous;
    for (const h of hours) {
      const color = COLORS[h.level] || NO_LEVEL;
      if (color === previous) continue;
      const at = ((h.t - first) / (last - first)).toFixed(5);
      stops += (previous ? `<stop offset="${at}" stop-color="${previous}"/>` : "") + `<stop offset="${at}" stop-color="${color}"/>`;
      previous = color;
    }

    // Aaneengesloten stukken, zodat een gat in de data ook een gat in de lijn is.
    const runs = [];
    for (const h of hours) {
      const run = runs[runs.length - 1];
      const prev = run?.[run.length - 1];
      if (prev && prev.forecast === h.forecast && prev.t + HOUR === h.t) run.push(h);
      else runs.push([h]);
    }
    const steps = (run, value) => run.map((h) => `${n(x(h.t))},${n(y(value(h)))} ${n(x(h.t + HOUR))},${n(y(value(h)))}`);
    let lines = "", areas = "", bands = "";
    runs.forEach((run, i) => {
      const before = runs[i - 1]?.[runs[i - 1].length - 1];
      const joint = before && before.t + HOUR === run[0].t ? `${n(x(run[0].t))},${n(y(before.price))} ` : "";
      const points = steps(run, (h) => h.price).join(" ");
      const isForecast = run[0].forecast;
      areas += `<polygon points="${n(x(run[0].t))},${floor} ${points} ${n(x(run[run.length - 1].t + HOUR))},${floor}" fill="url(#level)" opacity="${isForecast ? 0.08 : 0.2}"/>`;
      lines += `<polyline points="${joint}${points}" fill="none" stroke="url(#level)" stroke-width="${isForecast ? 1.75 : 2.5}" stroke-linejoin="round"${isForecast ? ' stroke-dasharray="4 2.5"' : ""}/>`;
      if (isForecast) {
        const lower = [...run].reverse().map((h) => `${n(x(h.t + HOUR))},${n(y(h.low ?? h.price))} ${n(x(h.t))},${n(y(h.low ?? h.price))}`);
        bands += `<polygon points="${steps(run, (h) => h.high ?? h.price).join(" ")} ${lower.join(" ")}" fill="${NO_LEVEL}" opacity="0.16"/>`;
      }
    });

    const grid = ticks.map((p) => `<line class="grid" x1="${left}" x2="${width - right}" y1="${n(y(p))}" y2="${n(y(p))}"/><text x="${left - 6}" y="${n(y(p) + 4)}" text-anchor="end">${this._euro(p)}</text>`).join("");

    // Per Nederlandse dag: scheidslijn, naam, laagste en hoogste prijs.
    const byDay = new Map();
    for (const h of hours) {
      const key = this._date(h.t, { year: "numeric", month: "2-digit", day: "2-digit" });
      if (!byDay.has(key)) byDay.set(key, []);
      byDay.get(key).push(h);
    }
    let dayMarks = "", extremes = "";
    const summary = [];
    for (const list of byDay.values()) {
      const a = x(list[0].t);
      const b = x(list[list.length - 1].t + HOUR);
      const long = this._date(list[0].t, { weekday: "short", day: "numeric" });
      const label = b - a >= 46 ? long : b - a >= 22 ? this._date(list[0].t, { weekday: "short" }) : "";
      if (list[0].t !== first) dayMarks += `<line class="grid" x1="${n(a)}" x2="${n(a)}" y1="${top}" y2="${height}"/>`;
      dayMarks += `<text x="${n((a + b) / 2)}" y="${height - 5}" text-anchor="middle">${escape(label)}</text>`;
      const low = list.reduce((m, h) => (h.price < m.price ? h : m));
      const high = list.reduce((m, h) => (h.price > m.price ? h : m));
      summary.push(`${long}: ${t.low} ${this._euro(low.price)}, ${t.high} ${this._euro(high.price)}`);
      if (list.length >= 8 && b - a >= 70) {
        const place = (h) => n(Math.min(width - right - 18, Math.max(left + 18, x(h.t + HOUR / 2))));
        extremes += `<text class="extreme" x="${place(high)}" y="${n(y(high.price) - 7)}" text-anchor="middle">${this._euro(high.price)}</text>`;
        if (low.price < high.price) extremes += `<text class="extreme" x="${place(low)}" y="${n(Math.min(floor - 3, y(low.price) + 15))}" text-anchor="middle">${this._euro(low.price)}</text>`;
      }
    }

    const now = Date.now();
    const nowLine = now >= first && now < last
      ? `<line class="now" x1="${n(x(now))}" x2="${n(x(now))}" y1="${top - 4}" y2="${floor}"/><text x="${n(Math.max(left + 8, x(now)))}" y="${top - 9}" text-anchor="middle">${t.now}</text>`
      : "";
    this._svg.setAttribute("aria-label", `${t.title}. ${summary.join(". ")}`);
    this._svg.innerHTML = `
      <defs><linearGradient id="level" gradientUnits="userSpaceOnUse" x1="${left}" x2="${width - right}" y1="0" y2="0">${stops}</linearGradient></defs>
      ${grid}${dayMarks}${bands}${areas}${lines}${nowLine}${extremes}
      <g class="cursor"></g>`;
    this._select(this._selected ?? -1);
  }

  /** Laat het gekozen uur zien; -1 is niets gekozen, dan staat de legenda er. */
  _select(index) {
    this._selected = index;
    const cursor = this._svg.querySelector(".cursor");
    const h = this._hours[index];
    if (!cursor || !this._scale) return;
    const t = text(this._hass);
    if (!h) {
      cursor.innerHTML = "";
      this._detail.innerHTML = `<span class="key"></span>${t.fixed}<span class="key dash"></span>${t.forecast}`;
      return;
    }
    const { x, y, top, floor } = this._scale;
    const middle = x(h.t + HOUR / 2).toFixed(1);
    cursor.innerHTML = `<line class="now" stroke-dasharray="2 2" x1="${middle}" x2="${middle}" y1="${top}" y2="${floor}"/><circle cx="${middle}" cy="${y(h.price).toFixed(1)}" r="4.5" fill="${COLORS[h.level] || NO_LEVEL}" stroke="var(--card-background-color, #fff)" stroke-width="2"/>`;
    const clock = { hour: "2-digit", minute: "2-digit" };
    const when = `${this._date(h.t, { weekday: "short", day: "numeric", month: "short" })} ${this._date(h.t, clock)}-${this._date(h.t + HOUR, clock)}`;
    const range = h.forecast && Number.isFinite(h.low) && Number.isFinite(h.high) ? ` (${t.range} ${this._euro(h.low)} - ${this._euro(h.high)})` : "";
    this._detail.innerHTML = `${escape(when)}: <b>${this._euro(h.price)}</b> ${h.forecast ? t.forecast.toLowerCase() + range : t.fixed.toLowerCase()}`;
  }
}

class StroomvoorspellerCardEditor extends HTMLElement {
  setConfig(config) {
    this._config = config;
    this._render();
  }

  set hass(hass) {
    this._hass = hass;
    this._render();
  }

  _render() {
    if (!this._hass || !this._config) return;
    if (!this._form) {
      this._form = document.createElement("ha-form");
      this._form.schema = [{ name: "days", selector: { number: { min: 3, max: 7, step: 1, mode: "slider" } } }];
      this._form.computeLabel = () => text(this._hass).days;
      this._form.addEventListener("value-changed", (e) => {
        e.stopPropagation();
        const config = { ...this._config, days: clampDays(e.detail.value.days) };
        this.dispatchEvent(new CustomEvent("config-changed", { detail: { config }, bubbles: true, composed: true }));
      });
      this.append(this._form);
    }
    this._form.hass = this._hass;
    this._form.data = { days: clampDays(this._config.days) };
  }
}

if (!customElements.get("stroomvoorspeller-card")) {
  customElements.define("stroomvoorspeller-card", StroomvoorspellerCard);
  customElements.define("stroomvoorspeller-card-editor", StroomvoorspellerCardEditor);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: "stroomvoorspeller-card",
    name: "Stroomvoorspeller",
    description: (navigator.language.startsWith("nl") ? TEXT.nl : TEXT.en).description,
    preview: true,
    documentationURL: "https://github.com/Mr-MIle/stroomvoorspeller-ha#dashboardkaart",
  });
}
