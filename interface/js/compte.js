/* Connexion : code SMS affiché en 6 cases. Le vrai champ reste un seul <input> (remplissage
   automatique du code par le téléphone, lecteurs d'écran, collage) posé sur les cases ; sans
   JavaScript, c'est un champ ordinaire. Les 6 chiffres saisis ou collés envoient le formulaire. */
import { ready } from "./format.js";

ready(() => {
  document.querySelectorAll("[data-otp]").forEach((box) => {
    const input = box.querySelector("input");
    const cells = [...box.querySelectorAll(".otp-cells span")];
    const size = cells.length;
    let sent = false;

    function render() {
      const digits = input.value.replace(/\D/g, "").slice(0, size);
      if (digits !== input.value) input.value = digits;
      const focused = document.activeElement === input;
      cells.forEach((cell, i) => {
        cell.textContent = digits[i] || "";
        cell.classList.toggle("filled", i < digits.length);
        cell.classList.toggle("active", focused && i === Math.min(digits.length, size - 1));
      });
      if (digits.length === size && !sent && input.form) {
        sent = true;
        box.classList.add("complete");
        input.form.requestSubmit ? input.form.requestSubmit() : input.form.submit();
      }
      if (digits.length < size) sent = false;
    }
    // Collage « 123 456 » ou « Votre code : 123456 » : seuls les chiffres sont gardés
    // (maxlength couperait le texte avant de retirer les espaces).
    input.addEventListener("paste", (e) => {
      const text = (e.clipboardData || window.clipboardData)?.getData("text") || "";
      const digits = text.replace(/\D/g, "").slice(0, size);
      if (!digits) return;
      e.preventDefault();
      input.value = digits;
      render();
    });
    input.addEventListener("input", render);
    input.addEventListener("focus", render);
    input.addEventListener("blur", render);
    // Le curseur reste à la fin : on corrige le dernier chiffre avec « effacer ».
    input.addEventListener("click", () => input.setSelectionRange(input.value.length, input.value.length));
    box.classList.add("otp-ready");
    render();
  });
});
