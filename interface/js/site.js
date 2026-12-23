/* Scripts communs à toutes les pages (compilés dans static/js/dist/site.js).
   Aucun script en ligne dans les pages : la Content-Security-Policy n'autorise que
   script-src 'self'. Alpine.js est la version « CSP » : pas d'évaluation de code, les
   composants sont déclarés ici avec Alpine.data et les attributs n'appellent que leurs noms. */
import Alpine from "@alpinejs/csp";

import "./photos.js";

const darkQuery = window.matchMedia("(prefers-color-scheme: dark)");
const currentTheme = () => document.documentElement.dataset.theme || (darkQuery.matches ? "dark" : "light");

// Bascule clair / sombre, mémorisée dans le navigateur.
Alpine.data("theme", () => ({
  dark: false,
  init() {
    this.dark = currentTheme() === "dark";
    this.$el.hidden = false; // sans JavaScript, le bouton reste caché
    darkQuery.addEventListener("change", () => { this.dark = currentTheme() === "dark"; });
  },
  get label() {
    return this.dark ? "Passer en mode clair" : "Passer en mode sombre";
  },
  toggle() {
    const next = this.dark ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    try { localStorage.setItem("theme", next); } catch (e) { /* le choix vaut pour cette page */ }
    this.dark = next === "dark";
  },
}));

window.Alpine = Alpine;
Alpine.start();

// Confirmation avant envoi : <form data-confirm="Message">
document.addEventListener("submit", (e) => {
  const msg = e.target.getAttribute && e.target.getAttribute("data-confirm");
  if (msg && !window.confirm(msg)) e.preventDefault();
}, true);

// Notification « Ajouté au panier » (événement HTMX envoyé par le serveur)
document.addEventListener("cart-added", () => {
  const t = document.getElementById("toast");
  if (!t) return;
  t.querySelector(".toast-text").textContent = "Ajouté au panier";
  t.classList.add("show");
  setTimeout(() => t.classList.remove("show"), 1800);
});
