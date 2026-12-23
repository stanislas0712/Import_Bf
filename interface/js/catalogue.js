/* Catalogue : filtres en tiroir sur mobile, barre de tri collante sous l'en-tête, annonce
   du nombre de résultats après un filtre htmx. Sans JavaScript, les filtres restent affichés
   au-dessus des résultats et le bouton « Appliquer » recharge la page. */

const narrow = window.matchMedia("(max-width: 960px)");
const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), select, textarea, [tabindex]:not([tabindex="-1"])';

window.Alpine.data("filters", () => ({
  expanded: false,
  init() {
    // Dans une méthode appelée par un clic, $el est le bouton cliqué : on garde la racine.
    this.root = this.$el;
    this.root.classList.add("has-js");
    narrow.addEventListener("change", () => { if (!narrow.matches && this.expanded) this.close(); });
  },
  open() {
    const panel = this.$refs.panel;
    this.opener = document.activeElement;
    this.expanded = true;
    this.root.classList.add("filters-open");
    document.documentElement.classList.add("no-scroll");
    panel.setAttribute("role", "dialog");
    panel.setAttribute("aria-modal", "true");
    this.trap = (e) => {
      if (e.key !== "Tab") return;
      const items = [...panel.querySelectorAll(FOCUSABLE)].filter((el) => el.offsetParent !== null);
      const first = items[0];
      const last = items[items.length - 1];
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    };
    panel.addEventListener("keydown", this.trap);
    this.$nextTick(() => panel.querySelector(".drawer-close").focus());
  },
  close() {
    if (!this.expanded) return;
    const panel = this.$refs.panel;
    this.expanded = false;
    this.root.classList.remove("filters-open");
    document.documentElement.classList.remove("no-scroll");
    panel.setAttribute("role", "region"); // repère « Filtres » sur grand écran
    panel.removeAttribute("aria-modal");
    panel.removeEventListener("keydown", this.trap);
    // Le bouton d'ouverture a pu être remplacé par htmx entre-temps.
    const back = this.opener && this.opener.isConnected ? this.opener : this.root.querySelector(".filters-toggle");
    if (back) back.focus();
  },
}));

// Hauteur réelle de l'en-tête (il se compacte au défilement) : la barre de tri se colle dessous.
const header = document.querySelector(".header");
if (header && "ResizeObserver" in window) {
  new ResizeObserver(([entry]) => {
    document.documentElement.style.setProperty("--header-h", `${Math.round(entry.borderBoxSize?.[0]?.blockSize ?? header.offsetHeight)}px`);
  }).observe(header);
}

// Paramètres vides retirés de la requête (et donc de l'adresse affichée) : « ?prix_min=&… ».
document.addEventListener("htmx:configRequest", (e) => {
  if (e.detail.elt.id !== "filtres-form") return;
  const params = e.detail.parameters;
  for (const key of ["prix_min", "prix_max", "delai"]) {
    if (params[key] === "") delete params[key];
  }
});

// Lecteurs d'écran : état de chargement, puis nombre de produits trouvés.
document.addEventListener("htmx:beforeRequest", (e) => {
  const results = document.getElementById("results");
  if (results && e.detail.target === results) results.setAttribute("aria-busy", "true");
});
document.addEventListener("htmx:afterSettle", (e) => {
  if (e.detail.target?.id !== "results" && e.detail.elt?.id !== "results") return;
  const count = document.querySelector("#results .count");
  const live = document.getElementById("annonce");
  if (count && live) live.textContent = count.textContent.trim();
});
