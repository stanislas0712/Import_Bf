// Chargé dans <head> sans « defer » (quelques octets) : applique le thème mémorisé avant
// l'affichage, pour éviter un flash blanc en mode sombre. Sans choix mémorisé, le CSS suit
// le réglage du téléphone (prefers-color-scheme).
// <html class="js"> dès le <head> : les mises en page qui dépendent du JavaScript (tiroir des
// filtres en mobile, barre collante) s'appliquent au premier affichage, sans décalage.
document.documentElement.classList.add("js");
try {
  const theme = localStorage.getItem("theme");
  if (theme === "dark" || theme === "light") document.documentElement.dataset.theme = theme;
} catch (e) {
  // Stockage indisponible (navigation privée, données bloquées) : réglage du téléphone.
}

// Mode léger : économie de données, connexion 2G / 3G ou téléphone avec peu de mémoire.
// <html data-lite> coupe animations, diaporamas, défilement automatique et flous (CSS et
// scripts le lisent) ; le site reste complet, seulement plus sobre et plus rapide.
try {
  const c = navigator.connection || {};
  const lite = c.saveData || /(^|-)2g|3g/.test(c.effectiveType || "") || (navigator.deviceMemory && navigator.deviceMemory <= 2);
  if (lite) {
    document.documentElement.dataset.lite = "";
    // Pas de transition animée entre les pages (elle se lance avant tout autre script).
    window.addEventListener("pagereveal", (e) => { if (e.viewTransition) e.viewTransition.skipTransition(); });
  }
} catch (e) {
  // API absente : site normal.
}
