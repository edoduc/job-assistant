"use strict";
// Génération du CV : modale LaTeX + aperçu PDF. Tout texte reçu est inséré via textContent.
(() => {
  const $ = (id) => document.getElementById(id);
  const openButton = $('cv-open');
  const dialog = $('cv-dialog');
  if (!dialog) return;
  const showMetadata = dialog.dataset.llmMetadata !== 'false';

  const languageDialog = $('cv-language-dialog');
  const instructionsInput = $('cv-instructions');
  const attributionOption = $('cv-include-attribution');
  const source = $('cv-source');
  const preview = $('cv-preview');
  const previewNote = $('cv-preview-note');
  const messages = $('cv-messages');
  const statusLine = $('cv-status');
  const usageLine = $('cv-usage');
  const loading = $('cv-loading');
  const workspace = $('cv-workspace');
  const details = $('cv-details');
  const logBox = $('cv-log');
  const debugDetails = $('cv-debug-details');
  const debugBox = $('cv-debug');
  const buttons = {
    recompile: $('cv-recompile'), tex: $('cv-save-tex'), zip: $('cv-save-zip'),
    pdf: $('cv-save-pdf'), close: $('cv-close'), cancel: $('cv-cancel'),
  };
  const jobId = encodeURIComponent(dialog.dataset.jobId);
  const csrf = dialog.dataset.csrf;
  const labels = {fr: 'français', en: 'English'};
  // compiled : dernier PDF et le texte exact qui l'a produit ; savedTex : dernier texte enregistré.
  const state = {language: 'fr', basename: 'cv', controller: null, busy: false,
                 compiled: null, savedTex: null, hasContent: false, previewUrl: null};

  function isDirty() { return state.hasContent && source.value !== state.savedTex; }
  function isCurrent() { return state.compiled !== null && state.compiled.tex === source.value; }

  function showMessages(items, tone) {
    messages.replaceChildren();
    for (const text of items) {
      const item = document.createElement('li');
      item.textContent = text;
      if (tone) item.className = tone;
      messages.append(item);
    }
    messages.hidden = items.length === 0;
  }

  // Les marqueurs identifient le bloc actuel ; le motif historique permet de rouvrir
  // les CV enregistrés avant leur introduction, y compris les mentions personnalisées.
  function syncAttribution() {
    if (!attributionOption) return;
    attributionOption.checked = state.hasContent && (
      /^% JOB_ASSISTANT_ATTRIBUTION_BEGIN\r?$/m.test(source.value) ||
      /^\\par\\nobreak\\vspace\{4pt\}\\vfill\r?\n\{\\centering\\color\{muted\}\\fontsize\{8\}\{10\}\\selectfont\r?\n\\hypersetup\{urlcolor=muted\}\\href[^\r\n]* · GitHub\}\\par\}/m.test(source.value)
    );
  }

  function refreshButtons() {
    const ready = state.hasContent && !state.busy;
    buttons.recompile.disabled = !ready;
    buttons.tex.disabled = !ready;
    buttons.zip.disabled = !ready;
    buttons.pdf.disabled = !ready;
    buttons.close.disabled = state.busy && !state.controller;
    source.readOnly = state.busy;
    buttons.cancel.hidden = !state.controller;
    if (attributionOption) attributionOption.disabled = !ready;
    $('cv-letter').disabled = !ready;
  }

  function setBusy(busy, text) {
    state.busy = busy;
    loading.hidden = !busy;
    if (text) $('cv-loading-text').textContent = text;
    refreshButtons();
  }

  async function post(path, body, signal) {
    const response = await fetch(`/jobs/${jobId}/cv/${path}`, {
      method: 'POST', cache: 'no-store', credentials: 'same-origin', signal,
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({csrf_token: csrf, ...body}),
    });
    if (path === 'zip' && response.ok) return response.blob();
    let data = null;
    try { data = await response.json(); } catch (error) { /* corps non JSON */ }
    if (!response.ok) {
      const error = new Error((data && data.detail) || `Erreur ${response.status}`);
      error.status = response.status;
      throw error;
    }
    return data;
  }

  function pdfBlob(base64) {
    const bytes = Uint8Array.from(atob(base64), (char) => char.charCodeAt(0));
    return new Blob([bytes], {type: 'application/pdf'});
  }

  function clearPreview(note) {
    if (state.previewUrl) URL.revokeObjectURL(state.previewUrl);
    state.previewUrl = null;
    preview.removeAttribute('src');
    previewNote.textContent = note || '';
  }

  function describe(result) {
    if (!result.pdf_base64) return 'Aucun PDF produit';
    const parts = [`${result.pages} page${result.pages > 1 ? 's' : ''}`, result.a4 ? 'A4' : 'format non A4'];
    parts.push(result.conform ? 'conforme' : 'non conforme');
    return parts.join(' · ');
  }

  // Un nouveau résultat remplace l'aperçu et l'état « compilé » pour le texte exact envoyé.
  function applyResult(result, tex) {
    clearPreview();
    state.basename = result.basename || state.basename;
    const notes = [...(result.errors || []), ...(result.warnings || [])];
    if (result.storage_warning) notes.push(result.storage_warning);
    state.compiled = null;
    if (result.pdf_base64) {
      const blob = pdfBlob(result.pdf_base64);
      state.compiled = {tex, blob, conform: Boolean(result.conform)};
      // L’URL HTTP nommée donne au visionneur natif le même nom que l’export.
      if (!result.preview_url) state.previewUrl = URL.createObjectURL(blob);
      preview.src = (result.preview_url || state.previewUrl) + '#page=1&view=FitH';
      previewNote.textContent = '';
    } else {
      previewNote.textContent = 'Aucun aperçu : corrige le code LaTeX puis recompile.';
    }
    statusLine.textContent = describe(result);
    statusLine.className = `cv-status ${result.conform ? 'ok' : 'ko'}`;
    showMessages(notes, 'ko');
    logBox.textContent = [...(result.steps || []), result.log || ''].filter(Boolean).join('\n\n');
    details.hidden = !showMetadata || !logBox.textContent;
  }

  function markStale() {
    if (!state.compiled) return;
    if (isCurrent()) {
      previewNote.textContent = '';
      return;
    }
    previewNote.textContent = "Aperçu obsolète : le code a changé, recompile pour l'actualiser.";
    statusLine.textContent = 'Modifié — à recompiler';
    statusLine.className = 'cv-status ko';
  }

  async function saveFile(blob, name, description, accept) {
    if (window.showSaveFilePicker) {
      try {
        const handle = await window.showSaveFilePicker({
          suggestedName: name, types: [{description, accept}]});
        const writable = await handle.createWritable();
        await writable.write(blob);
        await writable.close();
        return true;
      } catch (error) {
        if (error && error.name === 'AbortError') return false;
        throw error;
      }
    }
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = name;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
    return true;
  }

  async function recompile() {
    const tex = source.value;
    setBusy(true, 'Compilation en cours…');
    try {
      const result = await post('compile', {tex, language: state.language, cv_content: state.cvContent,
        additional_instructions: state.instructions || ''});
      applyResult(result, tex);
      if (result.conform && !result.storage_warning && window.jobDocumentState?.storageEnabled) state.savedTex = tex;
      window.jobDocumentState?.refreshSaved();
    } catch (error) {
      showMessages([error.message], 'ko');
    } finally {
      setBusy(false);
    }
  }

  async function toggleAttribution() {
    if (!attributionOption || state.busy || !state.hasContent) return;
    const enabled = attributionOption.checked;
    setBusy(true, 'Actualisation de la mention et compilation en cours…');
    try {
      const result = await post('compile', {
        tex: source.value, language: state.language, cv_content: state.cvContent,
        include_attribution: enabled, additional_instructions: state.instructions || '',
      });
      if (!result.conform || !result.pdf_base64 || typeof result.tex !== 'string') {
        showMessages([
          'Mention inchangée : la recompilation ne produit pas un CV conforme (une page A4).',
          ...(result.errors || []), ...(result.warnings || []),
        ], 'ko');
        return;
      }
      source.value = result.tex;
      applyResult(result, result.tex);
      if (!result.storage_warning && window.jobDocumentState?.storageEnabled) {
        state.savedTex = result.tex;
      }
      window.jobDocumentState?.refreshSaved();
    } catch (error) {
      showMessages([error.message], 'ko');
    } finally {
      syncAttribution();
      setBusy(false);
    }
  }

  async function savePdf() {
    if (!isCurrent()) await recompile();
    if (!isCurrent()) return;
    if (!state.compiled.conform) {
      showMessages(["Ce PDF n'est pas conforme (une page A4 sans débordement) : corrige le LaTeX, "
        + 'puis recompile avant de l\'exporter.'], 'ko');
      return;
    }
    await saveFile(state.compiled.blob, `${state.basename}.pdf`, 'Document PDF',
      {'application/pdf': ['.pdf']});
  }

  async function saveTex() {
    const text = source.value;
    const blob = new Blob([text], {type: 'text/x-tex;charset=utf-8'});
    if (await saveFile(blob, `${state.basename}.tex`, 'Source LaTeX', {'text/x-tex': ['.tex']})) {
      state.savedTex = text;
    }
  }

  async function saveZip() {
    const text = source.value;
    try {
      const blob = await post('zip', {tex: text, language: state.language});
      if (await saveFile(blob, `${state.basename}.zip`, 'Archive ZIP', {'application/zip': ['.zip']})) {
        state.savedTex = text;
      }
    } catch (error) {
      showMessages([error.message], 'ko');
    }
  }

  function closeModal() {
    if (state.busy && !state.controller) return;
    if (state.busy && state.controller) state.controller.abort();
    if (isDirty() && !window.confirm('Des modifications du LaTeX ne sont pas enregistrées. Fermer quand même ?')) {
      return;
    }
    dialog.close();
  }

  function loadResult(result, language) {
    state.language = language;
    state.cvContent = result.cv_content || null;
    state.instructions = result.additional_instructions || '';
    $('cv-title').textContent = `CV personnalisé (${labels[language]})`;
    state.basename = result.basename || 'cv';
    if (window.jobDocumentState) {
      window.jobDocumentState.cv = {content: result.cv_content, language, instructions: state.instructions,
        cost: result.generation_metadata?.cost_usd_estimate,
        costComplete: result.generation_metadata?.cost_complete};
      window.jobDocumentState.refresh('letter');
      window.jobDocumentState.refresh('cv', {language, additional_instructions: state.instructions});
    }
    state.hasContent = true;
    source.value = result.tex;
    syncAttribution();
    state.savedTex = result.tex;
    workspace.hidden = false;
    applyResult(result, result.tex);
    const debugTrace = result.generation_metadata?.debug_trace;
    debugDetails.hidden = !showMetadata || !debugTrace;
    debugBox.textContent = debugTrace ? JSON.stringify(debugTrace, null, 2) : '';
    const metadata = result.generation_metadata || {};
    const usage = [];
    if (metadata.input_tokens !== null && metadata.input_tokens !== undefined) {
      usage.push(`${metadata.input_tokens} tokens entrée`);
    }
    if (metadata.output_tokens !== null && metadata.output_tokens !== undefined) {
      usage.push(`${metadata.output_tokens} sortie`);
    }
    if (metadata.reasoning_tokens) usage.push(`${metadata.reasoning_tokens} raisonnement`);
    if (metadata.cost_usd_estimate !== null && metadata.cost_usd_estimate !== undefined) {
      usage.push(`CV estimé $${Number(metadata.cost_usd_estimate).toFixed(5)} USD${metadata.cost_complete === false ? ' (partiel)' : ''}`);
    }
    if (metadata.candidature_cost_usd_estimate !== null &&
        metadata.candidature_cost_usd_estimate !== undefined) {
      const partial = metadata.candidature_cost_complete ? '' : ' (partiel)';
      usage.push(
        `Candidature estimée $${Number(metadata.candidature_cost_usd_estimate).toFixed(5)} USD${partial}`
      );
    }
    usageLine.textContent = usage.length ? `${metadata.model || ''} · ${usage.join(' · ')}` : '';
    usageLine.hidden = !showMetadata || usage.length === 0;
    const notices = [...(result.notices || [])];
    if (result.error) notices.unshift(result.error);
    if (result.storage_warning) notices.push(result.storage_warning);
    showMessages([...notices, ...(result.errors || []), ...(result.warnings || [])],
      result.conform ? '' : 'ko');
    refreshButtons();
  }
  window.openSavedCv = (result) => {
    if (state.busy || (isDirty() && !confirm('Remplacer les modifications non enregistrées ?'))) return;
    loadResult(result, result.language);
    if (!dialog.open) dialog.showModal();
  };

  async function generate(language, instructions) {
    if (isDirty() && !window.confirm(
      'Générer un nouveau CV écrasera les modifications non enregistrées du LaTeX. Continuer ?')) {
      return;
    }
    state.hasContent = false; state.compiled = null; workspace.hidden = true;
    syncAttribution();
    clearPreview(); usageLine.hidden = true; debugDetails.hidden = true; details.hidden = true;
    state.language = language;
    $('cv-title').textContent = `CV personnalisé (${labels[language]})`;
    if (!dialog.open) dialog.showModal();
    state.controller = new AbortController();
    statusLine.textContent = '';
    showMessages([]);
    setBusy(true, 'Génération du CV en cours (modèle, mise en page, compilation)…');
    try {
      const result = await post('generate', {
        language, additional_instructions: instructions,
        prompts: window.jobDocumentState?.prompts('cv') || {},
      }, state.controller.signal);
      loadResult(result, language);
      if (result.conform) window.jobDocumentState?.rememberInstructions('cv', language, state.instructions);
      window.jobDocumentState?.refreshSaved();
    } catch (error) {
      const aborted = error && error.name === 'AbortError';
      showMessages([aborted ? 'Génération annulée.' : (showMetadata || error.status === 422) ? error.message : 'Génération impossible. Vérifie les paramètres LLM.'], 'ko');
      if (!state.hasContent) {
        workspace.hidden = true;
        statusLine.textContent = '';
      }
    } finally {
      state.controller = null;
      setBusy(false);
    }
  }

  let openingChoice = false;
  openButton?.addEventListener('click', async () => {
    if (openingChoice || languageDialog.open) return;
    openingChoice = true;
    try { await window.jobDocumentState?.refreshSaved(); } finally { openingChoice = false; }
    instructionsInput.value = state.hasContent ? (state.instructions || '') :
      (window.jobDocumentState?.preferredInstructions('cv', state.language) || '');
    window.jobDocumentState?.updateInstructions('cv', {
      language: state.language, additional_instructions: instructionsInput.value,
    });
    languageDialog.showModal();
  });
  instructionsInput.addEventListener('input', () => window.jobDocumentState?.updateInstructions('cv', {
    language: state.language, additional_instructions: instructionsInput.value,
  }));
  $('cv-language-cancel').addEventListener('click', () => languageDialog.close());
  languageDialog.querySelectorAll('[data-cv-language]').forEach((button) => {
    button.addEventListener('click', () => {
      languageDialog.close();
      generate(button.dataset.cvLanguage, instructionsInput.value);
    });
  });
  source.addEventListener('input', () => { markStale(); syncAttribution(); });
  attributionOption?.addEventListener('change', toggleAttribution);
  buttons.recompile.addEventListener('click', recompile);
  buttons.tex.addEventListener('click', saveTex);
  buttons.zip.addEventListener('click', saveZip);
  buttons.pdf.addEventListener('click', savePdf);
  buttons.close.addEventListener('click', closeModal);
  $('cv-letter').addEventListener('click', () => {
    closeModal();
    if (!dialog.open) window.jobDocumentState?.openLetter(window.jobDocumentState.cv?.language || state.language, true);
  });
  buttons.cancel.addEventListener('click', () => state.controller && state.controller.abort());
  dialog.addEventListener('cancel', (event) => { event.preventDefault(); closeModal(); });
  refreshButtons();
})();
