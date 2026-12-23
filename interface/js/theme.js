// Chargé dans <head> sans « defer » (quelques octets) : applique le thème mémorisé avant
// l'affichage, pour éviter un flash blanc en mode sombre. Sans choix mémorisé, le CSS suit
// le réglage du téléphone (prefers-color-scheme).
try {
  const theme = localStorage.getItem("theme");
  if (theme === "dark" || theme === "light") document.documentElement.dataset.theme = theme;
} catch (e) {
  // Stockage indisponible (navigation privée, données bloquées) : réglage du téléphone.
}
