"use strict";
for (const form of document.querySelectorAll("form.favorite-toggle")) {
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = form.querySelector("button.favorite-star");
    if (button.disabled) return;
    button.disabled = true;
    try {
      const response = await fetch(form.action, {
        method: "POST", body: new FormData(form),
        headers: {"X-Requested-With": "XMLHttpRequest"}, credentials: "same-origin"
      });
      if (!response.ok) throw new Error("Échec de l'enregistrement du favori");
      const data = await response.json();
      button.textContent = data.favorite ? "★" : "☆";
      button.setAttribute("aria-pressed", String(data.favorite));
      button.setAttribute("aria-label", data.favorite ? "Retirer des favoris" : "Ajouter aux favoris");
    } catch (error) {
      window.alert(error.message);
    } finally { button.disabled = false; }
  });
}
