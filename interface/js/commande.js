/* Validation de commande : récapitulatif selon le mode de remise. */
import { money, readJSON, ready } from "./format.js";

ready(() => {
  const all = readJSON("amounts");
  if (!all) return;
  document.querySelectorAll("[data-delivery]").forEach((r) => {
    r.addEventListener("change", () => {
      const a = all[r.value];
      document.getElementById("addr").hidden = r.value !== "home";
      document.getElementById("s-fee").textContent = a.fee ? money(a.fee) : "Gratuit (retrait)";
      document.getElementById("s-total").textContent = money(a.total);
      document.getElementById("s-deposit").textContent = money(a.deposit);
      document.getElementById("s-balance").textContent = money(a.balance);
    });
  });
});
