/* Validation de commande : récapitulatif selon le mode de remise et la zone (RG-PRX-07). */
import { money, readJSON, ready } from "./format.js";

ready(() => {
  const all = readJSON("amounts");
  if (!all) return;
  const zone = document.querySelector("[data-zone]");
  function refresh() {
    const method = document.querySelector("[data-delivery]:checked");
    const home = method && method.value === "home";
    document.getElementById("addr").hidden = !home;
    // Panier entièrement à confirmer (devis) : pas de montant à payer affiché.
    const fee = document.getElementById("s-fee");
    const a = all[home && zone ? "zone:" + zone.value : "pickup"];
    if (!fee || !a) return;
    fee.textContent = a.fee ? money(a.fee) : "Gratuit (retrait)";
    document.getElementById("s-total").textContent = money(a.total);
    document.getElementById("s-pay").textContent = money(a.total);
  }
  document.querySelectorAll("[data-delivery]").forEach((r) => r.addEventListener("change", refresh));
  if (zone) zone.addEventListener("change", refresh);
});
