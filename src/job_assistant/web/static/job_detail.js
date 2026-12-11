"use strict";
const preview = document.getElementById("offer-preview");
document.getElementById("offer-preview-open")?.addEventListener("click", () => preview?.showModal());
document.getElementById("offer-preview-close")?.addEventListener("click", () => preview?.close());
const deleteDialog = document.getElementById("offer-delete-dialog");
document.getElementById("offer-delete-open")?.addEventListener("click", () => deleteDialog?.showModal());
document.getElementById("offer-delete-close")?.addEventListener("click", () => deleteDialog?.close());
const editDialog = document.getElementById("offer-edit-dialog");
document.getElementById("offer-edit-open")?.addEventListener("click", () => editDialog?.showModal());
document.getElementById("offer-edit-close")?.addEventListener("click", () => editDialog?.close());
document.getElementById("offer-edit-cancel")?.addEventListener("click", () => editDialog?.close());
document.getElementById("offer-source-copy")?.addEventListener("click", async () => {
  const source = document.getElementById("offer-source-data")?.textContent || "";
  const status = document.getElementById("offer-source-copy-status");
  try {
    await navigator.clipboard.writeText(source);
    if (status) status.textContent = "Données copiées.";
  } catch {
    if (status) status.textContent = "Copie impossible dans ce navigateur.";
  }
});
const overlay = document.getElementById("analysis-overlay");
const form = document.getElementById("analysis-request-form");
const jobId = location.pathname.split("/").at(-1);
let active = overlay && !overlay.hidden;
let consecutiveFailures = 0;
function showOverlay() { if (overlay) overlay.hidden = false; document.body.classList.add("analysis-busy"); }
function hideOverlay() { if (overlay) overlay.hidden = true; document.body.classList.remove("analysis-busy"); }
if (active) showOverlay();
form?.addEventListener("submit", () => { showOverlay(); });
async function poll() {
  if (!active) return;
  try {
    const response = await fetch(`/jobs/${encodeURIComponent(jobId)}/analysis-status`, {
      cache: "no-store", credentials: "same-origin"
    });
    if (!response.ok) throw new Error("Statut indisponible");
    const data = await response.json();
    consecutiveFailures = 0;
    if (data.status === "SUCCESS" || data.status === "FAILED" || data.status === "NONE") {
      active = false;
      hideOverlay();
      location.reload();
      return;
    }
  } catch (error) {
    consecutiveFailures += 1;
    if (consecutiveFailures >= 5) {
      active = false;
      hideOverlay();
      window.alert("Impossible de suivre l'analyse. Actualise la page pour vérifier son état.");
      return;
    }
  }
  setTimeout(poll, 2000);
}
if (active) setTimeout(poll, 1000);

const promptDialog = document.getElementById('analysis-prompt-dialog');
const promptForm = document.getElementById('analysis-prompt-form');
const promptSave = document.getElementById('analysis-prompt-save');
const promptFields = promptForm ? [...promptForm.querySelectorAll('textarea')] : [];
const initialPrompts = promptFields.map((element) => element.value);
function syncPromptSave() {
  if (!promptSave) return;
  promptSave.disabled = promptFields.every((element, index) =>
    element.value === initialPrompts[index]);
}
document.getElementById('analysis-prompt-open')?.addEventListener('click', () => {
  promptDialog?.showModal();
});
document.getElementById('analysis-prompt-close')?.addEventListener('click', () => {
  promptDialog?.close();
});
promptFields.forEach((field) => field.addEventListener('input', syncPromptSave));

// Rendu Markdown minimal et sûr : le texte est toujours inséré comme texte, jamais comme HTML.
function appendInline(parent, text) {
  const pattern = /(\*\*[^*]+\*\*|`[^`]+`|\*[^*\s][^*]*\*)/g;
  let last = 0;
  let match;
  while ((match = pattern.exec(text)) !== null) {
    if (match.index > last) parent.append(text.slice(last, match.index));
    const token = match[0];
    const node = document.createElement(
      token.startsWith('**') ? 'strong' : token.startsWith('`') ? 'code' : 'em');
    node.textContent = token.startsWith('**') ? token.slice(2, -2) : token.slice(1, -1);
    parent.append(node);
    last = pattern.lastIndex;
  }
  if (last < text.length) parent.append(text.slice(last));
}

function renderMarkdown(source, target) {
  target.replaceChildren();
  let list = null;
  let paragraph = null;
  for (const raw of source.replace(/\r\n?/g, '\n').split('\n')) {
    const line = raw.trimEnd();
    if (!line.trim()) { list = null; paragraph = null; continue; }
    let found;
    if ((found = /^(#{1,6})\s+(.*)$/.exec(line))) {
      list = null; paragraph = null;
      const heading = document.createElement(`h${Math.min(6, found[1].length + 2)}`);
      appendInline(heading, found[2]);
      target.append(heading);
    } else if (/^\s*([-*_])\1{2,}\s*$/.test(line)) {
      list = null; paragraph = null;
      target.append(document.createElement('hr'));
    } else if ((found = /^\s*(?:([-*+])|(\d+)[.)])\s+(.*)$/.exec(line))) {
      const type = found[1] ? 'UL' : 'OL';
      if (!list || list.tagName !== type) {
        list = document.createElement(type.toLowerCase());
        target.append(list);
      }
      paragraph = null;
      const item = document.createElement('li');
      appendInline(item, found[3]);
      list.append(item);
    } else {
      list = null;
      if (!paragraph) {
        paragraph = document.createElement('p');
        target.append(paragraph);
      } else {
        paragraph.append(document.createElement('br'));
      }
      appendInline(paragraph, line);
    }
  }
}

document.querySelectorAll('[data-md-field]').forEach((field) => {
  const area = field.querySelector('textarea');
  const preview = field.querySelector('[data-md-preview]');
  const tabs = field.querySelector('[data-md-tabs]');
  const buttons = [...field.querySelectorAll('[data-md-mode]')];
  if (!area || !preview || !tabs) return;
  function show(mode) {
    const editing = mode === 'edit';
    if (!editing) renderMarkdown(area.value, preview);
    area.hidden = !editing;
    preview.hidden = editing;
    buttons.forEach((button) =>
      button.setAttribute('aria-pressed', String(button.dataset.mdMode === mode)));
  }
  buttons.forEach((button) => button.addEventListener('click', () => show(button.dataset.mdMode)));
  tabs.hidden = false;
  show('preview');
});

// Les chiffres viennent du tokenizer du modèle, jamais de la longueur du texte.
const context = document.getElementById('analysis-context');
async function refreshContext(edited = false) {
  if (!context) return;
  const jobId = encodeURIComponent(context.dataset.jobId);
  const options = {cache: 'no-store', credentials: 'same-origin'};
  let endpoint = `/jobs/${jobId}/tokens`;
  if (edited) {
    const formData = new FormData(document.getElementById('analysis-prompt-form'));
    options.method = 'POST';
    options.headers = {'Content-Type': 'application/json'};
    options.body = JSON.stringify({
      csrf_token: formData.get('csrf_token'),
      system_prompt: formData.get('system_prompt'),
      user_prompt: formData.get('user_prompt')
    });
  }
  const bar = document.getElementById('analysis-context-bar');
  const legend = document.getElementById('analysis-context-legend');
  const warning = document.getElementById('analysis-context-warning');
  legend.textContent = 'Comptage des tokens en cours…';
  bar.replaceChildren();
  warning.hidden = true;
  try {
    const response = await fetch(endpoint, options);
    if (!response.ok) throw new Error('Comptage indisponible');
    const data = await response.json();
    const caption = document.getElementById('analysis-context-caption');
    if (caption) caption.textContent = `Fenêtre de contexte : ${data.max} tokens`;
    legend.replaceChildren();
    const values = [
      ['Profil', data.parts.Profil, 'context-1'],
      ['Annonce', data.parts.Annonce, 'context-2'],
      ['Instructions', data.parts.Instructions, 'context-3'],
      ['Réponse réservée', data.reserved, 'context-4']
    ];
    for (const [label, amount, css] of values) {
      const valid = Number.isInteger(amount) && amount >= 0;
      const line = document.createElement('span');
      line.className = css;
      line.textContent = `${label} : ${valid ? amount.toLocaleString('fr-FR') + ' tokens' : '—'}`;
      legend.append(line);
      if (valid) {
        const part = document.createElement('span');
        part.className = `context-segment ${css}`;
        part.style.width = `${Math.max(0, Math.min(100, amount / data.max * 100))}%`;
        bar.append(part);
      }
    }
    if (Number.isInteger(data.prompt_total)) {
      const total = document.createElement('span');
      total.className = 'context-remaining';
      total.textContent = `Prompt complet : ${data.prompt_total.toLocaleString('fr-FR')} tokens`;
      legend.append(total);
      const remaining = data.max - data.prompt_total - data.reserved;
      const available = document.createElement('span');
      available.className = 'context-remaining';
      available.textContent = `Disponible : ${Math.max(0, remaining).toLocaleString('fr-FR')} tokens`;
      legend.append(available);
      if (remaining < 0) {
        warning.hidden = false;
        warning.textContent = 'Le prompt et la réponse dépassent la fenêtre configurée.';
      }
    } else {
      warning.hidden = false;
      warning.textContent = data.unavailable
        || 'Comptage exact indisponible pour ce modèle ou ce contexte.';
    }
  } catch (error) {
    legend.textContent = 'Comptage exact indisponible.';
  }
}
if (context) refreshContext();
// Le comptage du prompt enregistré est recalculé au rechargement de la fiche.
