// Même format que le filtre |fcfa (apps/catalogue/formats.py) : espace fine insécable
// entre les milliers, espace insécable avant FCFA.
export const fmt = (n) => n.toString().replace(/\B(?=(\d{3})+(?!\d))/g, " ");
export const money = (n) => fmt(n) + " FCFA";

export function readJSON(id) {
  const el = document.getElementById(id);
  return el ? JSON.parse(el.textContent) : null;
}

export function ready(fn) {
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", fn);
  else fn();
}
