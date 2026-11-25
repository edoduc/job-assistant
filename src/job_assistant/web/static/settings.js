/* Les paliers disponibles sont définis côté serveur dans config/llm.yaml. */
(() => {
  document.querySelectorAll('.settings-form').forEach((form) => {
    const limits = JSON.parse(form.dataset.contexts);
    const select = form.elements.namedItem('model');
    const slider = form.querySelector('.context-slider');
    const value = form.querySelector('.context-value');
    const range = form.querySelector('.context-range');
    const temperature = form.querySelector('.temperature-slider');
    const responseLimit = form.elements.namedItem('num_predict');
    const original = Number(value.textContent.replace(/[^0-9]/g, ''));
    let first = true;
    function updateContext() {
      const choices = limits[select.value] || [4096];
      const current = first ? original : Number(value.dataset.selected || 4096);
      first = false;
      slider.max = String(choices.length - 1);
      let index = choices.indexOf(current);
      if (index < 0) index = choices.reduce((best, n, i) =>
        Math.abs(n - current) < Math.abs(choices[best] - current) ? i : best, 0);
      slider.value = String(index);
      syncSlider();
      range.textContent = `Choix : ${choices.map(n => n.toLocaleString('fr-FR')).join(' · ')}`;
    }
    function syncSlider() {
      const choices = limits[select.value] || [4096];
      const n = choices[Number(slider.value)];
      value.textContent = n.toLocaleString('fr-FR');
      value.dataset.selected = String(n);
      // La barre envoie l'index visuel ; sa valeur métier est envoyée par champ caché.
      const hidden = form.querySelector('[data-context-value]');
      hidden.value = String(n);
      for (const option of responseLimit.options) {
        option.disabled = Number(option.value) > n;
      }
      if (Number(responseLimit.value) > n) {
        const allowed = [...responseLimit.options].filter(option => !option.disabled);
        responseLimit.value = allowed[allowed.length - 1].value;
      }
    }
    slider.name = '';
    const hidden = document.createElement('input');
    hidden.type = 'hidden';
    hidden.name = 'num_ctx';
    hidden.dataset.contextValue = '';
    form.appendChild(hidden);
    select.addEventListener('change', updateContext);
    slider.addEventListener('input', syncSlider);
    temperature.addEventListener('input', () => {
      form.querySelector('.temperature-value').textContent = temperature.value;
    });
    updateContext();
  });
})();
