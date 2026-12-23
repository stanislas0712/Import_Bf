/* Fiche produit (galerie : voir photos.js) : quantité, palier actif et total. */
import { money, readJSON, ready } from "./format.js";

ready(() => {
  const cfg = readJSON("pricing");
  if (!cfg) return;
  const qty = document.getElementById("qty");
  // Prix unitaires calculés par le serveur (même code que le panier) : [[quantité min, prix], …]
  // par variante. Le navigateur choisit seulement le palier atteint, sans refaire le calcul.
  function steps() {
    const v = document.querySelector("input[name=variant]:checked");
    return (v && cfg.steps[v.value]) || cfg.steps[""];
  }
  function update() {
    const q = Math.max(cfg.moq, parseInt(qty.value, 10) || cfg.moq);
    let unit = null;
    steps().forEach((s) => { if (q >= s[0]) unit = s[1]; });
    if (unit === null) return;
    document.getElementById("total").textContent = money(unit * q);
    document.getElementById("unit").textContent = "(" + money(unit) + " × " + q + ")";
    let active = null;
    document.querySelectorAll(".tier").forEach((t) => {
      const min = parseInt(t.dataset.min, 10);
      // La grille suit la variante choisie, qui peut avoir son propre prix.
      steps().forEach((s) => { if (min >= s[0]) t.querySelector(".price").textContent = money(s[1]); });
      if (q >= min) active = t;
      t.classList.remove("active");
    });
    if (active) active.classList.add("active");
  }
  document.querySelectorAll("[data-step]").forEach((b) => {
    b.addEventListener("click", () => {
      qty.value = Math.max(cfg.moq, (parseInt(qty.value, 10) || cfg.moq) + parseInt(b.dataset.step, 10));
      update();
    });
  });
  qty.addEventListener("input", update);
  document.querySelectorAll("input[name=variant]").forEach((r) => r.addEventListener("change", update));
  update();
});
