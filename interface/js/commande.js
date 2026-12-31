/* Validation de commande : récapitulatif selon le mode de remise et la zone (RG-PRX-07). */
import { money, readJSON, ready } from "./format.js";

ready(() => {
  const all = readJSON("amounts");
  if (!all) return;
  const addr = document.getElementById("addr");
  const zone = document.querySelector("[data-zone]");
  const address = document.querySelector("[data-address]");
  function refresh() {
    const method = document.querySelector("[data-delivery]:checked");
    const home = Boolean(addr && method && method.value === "home");
    if (addr) {
      addr.toggleAttribute("data-closed", !home);
      // Obligatoires seulement s'ils sont affichés : le navigateur montre alors le champ oublié.
      zone.required = home;
      address.required = home;
    }
    // Zone pas encore choisie : ni frais ni total, plutôt qu'un montant faux.
    const a = all[home ? "zone:" + zone.value : "pickup"];
    document.querySelectorAll("[data-fee]").forEach((el) => {
      el.textContent = !a ? "Choisissez la zone" : a.fee ? money(a.fee) : home ? "Gratuit" : "Gratuit (retrait)";
    });
    document.querySelectorAll("[data-total]").forEach((el) => {
      el.textContent = a ? money(a[el.dataset.total]) : "—";
    });
  }
  document.querySelectorAll("[data-delivery]").forEach((r) => r.addEventListener("change", refresh));
  if (zone) zone.addEventListener("change", refresh);
  refresh(); // retour arrière : le navigateur restaure les choix sans déclencher « change »
  window.addEventListener("pageshow", refresh);
});
