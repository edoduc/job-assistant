"use strict";
(() => {
  const $ = id => document.getElementById(id);
  const root = $('document-tasks');
  if (!root) return;
  const base = `/jobs/${encodeURIComponent(root.dataset.jobId)}`;
  const csrf = root.dataset.csrf;
  const storageKey = `job-assistant.document-prompts.v1.${root.dataset.jobId}`;
  let saved = {};
  try { saved = JSON.parse(sessionStorage.getItem(storageKey) || '{}') || {}; } catch (_) {}
  const editorEnabled = Boolean($('document-prompt-dialog'));
  const prompts = task => editorEnabled ? (saved[task] || {}) : {};
  const storageEnabled = Boolean($('saved-documents'));
  const showMetadata = root.dataset.llmMetadata !== 'false';
  const state = {cv: null, prompts, refresh, openLetter, storageEnabled, refreshSaved};
  window.jobDocumentState = state;
  const lastChoice = {cv: {language: 'fr'}, letter: {language: 'fr', kind: 'letter'}};
  const tokenSeq = {cv: 0, letter: 0};
  function context(task, choice = lastChoice[task], edits = prompts(task)) {
    return {...choice, prompts: edits, ...(task === 'letter' && state.cv?.content ?
      {cv_content: state.cv.content} : {})};
  }
  async function post(path, payload, signal) {
    const response = await fetch(base + path, {method: 'POST', credentials: 'same-origin',
      cache: 'no-store', signal, headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({csrf_token: csrf, ...payload})});
    let data;
    try { data = await response.json(); } catch (_) { data = {}; }
    if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : `Erreur ${response.status}`);
    return data;
  }
  async function refresh(task, choice) {
    if (choice) lastChoice[task] = choice;
    const el = $(`${task}-context`);
    if (!el) return;
    const seq = ++tokenSeq[task];
    const target = $(`${task}-context-legend`);
    const caption = $(`${task}-context-caption`);
    const selected = lastChoice[task];
    caption.textContent = `Appel initial · ${selected.language.toUpperCase()}${task === 'letter' ? (selected.kind === 'message' ? ' · Message' : ' · Lettre') : ''}`;
    target.textContent = 'Comptage des tokens en cours…';
    $(`${task}-context-bar`).replaceChildren();
    try {
      const data = await post(`/documents/${task}/tokens`, context(task));
      if (seq === tokenSeq[task]) renderTaskContext(el, data);
    } catch (error) {
      if (seq === tokenSeq[task]) target.textContent = 'Comptage exact indisponible.';
    }
  }
  // Pas d'édition de prompts côté serveur : les gabarits (sans données personnelles)
  // restent dans la session de cet onglet. Le serveur valide chaque usage.
  const promptDialog = $('document-prompt-dialog');
  if (promptDialog) {
    let task, defaults = {}, draft = {}, currentStep = '';
    let editorBusy = false;
    const labels = {standard: 'Génération initiale', fuller: 'Enrichissement',
      shorter: 'Condensation', repair: 'Réparation', letter: 'Lettre complète', message: 'Message court'};
    const step = $('document-prompt-step');
    const language = $('document-prompt-language');
    const system = $('document-prompt-system');
    const user = $('document-prompt-user');
    const status = $('document-prompt-status');
    const preview = $('document-prompt-preview');
    const save = $('document-prompt-save');
    const reset = $('document-prompt-reset');
    function busy(value) {
      editorBusy = value;
      [step, language, system, user, save, reset].forEach(el => el.disabled = value);
    }
    function remember() {
      if (!currentStep) return;
      const value = {system: system.value, user: user.value};
      if (value.system === defaults[currentStep].system && value.user === defaults[currentStep].user) delete draft[currentStep];
      else draft[currentStep] = value;
    }
    function fields() {
      currentStep = step.value;
      const value = draft[currentStep] || defaults[currentStep];
      system.value = value.system;
      user.value = value.user;
    }
    function choice() {
      const kind = step.value === 'message' ? 'message' : 'letter';
      const max = lastChoice.letter.kind === 'message' ? lastChoice.letter.max_chars : null;
      return {language: language.value, ...(task === 'letter' ? {kind, ...(kind === 'message' && max ? {max_chars: max} : {})} : {})};
    }
    async function updatePreview() {
      const result = await post(`/documents/${task}/prompts`, context(task, choice(), draft));
      preview.textContent = `SYSTEM\n${result.preview.system}\n\nUSER\n${result.preview.user}`;
      return result;
    }
    function persist() {
      saved[task] = structuredClone(draft);
      try { sessionStorage.setItem(storageKey, JSON.stringify(saved)); }
      catch (_) { status.textContent = 'Enregistré pour la page actuelle uniquement.'; }
    }
    async function open(nextTask) {
      task = nextTask;
      currentStep = '';
      defaults = {};
      draft = structuredClone(prompts(task));
      language.value = lastChoice[task].language;
      $('document-prompt-title').textContent = `Prompts — ${task === 'cv' ? 'CV' : 'Lettres et messages'}`;
      status.textContent = 'Chargement…';
      system.value = user.value = preview.textContent = '';
      step.replaceChildren();
      promptDialog.showModal();
      busy(true);
      try {
        const result = await post(`/documents/${task}/prompts`, context(task, lastChoice[task], {}));
        defaults = result.defaults;
        Object.keys(defaults).forEach(key => step.add(new Option(labels[key], key)));
        step.value = result.step;
        fields();
        preview.textContent = `SYSTEM\n${result.preview.system}\n\nUSER\n${result.preview.user}`;
        status.textContent = '';
        if (Object.keys(draft).length) {
          try { await updatePreview(); } catch (error) { status.textContent = error.message; }
        }
        busy(false);
      } catch (error) { status.textContent = error.message; }
    }
    ['cv', 'letter'].forEach(name => $(`${name}-prompt-open`)?.addEventListener('click', () => open(name)));
    $('document-prompt-close').addEventListener('click', () => { if (!editorBusy || !currentStep) promptDialog.close(); });
    step.addEventListener('change', async () => {
      remember(); fields(); busy(true);
      try { await updatePreview(); status.textContent = ''; }
      catch (error) { status.textContent = error.message; }
      finally { busy(false); }
    });
    language.addEventListener('change', async () => {
      remember(); busy(true);
      try { await updatePreview(); status.textContent = ''; }
      catch (error) { status.textContent = error.message; }
      finally { busy(false); }
    });
    [system, user].forEach(el => el.addEventListener('input', () => {
      status.textContent = 'Modifications non enregistrées.';
    }));
    save.addEventListener('click', async () => {
      remember(); busy(true);
      try { await updatePreview(); status.textContent = 'Prompts enregistrés pour cet onglet.'; persist(); refresh(task, choice()); }
      catch (error) { status.textContent = error.message; }
      finally { busy(false); }
    });
    reset.addEventListener('click', async () => {
      draft = {}; fields(); busy(true);
      try { await updatePreview(); status.textContent = 'Prompts d’origine rétablis.'; persist(); refresh(task, choice()); }
      catch (error) { status.textContent = error.message; }
      finally { busy(false); }
    });
  }
  const choiceDialog = $('letter-choice');
  const dialog = $('letter-dialog');
  const source = $('letter-source');
  const message = $('message-source');
  const maxInput = $('message-max-chars');
  let messageLimit = null;
  const preview = $('letter-preview');
  let kind = 'letter', language = 'fr', basename = 'lettre', controller = null, compiled = null;
  let previewUrl = null, busyFlag = false, initial = '', hasContent = false;
  function openLetter(language = state.cv?.language || 'fr') {
    maxInput.setCustomValidity('');
    choiceDialog.querySelectorAll('[data-letter-language]').forEach(button => {
      button.classList.toggle('preferred-language', button.dataset.letterLanguage === language);
    });
    if (!choiceDialog.open) choiceDialog.showModal();
    choiceDialog.querySelector(`[data-letter-kind="letter"][data-letter-language="${language}"]`)?.focus();
  }
  $('letter-open').addEventListener('click', () => openLetter());
  $('letter-choice-close').addEventListener('click', () => choiceDialog.close());
  function setBusy(value) {
    busyFlag = value;
    $('letter-loading').hidden = !value;
    const ready = hasContent && !value;
    ['letter-recompile', 'letter-save-tex', 'letter-save-pdf'].forEach(id => {
      $(id).disabled = !ready || kind !== 'letter';
      $(id).hidden = kind !== 'letter';
    });
    ['message-copy', 'message-save', 'message-keep'].filter(id => $(id)).forEach(id => { $(id).hidden = kind !== 'message'; $(id).disabled = !ready; });
  }
  function clearPreview() {
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    previewUrl = null; compiled = null; preview.removeAttribute('src');
    $('letter-preview-note').textContent = '';
  }
  function result(data, tex) {
    clearPreview();
    basename = data.basename || basename;
    if (data.pdf_base64) {
      const blob = new Blob([Uint8Array.from(atob(data.pdf_base64), c => c.charCodeAt(0))], {type: 'application/pdf'});
      if (!data.preview_url) previewUrl = URL.createObjectURL(blob);
      preview.src = (data.preview_url || previewUrl) + '#page=1&view=FitH';
      compiled = {tex, blob, conform: data.conform};
    }
    $('letter-status').textContent = data.conform ? '1 page A4 · conforme' : `${data.pages || 0} page(s) · non conforme`;
    $('letter-error').textContent = [...(data.errors || []), ...(data.warnings || [])].join(' · ');
    $('letter-log').textContent = [...(data.steps || []), data.log || ''].filter(Boolean).join('\n\n');
    $('letter-details').hidden = !showMetadata || !$('letter-log').textContent;
    if (data.storage_warning) $('letter-error').textContent += ' ' + data.storage_warning;
  }
  function countMessage() {
    const count = Array.from(message.value).length;
    const words = message.value.trim().split(/\s+/).filter(Boolean).length;
    const over = messageLimit !== null && count > messageLimit;
    const limitText = messageLimit === null ? '' : ` / ${messageLimit}`;
    const counter = $('message-count');
    counter.textContent = `${words} mots · ${count}${limitText} caractères${over ? ' · Limite dépassée' : ''}`;
    counter.classList.toggle('context-warning', over);
  }
  function dirty() { return hasContent && (kind === 'letter' ? source.value : message.value) !== initial; }
  function loadResult(data, choice) {
    kind = choice.kind; language = choice.language;
    $('letter-title').textContent = `${kind === 'letter' ? 'Lettre de motivation' : 'Message au recruteur'} — ${language === 'fr' ? 'Français' : 'English'}`;
    $('letter-workspace').hidden = $('message-workspace').hidden = true;
    $('letter-details').hidden = true;
    $('letter-error').textContent = '';
    basename = data.basename;
    const m = data.generation_metadata || {};
    $('letter-model').hidden = !showMetadata;
    $('letter-model').textContent = `Modèle : ${m.model || ''}${m.provider === 'openai' ? ' | Raisonnement : ' + m.reasoning_effort : m.provider === 'ollama' ? ' | Fenêtre de contexte : ' + m.num_ctx + ' tokens' : ''}${m.cv_context_used ? ' · CV personnalisé utilisé' : ' · Sans CV personnalisé'}`;
    hasContent = true;
    if (kind === 'letter') {
      source.value = initial = data.tex;
      $('letter-workspace').hidden = false;
      result(data, source.value);
    } else {
      messageLimit = data.max_chars ?? choice.max_chars ?? null;
      message.value = initial = data.text;
      $('message-workspace').hidden = false;
      $('letter-status').textContent = 'Généré'; countMessage();
      if (data.storage_warning) $('letter-error').textContent = data.storage_warning;
    }
    setBusy(false);
  }
  function openSavedLetter(data) {
    if (busyFlag || (dirty() && !confirm('Remplacer les modifications non enregistrées ?'))) return;
    clearPreview();
    loadResult(data, data);
    if (!dialog.open) dialog.showModal();
  }
  async function generate(choice) {
    if (dirty() && !confirm('Remplacer les modifications non enregistrées ?')) return;
    choiceDialog.close();
    kind = choice.kind; language = choice.language; messageLimit = choice.max_chars ?? null; hasContent = false; clearPreview();
    $('letter-title').textContent = `${kind === 'letter' ? 'Lettre de motivation' : 'Message au recruteur'} — ${choice.language === 'fr' ? 'Français' : 'English'}`;
    $('letter-workspace').hidden = $('message-workspace').hidden = true;
    $('letter-details').hidden = true;
    $('letter-error').textContent = $('letter-status').textContent = $('letter-model').textContent = '';
    dialog.showModal();
    controller = new AbortController(); setBusy(true);
    lastChoice.letter = choice;
    try {
      const data = await post('/letter/generate', context('letter', choice), controller.signal);
      loadResult(data, choice);
      refreshSaved();
    } catch (error) { $('letter-error').textContent = error.name === 'AbortError' ? 'Génération annulée.' : showMetadata ? error.message : 'Génération impossible. Vérifie les paramètres LLM.'; }
    finally { controller = null; setBusy(false); refresh('letter', choice); }
  }
  maxInput.addEventListener('input', () => maxInput.setCustomValidity(''));
  choiceDialog.querySelectorAll('[data-letter-kind]').forEach(button => button.addEventListener('click', () => {
    const choice = {kind: button.dataset.letterKind, language: button.dataset.letterLanguage};
    if (choice.kind === 'message') {
      maxInput.setCustomValidity('');
      if (maxInput.value !== '') {
        const max = maxInput.valueAsNumber;
        if (!Number.isSafeInteger(max) || max < 1) {
          maxInput.setCustomValidity('Indique un nombre entier positif de caractères.');
        } else {
          choice.max_chars = max;
        }
      }
      if (!maxInput.reportValidity()) return;
    }
    generate(choice);
  }));
  async function recompile() {
    const tex = source.value;
    controller = new AbortController(); setBusy(true);
    try {
      const data = await post('/letter/compile', {tex, language}, controller.signal);
      result(data, tex);
      if (data.conform && !data.storage_warning && storageEnabled) initial = tex;
      refreshSaved();
    }
    catch (error) { $('letter-error').textContent = error.name === 'AbortError' ? 'Compilation annulée.' : error.message; }
    finally { controller = null; setBusy(false); }
  }
  async function saveFile(blob, name, mime, extension) {
    if (window.showSaveFilePicker) {
      try {
        const handle = await window.showSaveFilePicker({suggestedName: name, types: [{description: extension, accept: {[mime]: [extension]}}]});
        const writable = await handle.createWritable(); await writable.write(blob); await writable.close(); return true;
      } catch (error) {
        if (error.name === 'AbortError') return false;
        $('letter-error').textContent = error.message; return false;
      }
    }
    const url = URL.createObjectURL(blob); const link = document.createElement('a');
    link.href = url; link.download = name; document.body.append(link); link.click(); link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10000); return true;
  }
  $('letter-recompile').addEventListener('click', recompile);
  $('letter-save-tex').addEventListener('click', async () => {
    const text = source.value;
    if (await saveFile(new Blob([text], {type:'text/x-tex;charset=utf-8'}), `${basename}.tex`, 'text/x-tex', '.tex')) initial = text;
  });
  $('letter-save-pdf').addEventListener('click', async () => {
    if (compiled?.tex !== source.value) await recompile();
    if (compiled?.tex !== source.value || !compiled.conform) {
      $('letter-error').textContent = 'PDF non conforme : corrige le LaTeX et recompile avant export.'; return;
    }
    await saveFile(compiled.blob, `${basename}.pdf`, 'application/pdf', '.pdf');
  });
  source.addEventListener('input', () => {
    $('letter-preview-note').textContent = compiled?.tex === source.value ? '' : 'Aperçu obsolète : recompile le code.';
  });
  message.addEventListener('input', countMessage);
  $('message-copy').addEventListener('click', async () => {
    try { await navigator.clipboard.writeText(message.value); $('letter-status').textContent = 'Texte copié'; }
    catch (_) { message.select(); $('letter-error').textContent = 'Copie automatique indisponible : utilise Ctrl+C.'; }
  });
  $('message-save').addEventListener('click', async () => {
    const text = message.value;
    if (await saveFile(new Blob([text], {type:'text/plain;charset=utf-8'}), `${basename}.txt`, 'text/plain', '.txt')) initial = text;
  });
  function close() {
    if (dirty() && !confirm('Fermer sans enregistrer les modifications ?')) return;
    if (controller) { controller.abort(); return; }
    dialog.close();
  }
  $('letter-close').addEventListener('click', close);
  $('letter-cancel').addEventListener('click', () => controller?.abort());
  dialog.addEventListener('cancel', event => { event.preventDefault(); close(); });
  $('message-keep')?.addEventListener('click', async () => {
    try {
      await post('/saved-documents', {action: 'save-message', kind: 'message', language, text: message.value});
      initial = message.value;
      $('letter-status').textContent = 'Conservé localement';
      $('letter-error').textContent = '';
      refreshSaved();
    } catch (error) { $('letter-error').textContent = error.message; }
  });
  let savedSeq = 0;
  async function refreshSaved() {
    if (!storageEnabled) return;
    const seq = ++savedSeq;
    const list = $('saved-documents-list'), status = $('saved-documents-status');
    try {
      const {documents} = await post('/saved-documents', {action: 'list'});
      if (seq !== savedSeq) return;
      list.replaceChildren();
      status.textContent = documents.length ? '' : 'Aucun document conservé pour cette annonce.';
      for (const doc of documents) {
        const row = $('saved-document-row').content.firstElementChild.cloneNode(true);
        const labels = {cv: 'CV personnalisé', letter: 'Lettre de motivation', message: 'Message au recruteur'};
        const title = `${labels[doc.kind]} — ${doc.language === 'fr' ? 'Français' : 'English'}`;
        row.querySelector('[data-doc-title]').textContent = title;
        row.querySelector('[data-doc-date]').textContent = `${new Date(doc.saved_at).toLocaleString('fr-FR')} · ${doc.kind === 'message' ? 'Texte' : '1 page A4'}`;
        const selection = {kind: doc.kind, language: doc.language};
        for (const [action, label] of [['open', 'Ouvrir'], ['download', 'Télécharger'], ['delete', 'Supprimer']]) {
          const button = row.querySelector(`[data-doc-${action}]`);
          button.setAttribute('aria-label', `${label} : ${title}`);
          button.addEventListener('click', async () => {
            if (action === 'delete' && !confirm(`Supprimer le document conservé : ${title} ?`)) return;
            button.disabled = true;
            try {
              const result = await post('/saved-documents', {...selection, action: action === 'download' ? 'open' : action});
              if (action === 'delete') {
                if (doc.kind === 'cv' && state.cv?.language === doc.language) state.cv = null;
                await refreshSaved();
              } else if (action === 'open') {
                if (doc.kind === 'cv') window.openSavedCv?.(result);
                else openSavedLetter(result);
              } else {
                const isMessage = doc.kind === 'message';
                const bytes = isMessage ? result.text : Uint8Array.from(atob(result.pdf_base64), c => c.charCodeAt(0));
                const mime = isMessage ? 'text/plain' : 'application/pdf', ext = isMessage ? '.txt' : '.pdf';
                // Téléchargement direct : pas de sélecteur asynchrone nécessitant un geste utilisateur.
                const url = URL.createObjectURL(new Blob([bytes], {type: mime}));
                const link = document.createElement('a'); link.href = url; link.download = result.basename + ext;
                document.body.append(link); link.click(); link.remove();
                setTimeout(() => URL.revokeObjectURL(url), 10000);
              }
            } catch (error) { status.textContent = error.message; }
            finally { button.disabled = false; }
          });
        }
        list.append(row);
      }
    } catch (error) { if (seq === savedSeq) status.textContent = error.message; }
  }
  refreshSaved();
  // En série pour limiter la pression sur le tokenizer local au chargement.
  (async () => { await refreshContext(); await refresh('cv'); await refresh('letter'); })();
})();
