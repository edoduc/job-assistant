/* Les paramètres sans effet pour le fournisseur sélectionné sont masqués et non soumis. */
(() => {
  document.querySelectorAll('.task-model-form').forEach(form => {
    const limits = JSON.parse(form.dataset.contexts);
    const model = form.elements.namedItem('model');
    const context = form.elements.namedItem('num_ctx');
    const output = form.elements.namedItem('num_predict');
    const temperature = form.elements.namedItem('temperature');
    const savedContexts = new Map([[model.value, Number(context.dataset.current)]]);
    let lastModel = model.value;
    function updateLimit() {
      const windows = limits[model.value];
      const local = model.selectedOptions[0].dataset.provider === 'ollama';
      const max = Math.min(128000, local ? Number(context.value) : windows.at(-1));
      output.max = String(max);
      if (Number(output.value) > max) output.value = String(max);
    }
    function updateModel() {
      const provider = model.selectedOptions[0].dataset.provider;
      if (context.value) savedContexts.set(lastModel, Number(context.value));
      const windows = limits[model.value];
      const selected = savedContexts.get(model.value);
      context.replaceChildren(...windows.map(n => new Option(n.toLocaleString('fr-FR'), String(n))));
      context.value = String(windows.includes(selected) ? selected : windows.at(-1));
      form.querySelector('.remote-context').textContent = windows.at(-1).toLocaleString('fr-FR');
      form.querySelectorAll('[data-providers]').forEach(element => {
        const visible = element.dataset.providers.split(' ').includes(provider);
        element.hidden = !visible;
        element.querySelectorAll('input, select, button').forEach(control => { control.disabled = !visible; });
      });
      if (lastModel !== model.value) {
        output.value = String(provider === 'openai' ? 32768 : Math.min(4096, Number(context.value)));
      }
      lastModel = model.value;
      updateLimit();
    }
    model.addEventListener('change', updateModel);
    context.addEventListener('change', updateLimit);
    temperature.addEventListener('input', () => {
      form.querySelector('.temperature-value').textContent = temperature.value;
    });
    updateModel();
  });
})();
