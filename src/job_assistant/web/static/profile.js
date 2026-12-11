/* Compteurs de caractères instantanés ; mesure des tokens UNIQUEMENT après sauvegarde. */
(() => {
  document.querySelectorAll('.counted-text').forEach((input) => {
    const counter = input.closest('label')?.querySelector('.char-count');
    if (!counter) return;
    const count = () => {
      counter.textContent = `${[...input.value].length.toLocaleString('fr-FR')} caractères`;
    };
    count();
    input.addEventListener('input', count);
  });
  // Un formulaire existant reste masqué tant que « Modifier » n'a pas été cliqué.
  document.querySelectorAll('.profile-edit-toggle').forEach((button) => {
    const form = document.getElementById(button.dataset.editTarget);
    const display = document.getElementById(`${button.dataset.editTarget}-display`);
    if (!form || !display) return;
    button.addEventListener('click', () => {
      form.hidden = false;
      display.hidden = true;
      button.hidden = true;
      button.setAttribute('aria-expanded', 'true');
      form.querySelector('textarea, input:not([type="hidden"])')?.focus();
    });
  });
  document.querySelectorAll('.profile-cancel').forEach((button) => {
    button.addEventListener('click', () => {
      const form = document.getElementById(button.dataset.editTarget);
      const display = document.getElementById(`${button.dataset.editTarget}-display`);
      const toggle = document.querySelector(`.profile-edit-toggle[data-edit-target="${button.dataset.editTarget}"]`);
      if (!form || !display || !toggle) return;
      form.reset();
      form.querySelectorAll('.counted-text').forEach((input) => {
        input.dispatchEvent(new Event('input'));
      });
      form.hidden = true;
      display.hidden = false;
      toggle.hidden = false;
      toggle.setAttribute('aria-expanded', 'false');
    });
  });
  document.querySelectorAll('.profile-cancel-add').forEach((button) => {
    button.addEventListener('click', () => {
      const details = button.closest('details');
      details?.querySelector('form')?.reset();
      if (details) details.open = false;
    });
  });
  const cvForm = document.getElementById('cv-upload-form');
  if (cvForm) {
    cvForm.addEventListener('submit', (event) => {
      if (!cvForm.checkValidity()) return;
      if (cvForm.dataset.submitted === 'true') {
        event.preventDefault();
        return;
      }
      cvForm.dataset.submitted = 'true';
      const button = cvForm.querySelector('button[type="submit"]');
      if (button) {
        button.disabled = true;
        button.textContent = 'Analyse en cours…';
      }
      const status = document.getElementById('cv-upload-progress');
      if (status) status.hidden = false;
    });
  }
  if (!document.getElementById('profile-llm-tokens')) return;
  fetch('/profile/fragment-tokens', {cache: 'no-store'})
    .then((response) => {
      if (!response.ok) throw new Error('Comptage indisponible');
      return response.json();
    }).then(({counts}) => {
      document.querySelectorAll('[data-token-key]').forEach((el) => {
        const count = counts[el.dataset.tokenKey];
        el.textContent = Number.isInteger(count) ?
          `${count.toLocaleString('fr-FR')} tokens` : '—';
      });
      document.querySelectorAll('[data-token-group]').forEach((el) => {
        const count = counts[el.dataset.tokenGroup];
        el.textContent = Number.isInteger(count) ?
          `${count.toLocaleString('fr-FR')} tokens` : '—';
      });
    }).catch(() => {
      document.querySelectorAll('.profile-token-count').forEach((el) => {
        el.textContent = '—';
      });
    });
  if (!document.getElementById('profile-llm-tokens')) return;
  fetch('/profile/tokens').then((response) => {
    if (!response.ok) throw new Error('Comptage indisponible');
    return response.json();
  }).then((data) => {
    document.getElementById('profile-llm-model').textContent = data.model;
    document.getElementById('profile-llm-context').textContent =
      Number(data.context_used).toLocaleString('fr-FR');
    document.getElementById('profile-llm-tokens').textContent = data.tokens === null ?
      'Indisponible' :
      `${data.method === 'limite de contexte' ? '≥ ' : ''}` +
      `${Number(data.tokens).toLocaleString('fr-FR')} tokens`;
  }).catch(() => {
    document.getElementById('profile-llm-tokens').textContent = 'Indisponible';
  });
})();
