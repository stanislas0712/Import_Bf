/* Panier : tiroir latéral (dialog natif : focus piégé, Échap, fond inerte) et animation
   « ajout au panier » (la photo vole vers l'icône, le compteur rebondit).
   Sans JavaScript, les liens mènent à /panier/ ; si l'animation est impossible ou que
   l'appareil demande moins de mouvement, le message « Ajouté au panier » s'affiche. */

const calm = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;

// Message lu par les lecteurs d'écran (région role="status"), quelle que soit l'animation.
export function announce(text) {
  const live = document.getElementById("annonce");
  if (!live) return;
  live.textContent = "";
  setTimeout(() => { live.textContent = text; }, 50);
}

function toast(text) {
  const t = document.getElementById("toast");
  if (!t) return;
  t.querySelector(".toast-text").textContent = text;
  t.classList.add("show");
  setTimeout(() => t.classList.remove("show"), 1800);
}

const visible = (el) => {
  const r = el.getBoundingClientRect();
  return r.width > 0 && r.top >= 0 && r.bottom <= window.innerHeight;
};

// Icône du panier affichée à l'écran : en-tête sur ordinateur, barre du bas sur téléphone.
function cartTarget() {
  return [...document.querySelectorAll("[data-cart-link]")].find(visible) || null;
}

// Photo du produit ajouté : fiche produit, ou carte qui contient le bouton.
function sourceOf(trigger) {
  const scope = trigger.closest(".pdp-main, .product-card") || document;
  return scope.querySelector("#main-img, .thumb img.on, .main-img .photo-vide, .thumb .photo-vide");
}

function fly(source, target) {
  const from = source.getBoundingClientRect();
  const to = target.querySelector(".icon").getBoundingClientRect();
  const size = Math.min(140, from.width, from.height);
  const ghost = source.tagName === "IMG" ? new Image() : source.cloneNode(true);
  if (source.tagName === "IMG") ghost.src = source.currentSrc || source.src;
  ghost.className = "fly-ghost";
  ghost.setAttribute("aria-hidden", "true");
  Object.assign(ghost.style, {
    width: `${size}px`,
    height: `${size}px`,
    left: `${from.left + (from.width - size) / 2}px`,
    top: `${from.top + (from.height - size) / 2}px`,
  });
  document.body.append(ghost);
  const dx = to.left + to.width / 2 - (from.left + from.width / 2);
  const dy = to.top + to.height / 2 - (from.top + from.height / 2);
  const flight = ghost.animate(
    [
      { transform: "translate(0, 0) scale(1)", opacity: 1 },
      { transform: `translate(${dx * 0.6}px, ${dy * 0.6 - 60}px) scale(.5)`, opacity: 0.9, offset: 0.6 },
      { transform: `translate(${dx}px, ${dy}px) scale(.12)`, opacity: 0.3 },
    ],
    { duration: 650, easing: "cubic-bezier(.45, 0, .2, 1)" },
  );
  return flight.finished.then(() => ghost.remove(), () => ghost.remove());
}

function bounce(target) {
  target.querySelectorAll(".badge, .icon").forEach((el) => el.animate(
    [{ transform: "scale(1)" }, { transform: "scale(1.35)" }, { transform: "scale(1)" }],
    { duration: 320, easing: "cubic-bezier(.3, 1.6, .5, 1)" },
  ));
}

// Événement envoyé par le serveur (HX-Trigger) après un ajout réussi.
document.addEventListener("cart-added", (e) => {
  announce("Ajouté au panier");
  const source = e.target instanceof Element ? sourceOf(e.target) : null;
  const target = cartTarget();
  if (calm() || !source || !target || !Element.prototype.animate) {
    toast("Ajouté au panier");
    return;
  }
  fly(source, target).then(() => bounce(target));
});

export function registerCart(Alpine) {
  // Lien « Panier » : ouvre le tiroir au lieu de changer de page.
  Alpine.data("cartLink", () => ({
    open() {
      window.dispatchEvent(new CustomEvent("open-cart"));
    },
  }));

  Alpine.data("cartDrawer", () => ({
    opener: null,
    show() {
      const dialog = this.$el;
      if (typeof dialog.showModal !== "function") {
        window.location.href = document.querySelector("[data-cart-link]").href; // navigateur ancien
        return;
      }
      this.opener = document.activeElement;
      document.documentElement.classList.add("drawer-open");
      dialog.showModal();
      window.htmx.ajax("GET", dialog.dataset.url, { target: "#tiroir-contenu", swap: "innerHTML" }).then(() => {
        document.getElementById("tiroir-contenu").removeAttribute("aria-busy");
        dialog.querySelector(".drawer-close")?.focus();
      });
    },
    close() {
      this.$el.close();
    },
    // Clic sur le fond assombri (le dialog lui-même, hors du panneau) : fermeture.
    backdrop(e) {
      if (e.target === this.$el) this.$el.close();
    },
    closed() {
      document.documentElement.classList.remove("drawer-open");
      if (this.opener && this.opener.focus) this.opener.focus();
    },
  }));
}
