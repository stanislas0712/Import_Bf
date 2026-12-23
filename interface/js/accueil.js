/* Accueil : carrousels (héro, prix revendeurs), étapes qui apparaissent au défilement,
   compteurs animés. Sans JavaScript, tout reste lisible : les carrousels défilent au doigt
   (scroll-snap), les étapes et les chiffres sont affichés tels quels. */
import { fmt } from "./format.js";
import { calm as isCalm, lite } from "./leger.js";

// Mode léger (économie de données, 2G / 3G, peu de mémoire) : comme « moins de mouvement ».
const calm = isCalm();
const saver = lite();

// Carrousel accessible : boutons précédent / suivant, points, pause. Défilement automatique
// seulement si data-autoplay, et jamais si l'appareil demande moins de mouvement ou
// économise les données ; arrêté au survol, au focus, hors écran et onglet masqué.
window.Alpine.data("carousel", () => ({
  index: 0,
  paused: false,
  init() {
    const root = this.$el;
    this.root = root;
    const track = this.$refs.track;
    this.track = track;
    this.items = [...track.children];
    this.dots = [...root.querySelectorAll(".carousel-dots button")];
    this.delay = parseInt(root.dataset.autoplay || "0", 10);
    this.auto = this.delay > 0 && !calm && !saver && this.items.length > 1;
    this.paused = !this.auto;
    this.hold = 0; // survol, focus, hors écran : le défilement attend
    root.querySelectorAll(".carousel-controls").forEach((c) => { c.hidden = false; });
    root.classList.toggle("is-paused", this.paused);
    root.classList.toggle("can-play", this.auto);

    let queued = false;
    track.addEventListener("scroll", () => {
      if (queued) return;
      queued = true;
      requestAnimationFrame(() => { queued = false; this.sync(); });
    }, { passive: true });

    const pause = () => { this.hold += 1; this.schedule(); };
    const resume = () => { this.hold = Math.max(0, this.hold - 1); this.schedule(); };
    root.addEventListener("mouseenter", pause);
    root.addEventListener("mouseleave", resume);
    root.addEventListener("focusin", pause);
    root.addEventListener("focusout", resume);
    document.addEventListener("visibilitychange", () => this.schedule());
    if ("IntersectionObserver" in window) {
      new IntersectionObserver(([e]) => { this.offscreen = !e.isIntersecting; this.schedule(); }).observe(root);
    }
    this.sync();
    this.schedule();
  },
  get toggleLabel() {
    return this.paused ? "Relancer le défilement automatique" : "Mettre en pause le défilement automatique";
  },
  // Diapositive affichée, d'après la position de défilement.
  sync() {
    const left = this.track.scrollLeft;
    let best = 0;
    this.items.forEach((item, i) => {
      if (Math.abs(item.offsetLeft - this.track.offsetLeft - left) < Math.abs(this.items[best].offsetLeft - this.track.offsetLeft - left)) best = i;
    });
    this.index = best;
    this.dots.forEach((d, i) => { if (i === best) d.setAttribute("aria-current", "true"); else d.removeAttribute("aria-current"); });
    // Diapositives cachées hors du parcours clavier et des lecteurs d'écran : Tab passe de la
    // diapositive affichée aux commandes du carrousel.
    if (this.dots.length) this.items.forEach((item, i) => { item.inert = i !== best; });
  },
  go(i) {
    const n = this.items.length;
    const target = this.items[((i % n) + n) % n];
    this.track.scrollTo({ left: target.offsetLeft - this.track.offsetLeft, behavior: calm ? "auto" : "smooth" });
  },
  // Carrousel de diapositives : une à la fois ; liste de produits : une « page » à la fois.
  step(direction) {
    if (this.dots.length) { this.go(this.index + direction); return; }
    const max = this.track.scrollWidth - this.track.clientWidth;
    const left = this.track.scrollLeft;
    let next = left + direction * this.track.clientWidth * 0.9;
    if (direction > 0 && left >= max - 2) next = 0;
    if (direction < 0 && left <= 2) next = max;
    this.track.scrollTo({ left: next, behavior: calm ? "auto" : "smooth" });
  },
  next() { this.step(1); },
  prev() { this.step(-1); },
  dot(e) { this.go(parseInt(e.currentTarget.dataset.index, 10)); },
  toggle() {
    this.paused = !this.paused;
    this.root.classList.toggle("is-paused", this.paused);
    this.schedule();
  },
  schedule() {
    clearInterval(this.timer);
    this.timer = null;
    const live = this.auto && !this.paused && !this.hold && !this.offscreen && !document.hidden;
    // Annonce les changements aux lecteurs d'écran seulement quand rien ne défile seul.
    this.track.setAttribute("aria-live", live ? "off" : "polite");
    if (live) this.timer = setInterval(() => this.next(), this.delay);
  },
}));

// Étapes « Comment ça marche » : apparaissent quand elles arrivent à l'écran.
if (!calm && "IntersectionObserver" in window) {
  document.documentElement.classList.add("reveal-ready");
  const io = new IntersectionObserver((entries) => {
    entries.forEach((e) => {
      if (e.isIntersecting) { e.target.classList.add("is-visible"); io.unobserve(e.target); }
    });
  }, { threshold: 0.2 });
  document.querySelectorAll(".reveal").forEach((el) => io.observe(el));
}

// Compteurs : de 0 au vrai chiffre (déjà écrit dans la page) quand ils deviennent visibles.
if (!calm && "IntersectionObserver" in window) {
  const io = new IntersectionObserver((entries) => {
    entries.forEach((e) => {
      if (!e.isIntersecting) return;
      io.unobserve(e.target);
      const el = e.target;
      const end = parseInt(el.dataset.count, 10);
      const start = performance.now();
      const tick = (now) => {
        const t = Math.min(1, (now - start) / 1200);
        el.textContent = fmt(Math.round(end * (1 - Math.pow(1 - t, 3))));
        if (t < 1) requestAnimationFrame(tick);
      };
      requestAnimationFrame(tick);
    });
  }, { threshold: 0.6 });
  document.querySelectorAll("[data-count]").forEach((el) => io.observe(el));
}
