/* Scripts communs à toutes les pages (compilés dans static/js/dist/site.js).
   Aucun script en ligne dans les pages : la Content-Security-Policy n'autorise que
   script-src 'self'. Alpine.js est la version « CSP » : pas d'évaluation de code, les
   composants sont déclarés ici avec Alpine.data et les attributs n'appellent que leurs noms. */
import Alpine from "@alpinejs/csp";

import { registerCart } from "./panier.js";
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

registerCart(Alpine);
// Démarrage au DOMContentLoaded, qui suit toujours l'exécution des scripts « defer » : les
// scripts de page (chargés après celui-ci) déclarent leurs composants avec window.Alpine.data
// avant. (Pendant un script « defer », readyState vaut déjà « interactive ».)
window.Alpine = Alpine;
let started = false;
const start = () => { if (!started) { started = true; Alpine.start(); } };
if (document.readyState === "complete") start();
else {
  document.addEventListener("DOMContentLoaded", start);
  window.addEventListener("load", start);
}

// Formulaire htmx invalide (ex. stock négatif) : htmx n'envoie rien ; on affiche le message
// du navigateur au lieu de ne rien faire.
document.addEventListener("htmx:validation:halted", (e) => {
  const form = e.detail.elt;
  if (form && form.reportValidity) form.reportValidity();
});

// Confirmation avant envoi : <form data-confirm="Message">
document.addEventListener("submit", (e) => {
  const msg = e.target.getAttribute && e.target.getAttribute("data-confirm");
  if (msg && !window.confirm(msg)) e.preventDefault();
}, true);

// <form data-submit-once> : bouton désactivé au premier envoi (paiement : pas de double clic).
// Le serveur s'en protège aussi (clé d'idempotence, une seule tentative en cours).
document.addEventListener("submit", (e) => {
  const form = e.target;
  if (e.defaultPrevented || !form.hasAttribute || !form.hasAttribute("data-submit-once")) return;
  if (form.dataset.sent) { e.preventDefault(); return; }
  form.dataset.sent = "1";
  // Après la préparation des données : un bouton désactivé avant n'enverrait pas son « name=value »
  // (devis ou paiement des articles disponibles, sur la page de commande).
  setTimeout(() => {
    form.querySelectorAll("[type=submit]").forEach((b) => { b.disabled = true; b.setAttribute("aria-busy", "true"); });
  });
});
// Retour arrière vers une page en cache : le bouton redevient utilisable.
window.addEventListener("pageshow", (e) => {
  if (!e.persisted) return;
  document.querySelectorAll("form[data-sent]").forEach((f) => {
    delete f.dataset.sent;
    f.querySelectorAll("[type=submit]").forEach((b) => { b.disabled = false; b.removeAttribute("aria-busy"); });
  });
});

// En-tête compact au défilement : la recherche reste accessible. Écart entre les deux
// seuils pour éviter qu'il ne clignote quand la page change de hauteur.
const header = document.querySelector(".header");
if (header) {
  let compact = false;
  let queued = false;
  const update = () => {
    queued = false;
    const y = window.scrollY;
    if (!compact && y > 140) compact = true;
    else if (compact && y < 40) compact = false;
    header.classList.toggle("is-compact", compact);
  };
  window.addEventListener("scroll", () => {
    if (!queued) { queued = true; requestAnimationFrame(update); }
  }, { passive: true });
  update();
}

// Preuve d'achat : le fichier part dès qu'il est choisi ; photo ou vidéo se déduit du fichier.
document.querySelectorAll("form[data-envoi-direct]").forEach((form) => {
  const input = form.querySelector("input[type=file]");
  input.addEventListener("change", () => {
    const file = input.files[0];
    if (!file || form.getAttribute("aria-busy")) return;
    const kind = form.querySelector("select[name=kind]");
    if (kind) kind.value = /^video\//.test(file.type) || /\.(mp4|mov|webm)$/i.test(file.name) ? "video" : "photo";
    form.setAttribute("aria-busy", "true");
    form.querySelector(".ra-choisir span").textContent = "Envoi…";
    form.submit();
  });
});

// Mission d'achat (fournisseur) : « Confirmer l'achat » suit les quantités saisies. Une pièce
// achetée demande un prix accepté et les deux preuves ; 0 pour un article introuvable n'en
// demande pas. Sans JavaScript, le serveur a déjà calculé l'état pour les quantités par défaut,
// et il revérifie tout à l'envoi.
document.querySelectorAll("form[data-achat]").forEach((form) => {
  const buttons = document.querySelectorAll(`button[form="${form.id}"]`);
  const hint = document.getElementById(`${form.id}-aide`);
  const inputs = document.querySelectorAll(`input[form="${form.id}"][data-prix-ok]`);
  if (!buttons.length || !inputs.length) return;
  const proofs = form.dataset.preuves === "1";
  const update = () => {
    let bought = false;
    let blocked = false;
    inputs.forEach((input) => {
      const qty = Number.parseInt(input.value, 10) || 0;
      if (qty > 0) {
        bought = true;
        if (input.dataset.prixOk !== "1") blocked = true;
      }
    });
    if (bought && !proofs) blocked = true;
    buttons.forEach((button) => { button.disabled = blocked; });
    if (hint) hint.hidden = !blocked;
  };
  inputs.forEach((input) => input.addEventListener("input", update));
  update();
});
