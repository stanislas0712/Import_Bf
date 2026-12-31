/* Tableau de bord de l'entreprise : dessine les chiffres préparés par
   apps/backoffice/graphiques.py. SVG fait main, sans bibliothèque ni service externe (CSP).
   Les textes viennent de la base : toujours textContent, jamais innerHTML. */
import { fmt, money, readJSON, ready } from "./format.js";

const NS = "http://www.w3.org/2000/svg";

function svg(tag, attrs = {}, parent) {
  const el = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  if (parent) parent.append(el);
  return el;
}

function html(tag, className, text, parent) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (text !== undefined && text !== null) el.textContent = text;
  if (parent) parent.append(el);
  return el;
}

// Graduations rondes : 0, 50 000, 100 000…
function scale(max, integers) {
  if (max <= 0) return { top: 4, ticks: [0, 1, 2, 3, 4] };
  const raw = max / 4;
  const power = 10 ** Math.floor(Math.log10(raw));
  let step = [1, 2, 2.5, 5, 10].map((m) => m * power).find((s) => s >= raw);
  if (integers) step = Math.max(1, Math.ceil(step));
  const ticks = [];
  for (let t = 0; ; t += step) {
    ticks.push(t);
    if (t >= max) return { top: t, ticks };
  }
}

const decimal = (n) => String(Math.round(n * 10) / 10).replace(".", ",");
function short(n) {
  if (n >= 1e6) return `${decimal(n / 1e6)} M`;
  if (n >= 1e3) return `${decimal(n / 1e3)} k`;
  return String(n);
}

// Une seule bulle pour tous les graphiques.
let tip;
function showTip(x, y, title, rows) {
  if (!tip) {
    tip = html("div", "tb-bulle", null, document.body);
    tip.setAttribute("role", "status");
  }
  tip.replaceChildren();
  html("span", "tb-bulle-titre", title, tip);
  for (const row of rows) {
    const line = html("span", "tb-bulle-ligne", null, tip);
    html("i", `tb-trait tb-c${row.color}`, null, line);
    html("b", "", row.text, line);
    html("span", "", row.label, line);
  }
  tip.hidden = false;
  const { width, height } = tip.getBoundingClientRect();
  tip.style.left = `${Math.max(8, Math.min(x - width / 2, document.documentElement.clientWidth - width - 8))}px`;
  tip.style.top = `${y - height - 12 < 8 ? y + 16 : y - height - 12}px`;
}
function hideTip() {
  if (tip) tip.hidden = true;
}

function empty(box, text = "Aucune donnée sur cette période.") {
  html("p", "tb-vide", text, box);
}

function table(box, titles, series, format) {
  const details = html("details", "tb-chiffres", null, box);
  html("summary", "", "Voir les chiffres", details);
  const wrap = html("div", "tb-table", null, details);
  wrap.tabIndex = 0;
  const t = html("table", "table", null, wrap);
  const head = html("tr", "", null, html("thead", "", null, t));
  html("th", "", "Période", head);
  for (const s of series) html("th", "num", s.label, head);
  const body = html("tbody", "", null, t);
  titles.forEach((title, i) => {
    const tr = html("tr", "", null, body);
    html("td", "", title, tr);
    for (const s of series) html("td", "num", format(s.values[i]), tr);
  });
}

/* Courbes ou colonnes dans le temps. Survol, doigt ou flèches du clavier : la bulle donne
   toutes les valeurs de la tranche visée. */
function timeChart(box, { labels, titles, series, format, columns = false, integers = false, name }) {
  const hidden = new Set();
  let index = null;
  if (series.length > 1) {
    const legend = html("div", "tb-legende", null, box);
    for (const s of series) {
      const b = html("button", "", null, legend);
      b.type = "button";
      b.setAttribute("aria-pressed", "true");
      html("i", `tb-trait tb-c${s.color}`, null, b);
      html("span", "", s.label, b);
      b.addEventListener("click", () => {
        if (hidden.has(s.code)) hidden.delete(s.code);
        else if (hidden.size < series.length - 1) hidden.add(s.code); // il en reste toujours une
        b.setAttribute("aria-pressed", String(!hidden.has(s.code)));
        draw();
      });
    }
  }
  const plot = html("div", "tb-trace", null, box);
  plot.tabIndex = 0;
  plot.setAttribute("role", "img");
  plot.setAttribute("aria-label", `${name}. Flèches gauche et droite pour lire chaque valeur.`);
  if (!series.some((s) => s.values.some(Boolean))) html("p", "tb-vide tb-vide-dessus", "Aucune donnée sur cette période.", plot);
  let place = () => {};

  function draw() {
    plot.querySelector("svg")?.remove();
    const W = plot.clientWidth;
    const H = plot.clientHeight;
    if (!W || !H) return;
    const shown = series.filter((s) => !hidden.has(s.code));
    const { top, ticks } = scale(Math.max(...shown.flatMap((s) => s.values)), integers);
    const pad = { l: 46, r: 12, t: 10, b: 24 };
    const w = W - pad.l - pad.r;
    const h = H - pad.t - pad.b;
    const n = labels.length;
    const band = w / n;
    const X = (i) => (columns || n === 1 ? pad.l + band * (i + 0.5) : pad.l + (w * i) / (n - 1));
    const Y = (v) => pad.t + h - (h * v) / top;
    const root = svg("svg", { width: W, height: H, "aria-hidden": "true" });
    for (const t of ticks) {
      svg("line", { x1: pad.l, x2: W - pad.r, y1: Y(t), y2: Y(t), class: t ? "tb-grille" : "tb-base" }, root);
      svg("text", { x: pad.l - 8, y: Y(t) + 4, "text-anchor": "end" }, root).textContent = short(t);
    }
    const every = Math.ceil(n / Math.max(2, Math.floor(w / 62)));
    for (let i = n - 1; i >= 0; i -= every) {
      const last = X(i) > W - pad.r - 24;
      svg("text", { x: last ? W - pad.r : X(i), y: H - 6, "text-anchor": last ? "end" : X(i) < pad.l + 24 ? "start" : "middle" }, root).textContent = labels[i];
    }
    const bars = [];
    const dots = [];
    const cross = columns ? null : svg("line", { y1: pad.t, y2: pad.t + h, class: "tb-viseur", visibility: "hidden" }, root);
    for (const s of shown) {
      if (columns) {
        const bw = Math.min(24, Math.max(2, band - 2));
        s.values.forEach((v, i) => {
          const y = Y(v);
          const r = Math.min(4, bw / 2, pad.t + h - y);
          const x = X(i) - bw / 2;
          bars[i] = svg("path", { class: `tb-barre tb-c${s.color}`, d: v ? `M${x},${pad.t + h}V${y + r}Q${x},${y} ${x + r},${y}H${x + bw - r}Q${x + bw},${y} ${x + bw},${y + r}V${pad.t + h}Z` : "" }, root);
        });
      } else {
        const line = s.values.map((v, i) => `${i ? "L" : "M"}${X(i)},${Y(v)}`).join("");
        svg("path", { d: `${line}L${X(n - 1)},${pad.t + h}L${X(0)},${pad.t + h}Z`, class: `tb-aire tb-c${s.color}` }, root);
        svg("path", { d: line, class: `tb-ligne tb-c${s.color}` }, root);
        dots.push([s, svg("circle", { r: 5, class: `tb-point tb-c${s.color}`, visibility: "hidden" }, root)]);
      }
    }
    plot.prepend(root);
    place = (i) => {
      index = i;
      bars.forEach((b, k) => b.classList.toggle("tb-pale", i !== null && k !== i));
      cross?.setAttribute("visibility", i === null ? "hidden" : "visible");
      for (const [, dot] of dots) dot.setAttribute("visibility", i === null ? "hidden" : "visible");
      if (i === null) return hideTip();
      cross?.setAttribute("x1", X(i));
      cross?.setAttribute("x2", X(i));
      for (const [s, dot] of dots) {
        dot.setAttribute("cx", X(i));
        dot.setAttribute("cy", Y(s.values[i]));
      }
      const r = plot.getBoundingClientRect();
      const high = Math.max(...shown.map((s) => s.values[i]));
      showTip(r.left + X(i), r.top + Y(high), titles[i], shown.map((s) => ({ color: s.color, label: s.label, text: format(s.values[i]) })));
    };
    plot.onpointermove = plot.onpointerdown = (e) => {
      const x = e.clientX - plot.getBoundingClientRect().left - pad.l;
      const i = Math.max(0, Math.min(n - 1, columns ? Math.floor(x / band) : Math.round((x * (n - 1)) / w)));
      if (i !== index || tip?.hidden) place(i);
    };
  }
  plot.addEventListener("pointerleave", () => place(null));
  plot.addEventListener("blur", () => place(null));
  plot.addEventListener("keydown", (e) => {
    const n = labels.length;
    const moves = { ArrowLeft: (index ?? n) - 1, ArrowRight: (index ?? -1) + 1, Home: 0, End: n - 1 };
    if (e.key === "Escape") return place(null);
    if (!(e.key in moves)) return;
    e.preventDefault();
    place(Math.max(0, Math.min(n - 1, moves[e.key])));
  });
  const observer = new ResizeObserver(() => { index = null; hideTip(); draw(); });
  observer.observe(plot);
  table(box, titles, series, format);
  return () => observer.disconnect();
}

// Barres horizontales : nom et valeur toujours écrits, lien si la liste filtrée existe.
function rows(box, items, color, none) {
  const max = Math.max(0, ...items.map((i) => i.value));
  if (!max) return empty(box, none);
  const total = items.reduce((sum, i) => sum + i.value, 0);
  const list = html("ul", "tb-rangs", null, box);
  for (const item of items) {
    const li = html("li", "", null, list);
    const line = html(item.url ? "a" : "div", "tb-rang", null, li);
    if (item.url) line.href = item.url;
    html("span", "tb-rang-nom", item.label, line);
    html("b", "", item.text, line);
    const bar = html("span", "tb-jauge", null, line);
    const fill = html("i", `tb-c${color}`, null, bar);
    fill.style.width = `${(item.value * 100) / max}%`;
    line.addEventListener("pointermove", (e) => showTip(e.clientX, e.clientY, item.label, [{ color, text: item.text, label: `${Math.round((item.value * 100) / total)} % du total affiché` }]));
    line.addEventListener("pointerleave", hideTip);
  }
}

function sparkline(box, values, color) {
  box.replaceChildren();
  if (values.length < 2 || !values.some(Boolean)) return;
  const max = Math.max(0, ...values);
  const min = Math.min(0, ...values); // une marge peut être négative
  const root = svg("svg", { viewBox: "0 0 100 32", preserveAspectRatio: "none", "aria-hidden": "true" }, box);
  const d = values.map((v, i) => `${i ? "L" : "M"}${(i * 100) / (values.length - 1)},${30 - (28 * (v - min)) / (max - min)}`).join("");
  svg("path", { d: `${d}L100,32L0,32Z`, class: `tb-aire tb-c${color}` }, root);
  svg("path", { d, class: `tb-ligne tb-c${color}` }, root);
}

function start(page) {
  let cleanups = [];
  let topBy = "amount";

  function render(data) {
    cleanups.forEach((stop) => stop());
    cleanups = [];
    hideTip();
    const box = (name) => {
      const el = page.querySelector(`[data-graphique="${name}"]`);
      el?.replaceChildren();
      return el;
    };
    for (const kpi of data.kpis) {
      const tile = page.querySelector(`[data-kpi="${kpi.code}"]`);
      if (!tile) continue;
      tile.querySelector(".tb-valeur").textContent = kpi.text;
      const change = tile.querySelector(".tb-ecart");
      change.textContent = kpi.change;
      change.className = `tb-ecart tb-${kpi.tone}`;
      change.hidden = !kpi.change;
      tile.querySelector(".tb-avant").textContent = kpi.before;
      tile.querySelector(".tb-note").textContent = kpi.hint;
      sparkline(tile.querySelector(".tb-mini"), kpi.series, kpi.color);
    }
    page.querySelectorAll("[data-unite]").forEach((el) => { el.textContent = data.unit; });
    page.querySelectorAll("[data-periode-nom]").forEach((el) => { el.textContent = data.period_label; });

    const common = { labels: data.labels, titles: data.titles };
    const flows = box("flows");
    if (flows && data.flows) cleanups.push(timeChart(flows, { ...common, series: data.flows, format: money, name: `Argent encaissé et dépensé ${data.unit}` }));
    const orders = box("orders");
    if (orders && data.orders) cleanups.push(timeChart(orders, { ...common, series: [{ code: "orders", label: "Commandes", color: 1, values: data.orders }], format: fmt, columns: true, integers: true, name: `Commandes ${data.unit}` }));
    const stages = box("stages");
    if (stages && data.stages) rows(stages, data.stages, 1, "Aucune commande pour l’instant.");
    const operators = box("operators");
    if (operators && data.operators) rows(operators, data.operators, 1, "Aucun paiement Mobile Money sur cette période.");
    const kinds = box("expense_kinds");
    if (kinds && data.expense_kinds) rows(kinds, data.expense_kinds, 2, "Aucune dépense sur cette période.");

    const best = box("top");
    if (best && data.top) {
      const area = html("div", "", null, best);
      const drawTop = () => {
        area.replaceChildren();
        rows(area, data.top[topBy], 1, "Aucune vente payée sur cette période.");
      };
      if (!data.top.amount.length) topBy = "quantity";
      else {
        const choice = html("div", "tb-choix tb-choix-petit");
        choice.setAttribute("role", "group");
        choice.setAttribute("aria-label", "Classer les ventes");
        for (const [key, label] of [["amount", "En FCFA"], ["quantity", "En quantité"]]) {
          const b = html("button", "", label, choice);
          b.type = "button";
          b.setAttribute("aria-pressed", String(topBy === key));
          b.addEventListener("click", () => {
            topBy = key;
            choice.querySelectorAll("button").forEach((o) => o.setAttribute("aria-pressed", String(o === b)));
            drawTop();
          });
        }
        best.prepend(choice);
      }
      drawTop();
    }
  }

  // Changement de période sans recharger la page ; en cas d'échec, le lien ordinaire prend le relais.
  const links = [...page.querySelectorAll("[data-periode]")];
  let request = 0;
  links.forEach((link) => link.addEventListener("click", async (e) => {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.button) return;
    e.preventDefault();
    const mine = ++request;
    page.setAttribute("aria-busy", "true");
    try {
      const response = await fetch(`${link.href}&format=json`, { headers: { Accept: "application/json" } });
      if (!response.ok || !response.headers.get("content-type")?.includes("json")) throw new Error(response.status);
      const data = await response.json();
      if (mine !== request) return;
      render(data);
      links.forEach((l) => (l === link ? l.setAttribute("aria-current", "true") : l.removeAttribute("aria-current")));
      history.replaceState(null, "", link.href);
    } catch {
      if (mine === request) location.assign(link.href);
    } finally {
      if (mine === request) page.removeAttribute("aria-busy");
    }
  }));
  window.addEventListener("scroll", hideTip, { passive: true });

  render(readJSON("tableau-donnees"));
}

ready(() => {
  const page = document.querySelector("[data-tableau]");
  if (page) start(page);
});
