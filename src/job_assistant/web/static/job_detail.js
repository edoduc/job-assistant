"use strict";
const preview = document.getElementById("offer-preview");
document.getElementById("offer-preview-open")?.addEventListener("click", () => preview?.showModal());
document.getElementById("offer-preview-close")?.addEventListener("click", () => preview?.close());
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
    document.querySelectorAll('[data-step-tokens]').forEach((element) => {
      const step = data.steps?.[Number(element.dataset.stepTokens)];
      element.textContent = step && Number.isInteger(step.prompt_total)
        ? `${step.prompt_total.toLocaleString('fr-FR')} tokens` : '—';
    });
    const caption = document.getElementById('analysis-context-caption');
    if (caption) {
      caption.textContent = data.heaviest_step
        ? `Fenêtre de contexte : ${data.max} tokens · jauge : ${data.heaviest_step.split(' (')[0]}`
        : `Fenêtre de contexte : ${data.max} tokens`;
    }
    legend.replaceChildren();
    const values = [
      ['Profil', data.parts.Profil, 'context-1'],
      ['Annonce', data.parts.Annonce, 'context-2'],
      ['Instructions', data.parts.Instructions, 'context-3'],
      ['Réponse réservée', data.reserved, 'context-4']
    ];
    for (const [label, amount, css] of values) {
      // Une étape sans annonce ou sans profil ne renvoie pas la rubrique correspondante.
      if (amount === undefined) continue;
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
