"use strict";
// Génération du CV : modale LaTeX + aperçu PDF. Tout texte reçu est inséré via textContent.
(() => {
  const $ = (id) => document.getElementById(id);
  const openButton = $('cv-open');
  const dialog = $('cv-dialog');
  if (!openButton || !dialog) return;

  const languageDialog = $('cv-language-dialog');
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
    if (window.jobAssistantRecording) {
      items = items.length && tone === "ko" ? ["Détails techniques masqués pendant le tournage."] : [];
    }
    for (const text of items) {
      const item = document.createElement('li');
      item.textContent = text;
      if (tone) item.className = tone;
      messages.append(item);
    }
    messages.hidden = items.length === 0;
  }

  function refreshButtons() {
    const ready = state.hasContent && !state.busy;
    buttons.recompile.disabled = !ready;
    buttons.tex.disabled = !ready;
    buttons.zip.disabled = !ready;
    buttons.pdf.disabled = !ready;
    buttons.close.disabled = false;
    $('cv-letter').disabled = !ready || !window.jobDocumentState?.cv;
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
    if (!response.ok) throw new Error((data && data.detail) || `Erreur ${response.status}`);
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
    state.compiled = null;
    if (result.pdf_base64) {
      const blob = pdfBlob(result.pdf_base64);
      state.compiled = {tex, blob, conform: Boolean(result.conform)};
      window.jobAssistantRecording?.remember("cv", result, state.basename);
      // L’URL HTTP nommée donne au visionneur natif le même nom que l’export.
      if (!result.preview_url) state.previewUrl = URL.createObjectURL(blob);
      const url = result.preview_url || state.previewUrl;
      // A PDF Open Parameters hint; the browser's native viewer may ignore it.
      preview.src = window.jobAssistantDemo ? url.split('#')[0] + '#page=1&view=FitH' : url;
      previewNote.textContent = '';
    } else {
      previewNote.textContent = 'Aucun aperçu : corrige le code LaTeX puis recompile.';
    }
    statusLine.textContent = describe(result);
    statusLine.className = `cv-status ${result.conform ? 'ok' : 'ko'}`;
    showMessages(notes, 'ko');
    logBox.textContent = [...(result.steps || []), result.log || ''].filter(Boolean).join('\n\n');
    details.hidden = !logBox.textContent;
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
      const result = await post('compile', {tex});
      applyResult(result, tex);
    } catch (error) {
      showMessages([error.message], 'ko');
    } finally {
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
    if (state.busy && state.controller) state.controller.abort();
    if (isDirty() && !window.confirm('Des modifications du LaTeX ne sont pas enregistrées. Fermer quand même ?')) {
      return;
    }
    dialog.close();
  }

  async function generate(language) {
    if (isDirty() && !window.confirm(
      'Générer un nouveau CV écrasera les modifications non enregistrées du LaTeX. Continuer ?')) {
      return;
    }
    state.language = language;
    $('cv-title').textContent = `CV personnalisé (${labels[language]})`;
    if (!dialog.open) dialog.showModal();
    state.controller = new AbortController();
    statusLine.textContent = '';
    showMessages([]);
    setBusy(true, 'Génération du CV en cours (modèle, mise en page, compilation)…');
    try {
      const result = await post('generate', {language, prompts: window.jobDocumentState?.prompts('cv') || {}}, state.controller.signal);
      state.basename = result.basename || 'cv';
      if (window.jobDocumentState) {
        window.jobDocumentState.cv = {content: result.cv_content, language};
        window.jobDocumentState.refresh('letter');
        window.jobDocumentState.refresh('cv', {language});
      }
      state.hasContent = true;
      source.value = result.tex;
      state.savedTex = result.tex;
      workspace.hidden = false;
      applyResult(result, result.tex);
      const debugTrace = window.jobAssistantRecording ? null : result.generation_metadata?.debug_trace;
      debugDetails.hidden = !debugTrace;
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
        usage.push(`CV estimé $${Number(metadata.cost_usd_estimate).toFixed(5)} USD`);
      }
      if (metadata.candidature_cost_usd_estimate !== null &&
          metadata.candidature_cost_usd_estimate !== undefined) {
        const partial = metadata.candidature_cost_complete ? '' : ' (partiel)';
        usage.push(
          `Candidature estimée $${Number(metadata.candidature_cost_usd_estimate).toFixed(5)} USD${partial}`
        );
      }
      usageLine.textContent = !window.jobAssistantRecording && usage.length ? `${metadata.model || ''} · ${usage.join(' · ')}` : '';
      usageLine.hidden = Boolean(window.jobAssistantRecording) || usage.length === 0;
      const notices = [...(result.notices || [])];
      if (result.error) notices.unshift(result.error);
      showMessages([...notices, ...(result.errors || []), ...(result.warnings || [])],
        result.conform ? '' : 'ko');
    } catch (error) {
      const aborted = error && error.name === 'AbortError';
      showMessages([aborted ? 'Génération annulée.' : error.message], 'ko');
      if (!state.hasContent) {
        workspace.hidden = true;
        statusLine.textContent = '';
      }
    } finally {
      state.controller = null;
      setBusy(false);
    }
  }

  openButton.addEventListener('click', () => languageDialog.showModal());
  $('cv-language-cancel').addEventListener('click', () => languageDialog.close());
  languageDialog.querySelectorAll('[data-cv-language]').forEach((button) => {
    button.addEventListener('click', () => {
      languageDialog.close();
      generate(button.dataset.cvLanguage);
    });
  });
  source.addEventListener('input', markStale);
  buttons.recompile.addEventListener('click', recompile);
  buttons.tex.addEventListener('click', saveTex);
  buttons.zip.addEventListener('click', saveZip);
  buttons.pdf.addEventListener('click', savePdf);
  buttons.close.addEventListener('click', closeModal);
  $('cv-letter').addEventListener('click', () => {
    closeModal();
    if (!dialog.open) window.jobDocumentState?.openLetter(window.jobDocumentState.cv?.language || state.language);
  });
  buttons.cancel.addEventListener('click', () => state.controller && state.controller.abort());
  dialog.addEventListener('cancel', (event) => { event.preventDefault(); closeModal(); });
  refreshButtons();
})();
