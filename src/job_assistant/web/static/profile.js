/* Compteurs de caractères instantanés ; mesure des tokens UNIQUEMENT après sauvegarde. */
(() => {
  // L'état des menus est propre à cet onglet du navigateur, jamais au profil YAML.
  const menus = Array.from(document.querySelectorAll('details[data-profile-menu]'));
  const storageKey = 'job-assistant.profile-menus.v1';
  let previous = null;
  try {
    previous = JSON.parse(sessionStorage.getItem(storageKey));
  } catch (_) {
    // Le profil reste utilisable si le navigateur interdit le stockage local.
  }
  const recordPrefix = (kind) => `record:${kind}:`;
  const recordCount = (kind) => menus.filter(
    (menu) => menu.dataset.profileMenu.startsWith(recordPrefix(kind))
  ).length;
  const redirect = previous?.pending;
  const returningFromSave = redirect && redirect.anchor === window.location.hash;
  if (Array.isArray(previous?.open)) {
    let keys = previous.open.filter((key) => typeof key === 'string');
    const deleted = returningFromSave ? redirect.deleted : null;
    // Une suppression décale les indices des fiches suivantes. Ne pas rouvrir
    // la mauvaise fiche, ni déplacer les états si le POST a échoué.
    if (deleted && recordCount(deleted.kind) === deleted.count - 1) {
      const prefix = recordPrefix(deleted.kind);
      keys = keys.flatMap((key) => {
        if (!key.startsWith(prefix)) return [key];
        const index = Number(key.slice(prefix.length));
        if (index === deleted.index) return [];
        return [index > deleted.index ? prefix + (index - 1) : key];
      });
    }
    const open = new Set(keys);
    menus.forEach((menu) => { menu.open = open.has(menu.dataset.profileMenu); });
  } else {
    // Premier accès ou stockage indisponible : respecter le lien d'ancrage.
    const target = document.getElementById(window.location.hash.slice(1));
    if (target?.matches('details[data-profile-menu]')) target.open = true;
  }
  let pending = null;
  const saveMenus = () => {
    try {
      sessionStorage.setItem(storageKey, JSON.stringify({
        open: menus.filter((menu) => menu.open).map((menu) => menu.dataset.profileMenu),
        pending,
      }));
    } catch (_) { /* Le repli des menus fonctionne aussi sans sessionStorage. */ }
  };
  menus.forEach((menu) => menu.addEventListener('toggle', saveMenus));
  document.addEventListener('submit', (event) => {
    if (event.defaultPrevented) return;
    const form = event.target;
    const addDialog = form.closest('dialog[data-profile-add-dialog]');
    const section = form.closest('.profile-section') ||
      (addDialog && document.getElementById(addDialog.dataset.profileSection));
    if (!section) return;
    // Sauvegarder immédiatement, sans attendre l'événement toggle (asynchrone).
    pending = {anchor: `#${section.id}`, scrollY: window.scrollY};
    if (addDialog) {
      pending.addDialog = addDialog.id;
      pending.addDialogScroll = addDialog.scrollTop;
    }
    const dialog = form.closest('dialog[data-skill-dialog]');
    if (dialog) {
      pending.skillDialog = dialog.dataset.skillDialog;
      pending.skillDialogScroll = dialog.scrollTop;
    }
    const match = new URL(form.action, window.location.href).pathname.match(
      /^\/profile\/(experiences|education|projects|languages|skills|urls)\/delete$/
    );
    if (match) {
      const index = Number(form.elements.namedItem('index')?.value);
      if (Number.isInteger(index) && index >= 0) {
        pending.deleted = {kind: match[1], index, count: recordCount(match[1])};
      }
    }
    saveMenus();
  });
  window.addEventListener('pagehide', saveMenus);
  saveMenus();
  if (returningFromSave && Number.isFinite(redirect.scrollY)) {
    // Le fragment de la redirection ne doit pas faire sauter la page en haut
    // de la rubrique. Le navigateur limite naturellement la position si la page rétrécit.
    const restoreScroll = () => requestAnimationFrame(() => {
      window.scrollTo({top: redirect.scrollY, behavior: 'instant'});
    });
    if (document.readyState === 'complete') restoreScroll();
    else window.addEventListener('load', restoreScroll, {once: true});
  }
  // Les actions d'un en-tête ne doivent pas déclencher son repli natif.
  document.querySelectorAll('.profile-header-actions').forEach((actions) => {
    actions.addEventListener('click', (event) => event.stopPropagation());
  });
  document.querySelectorAll('[data-skill-dialog-open]').forEach((button) => {
    button.addEventListener('click', (event) => {
      event.preventDefault();
      const dialog = document.getElementById(button.dataset.skillDialogOpen);
      if (dialog && !dialog.open) dialog.showModal();
    });
  });
  document.querySelectorAll('[data-skill-dialog-close]').forEach((button) => {
    button.addEventListener('click', () => button.closest('dialog')?.close());
  });
  if (returningFromSave && typeof redirect.skillDialog === 'string') {
    const dialog = Array.from(document.querySelectorAll('dialog[data-skill-dialog]'))
      .find((el) => el.dataset.skillDialog === redirect.skillDialog);
    // Autre peut disparaître quand sa dernière compétence est supprimée.
    if (dialog && !dialog.open) {
      dialog.showModal();
      if (Number.isFinite(redirect.skillDialogScroll)) {
        dialog.scrollTop = redirect.skillDialogScroll;
      }
    }
  }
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
    button.addEventListener('click', (event) => {
      event.preventDefault();
      const menu = button.closest('details[data-profile-menu]');
      if (menu) menu.open = true;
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
  document.querySelectorAll('[data-profile-add-open]').forEach((button) => {
    button.addEventListener('click', (event) => {
      event.preventDefault();
      const target = document.getElementById(button.dataset.profileAddOpen);
      if (!target || target.open) return;
      button.closest('dialog')?.close();
      target.showModal();
    });
  });
  document.querySelectorAll('dialog[data-profile-add-dialog]').forEach((dialog) => {
    // Annuler ou Échap réinitialise le formulaire, sans toucher aux menus.
    dialog.addEventListener('close', () => {
      dialog.querySelector('form')?.reset();
      dialog.querySelectorAll('.counted-text').forEach((input) => input.dispatchEvent(new Event('input')));
    });
    dialog.querySelectorAll('.profile-cancel-add').forEach((button) => {
      button.addEventListener('click', () => dialog.close());
    });
  });
  if (returningFromSave && typeof redirect.addDialog === 'string') {
    const dialog = document.getElementById(redirect.addDialog);
    if (dialog?.matches('dialog[data-profile-add-dialog]') && !dialog.open) {
      dialog.showModal();
      if (Number.isFinite(redirect.addDialogScroll)) dialog.scrollTop = redirect.addDialogScroll;
    }
  }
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
    const model = document.getElementById('profile-llm-model');
    const context = document.getElementById('profile-llm-context');
    if (model) model.textContent = data.model;
    if (context) context.textContent = Number(data.context_used).toLocaleString('fr-FR');
    document.getElementById('profile-llm-tokens').textContent = data.tokens === null ?
      'Indisponible' :
      `${data.method === 'limite de contexte' ? '≥ ' : ''}` +
      `${Number(data.tokens).toLocaleString('fr-FR')} tokens`;
  }).catch(() => {
    document.getElementById('profile-llm-tokens').textContent = 'Indisponible';
  });
})();
