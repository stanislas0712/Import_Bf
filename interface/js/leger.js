// Mode léger (voir theme.js) ou moins de mouvement demandé : pas d'animation décorative.
export const lite = () => document.documentElement.hasAttribute("data-lite");
export const calm = () => lite() || window.matchMedia("(prefers-reduced-motion: reduce)").matches;
