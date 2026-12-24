/* Photos produits animées : cartes du catalogue, galerie de la fiche, aperçu de l'espace gestionnaire.
   Rien ne bouge si l'appareil demande moins d'animations ; en économie de données, les photos
   supplémentaires ne sont téléchargées que si le client les demande. */
(function () {
  "use strict";

  // Mode léger (voir theme.js) : ni diaporama ni photos supplémentaires téléchargées d'avance.
  var lite = document.documentElement.hasAttribute("data-lite");
  var calm = lite || window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var saver = lite || !!(navigator.connection && navigator.connection.saveData);
  var hover = window.matchMedia("(hover: hover)").matches;

  // ---------- Cartes : diaporama au survol (ordinateur) ou quand la carte est à l'écran (mobile)
  function card(el) {
    if (el.dataset.ready) return;
    el.dataset.ready = "1";
    var imgs = el.querySelectorAll("img");
    var dots = el.querySelectorAll(".dots i");
    var at = 0, timer = null;

    function show(n) {
      var next = imgs[n];
      function swap() {
        if (!timer && n !== 0) return; // la carte n'est plus active
        imgs.forEach(function (img, i) { img.classList.toggle("on", i === n); });
        dots.forEach(function (dot, i) { dot.classList.toggle("on", i === n); });
        at = n;
      }
      if (next.dataset.src) { next.src = next.dataset.src; next.removeAttribute("data-src"); }
      if (next.complete && next.naturalWidth) swap();
      else next.addEventListener("load", swap, { once: true });
    }
    function start() {
      if (timer) return;
      el.classList.add("live");
      if (imgs.length < 2) return;
      timer = setInterval(function () { show((at + 1) % imgs.length); }, hover ? 1300 : 2600);
      if (hover) show(1); // au survol, la deuxième photo vient tout de suite
    }
    function stop() {
      clearInterval(timer);
      timer = null;
      el.classList.remove("live");
      if (at !== 0) show(0);
    }
    if (hover) {
      var link = el.closest("a") || el;
      link.addEventListener("mouseenter", start);
      link.addEventListener("mouseleave", stop);
      link.addEventListener("focus", start);
      link.addEventListener("blur", stop);
    } else if (!saver && "IntersectionObserver" in window) {
      new IntersectionObserver(function (entries) {
        entries.forEach(function (e) { if (e.isIntersecting) start(); else stop(); });
      }, { threshold: 0.75 }).observe(el);
    }
  }
  function cards(root) {
    if (!calm) (root || document).querySelectorAll("[data-photos]").forEach(card);
  }

  // ---------- Fiche produit : défilement, flèches, balayage, loupe, plein écran
  function gallery(el) {
    var main = el.querySelector("#main-img");
    var box = el.querySelector(".main-img");
    var buttons = Array.prototype.slice.call(el.querySelectorAll(".thumbs button"));
    var dialog = el.querySelector("dialog");
    var big = dialog && dialog.querySelector("img");
    if (!main || !buttons.length) return;
    var at = 0, timer = null, stopped = calm || saver || buttons.length < 2;

    function show(n) {
      at = (n + buttons.length) % buttons.length;
      var src = buttons[at].dataset.src;
      // srcset d'abord : sinon le navigateur garderait la photo choisie par l'ancien srcset.
      if (buttons[at].dataset.srcset) main.srcset = buttons[at].dataset.srcset;
      main.src = src;
      main.classList.remove("enter");
      void main.offsetWidth; // relance l'animation d'entrée
      main.classList.add("enter");
      if (big && dialog.open) big.src = src;
      buttons.forEach(function (b, i) {
        b.classList.toggle("active", i === at);
        if (i === at) b.setAttribute("aria-current", "true"); else b.removeAttribute("aria-current");
      });
      el.querySelectorAll("[data-counter]").forEach(function (c) { c.textContent = at + 1; });
    }
    function pause() { clearInterval(timer); timer = null; }
    function play() { if (!stopped && !timer) timer = setInterval(function () { show(at + 1); }, 4000); }
    function choose(n) { stopped = true; pause(); show(n); } // le client a pris la main

    buttons.forEach(function (b, i) { b.addEventListener("click", function () { choose(i); }); });
    el.querySelectorAll("[data-go]").forEach(function (b) {
      b.addEventListener("click", function (e) { e.stopPropagation(); choose(at + parseInt(b.dataset.go, 10)); });
    });
    el.addEventListener("mouseenter", pause);
    el.addEventListener("mouseleave", play);
    el.addEventListener("focusin", pause);
    el.addEventListener("focusout", play);
    document.addEventListener("visibilitychange", function () { if (document.hidden) pause(); else play(); });

    if (hover) { // loupe : la photo grossit sous la souris
      box.addEventListener("mousemove", function (e) {
        var r = box.getBoundingClientRect();
        main.style.transformOrigin = ((e.clientX - r.left) / r.width * 100) + "% " + ((e.clientY - r.top) / r.height * 100) + "%";
        box.classList.add("zoom");
      });
      box.addEventListener("mouseleave", function () { box.classList.remove("zoom"); });
    }
    function swipe(target) {
      var x = null, y = null;
      target.addEventListener("touchstart", function (e) { x = e.touches[0].clientX; y = e.touches[0].clientY; }, { passive: true });
      target.addEventListener("touchend", function (e) {
        if (x === null) return;
        var dx = e.changedTouches[0].clientX - x, dy = e.changedTouches[0].clientY - y;
        x = null;
        if (Math.abs(dx) > 40 && Math.abs(dx) > Math.abs(dy)) choose(at + (dx < 0 ? 1 : -1));
      });
    }
    if (buttons.length > 1) { swipe(box); if (dialog) swipe(dialog); }

    if (dialog && dialog.showModal) {
      el.querySelector("[data-open]").addEventListener("click", function () {
        big.src = buttons[at].dataset.src;
        dialog.showModal();
        pause();
      });
      dialog.addEventListener("click", function (e) { if (e.target === dialog || e.target === big) dialog.close(); });
      dialog.addEventListener("keydown", function (e) {
        if (e.key === "ArrowRight") choose(at + 1);
        if (e.key === "ArrowLeft") choose(at - 1);
      });
    }
    play();
  }

  // ---------- Fournisseuse : aperçu carré, tel que les clients le verront
  function preview(input) {
    var out = document.getElementById(input.dataset.preview);
    input.addEventListener("change", function () {
      out.textContent = "";
      Array.prototype.forEach.call(input.files, function (file) {
        if (!/^image\//.test(file.type)) return;
        var fig = document.createElement("figure"), img = document.createElement("img"), cap = document.createElement("figcaption");
        img.alt = file.name;
        cap.textContent = file.name;
        fig.append(img, cap);
        out.append(fig);
        img.addEventListener("load", function () {
          if (Math.min(img.naturalWidth, img.naturalHeight) < 800) {
            cap.textContent = "Small photo, 800 px or more is better · 照片偏小，建议 800 像素以上";
            cap.className = "warn";
          }
        });
        var reader = new FileReader(); // adresse « data: », permise par la Content-Security-Policy
        reader.onload = function () { img.src = reader.result; };
        reader.readAsDataURL(file);
      });
    });
  }

  function init() {
    cards();
    document.querySelectorAll(".gallery").forEach(gallery);
    document.querySelectorAll("input[data-preview]").forEach(preview);
  }
  document.addEventListener("htmx:load", function (e) { cards(e.target); });
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
