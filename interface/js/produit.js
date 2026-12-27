/* Fiche produit (galerie : voir photos.js) : quantité, palier actif, palier suivant et total.
   L'acompte et le solde sont recalculés par le serveur (htmx, voir _acompte.html). */
import { money, readJSON, ready } from "./format.js";

// Relance une petite animation CSS (la classe est retirée puis remise).
function bump(el) {
  if (!el) return;
  el.classList.remove("bump");
  void el.offsetWidth;
  el.classList.add("bump");
}

ready(() => {
  const cfg = readJSON("pricing");
  if (!cfg) return;
  const qty = document.getElementById("qty");
  const total = document.getElementById("total");
  const next = document.getElementById("tier-next");
  let lastUnit = null;
  let lastTier = null;
  // Prix unitaires calculés par le serveur (même code que le panier) : [[quantité min, prix], …]
  // par variante. Le navigateur choisit seulement le palier atteint, sans refaire le calcul.
  function steps() {
    const v = document.querySelector("input[name=variant]:checked");
    return (v && cfg.steps[v.value]) || cfg.steps[""];
  }
  function setQty(value) {
    qty.value = Math.max(cfg.moq, value);
    update();
    // Pour htmx (acompte) : même événement qu'une saisie au clavier.
    qty.dispatchEvent(new Event("input", { bubbles: true }));
  }
  // RG-DEV-01 / 02 : variante confirmée récemment → « Commander », sinon « Demander un devis ».
  function availability() {
    const buy = document.getElementById("buy-now");
    if (!buy || !cfg.available) return;
    const v = document.querySelector("input[name=variant]:checked");
    const ok = cfg.available[v ? v.value : ""];
    buy.textContent = ok ? "Commander maintenant" : "Demander un devis";
    const help = document.getElementById("devis-aide");
    if (help) help.hidden = !!ok;
  }
  function update() {
    availability();
    const q = Math.max(cfg.moq, parseInt(qty.value, 10) || cfg.moq);
    const list = steps();
    let unit = null;
    list.forEach((s) => { if (q >= s[0]) unit = s[1]; });
    if (unit === null) return;
    total.textContent = money(unit * q);
    document.getElementById("unit").textContent = "(" + money(unit) + " × " + q + ")";
    let active = null;
    document.querySelectorAll(".tier").forEach((t) => {
      const min = parseInt(t.dataset.min, 10);
      // La grille suit la variante choisie, qui peut avoir son propre prix.
      list.forEach((s) => { if (min >= s[0]) t.querySelector(".price").textContent = money(s[1]); });
      if (q >= min) active = t;
      t.classList.remove("active");
      t.removeAttribute("aria-current");
    });
    if (active) {
      active.classList.add("active");
      active.setAttribute("aria-current", "true");
      if (lastTier && active !== lastTier) bump(active);
    }
    lastTier = active;
    if (lastUnit !== null && lastUnit !== unit * q) bump(total);
    lastUnit = unit * q;

    // Palier suivant : combien de pièces en plus, et pour quel prix unitaire.
    if (next) {
      const upcoming = list.find((s) => s[0] > q && s[1] < unit);
      next.textContent = "";
      next.hidden = !upcoming;
      if (upcoming) {
        const missing = upcoming[0] - q;
        next.append(`Encore ${missing} pièce${missing > 1 ? "s" : ""} pour payer ${money(upcoming[1])} l’unité. `);
        const go = document.createElement("button");
        go.type = "button";
        go.className = "link-btn";
        go.textContent = `Passer à ${upcoming[0]} pièces`;
        go.addEventListener("click", () => setQty(upcoming[0]));
        next.append(go);
      }
    }
  }
  document.querySelectorAll("[data-step]").forEach((b) => {
    b.addEventListener("click", () => setQty((parseInt(qty.value, 10) || cfg.moq) + parseInt(b.dataset.step, 10)));
  });
  qty.addEventListener("input", update);
  document.querySelectorAll("input[name=variant]").forEach((r) => r.addEventListener("change", update));
  update();
});
