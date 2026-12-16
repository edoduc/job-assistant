"use strict";
// Only loaded by the demo stack in recording mode. No backend requests or
// changes to job analyses. The PDF library is scoped to this browser tab.
(() => {
  const prefix = 'job-assistant.demo-pdf.v1.';
  const jobId = () => document.getElementById('document-tasks')?.dataset.jobId;
  const memory = new Map();
  let storageWarning = false;
  let library = null, previewUrl = null;

  function remember(kind, result, basename) {
    const id = jobId();
    if (!id || !['cv', 'letter'].includes(kind) || !result.conform || !result.pdf_base64) return;
    const key = `${prefix}${id}.${kind}`;
    const entry = {
      name: `${basename || kind}.pdf`, kind, pdf: result.pdf_base64,
    };
    memory.set(key, entry);
    try {
      sessionStorage.setItem(key, JSON.stringify(entry));
      memory.delete(key);
    } catch (_) {
      // Do not silently leave a stale PDF under the same name if the quota is exceeded.
      try { sessionStorage.removeItem(key); } catch (_) { /* storage disabled */ }
      if (!storageWarning) {
        window.alert("Le stockage de session est indisponible ou saturé. " +
          "Enregistre le PDF depuis la fenêtre de génération avant de quitter cette page.");
      }
      storageWarning = true;
    }
  }
  function entries() {
    const result = new Map();
    try {
      for (let i = 0; i < sessionStorage.length; i++) {
        const key = sessionStorage.key(i);
        if (key?.startsWith(prefix)) {
          try { result.set(key, JSON.parse(sessionStorage.getItem(key))); } catch (_) { /* invalid */ }
        }
      }
    } catch (_) { storageWarning = true; }
    for (const [key, value] of memory) result.set(key, value);
    const id = jobId();
    return [...result].filter(([key, value]) => (!id || key.startsWith(`${prefix}${id}.`)) &&
      typeof value?.pdf === 'string' && typeof value.name === 'string');
  }
  function blob(entry) {
    return new Blob([Uint8Array.from(atob(entry.pdf), c => c.charCodeAt(0))], {type:'application/pdf'});
  }
  function element(tag, text, className) {
    const el = document.createElement(tag);
    if (text) el.textContent = text;
    if (className) el.className = className;
    return el;
  }
  function button(text, fn) {
    const el = element('button', text, 'secondary');
    el.type = 'button'; el.addEventListener('click', fn); return el;
  }
  function clearPreview() {
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    previewUrl = null;
    library?.querySelector('iframe')?.removeAttribute('src');
  }
  function showLibrary() {
    stop(true);
    if (!library) {
      library = element('dialog', '', 'offer-preview demo-pdf-library');
      library.setAttribute('aria-label', 'PDF du tournage');
      library.addEventListener('close', clearPreview);
      document.body.append(library);
    }
    clearPreview();
    library.replaceChildren();
    const header = element('div', '', 'offer-preview-header');
    header.append(element('h2', 'PDF du tournage'), button('Fermer', () => library.close()));
    library.append(header, element('p', 'Derniers PDF conformes de cet onglet. Aucun nouveau calcul.', 'muted small'));
    const saved = entries();
    if (storageWarning) {
      library.append(element('p', 'Stockage limité : certains PDF ne sont disponibles que sur la page courante. Télécharge-les avant de quitter cette page.', 'context-warning'));
    }
    if (!saved.length) library.append(element('p', 'Aucun PDF enregistré dans cet onglet.'));
    const frame = element('iframe');
    frame.title = 'Aperçu du PDF enregistré'; frame.hidden = true;
    for (const [, entry] of saved) {
      const row = element('div', '', 'cv-actions');
      row.append(element('strong', entry.name), button('Afficher', () => {
        clearPreview();
        previewUrl = URL.createObjectURL(blob(entry));
        frame.src = `${previewUrl}#page=1&view=FitH`; frame.hidden = false;
      }), button('Télécharger', () => {
        const url = URL.createObjectURL(blob(entry));
        const link = element('a'); link.href = url; link.download = entry.name;
        document.body.append(link); link.click(); link.remove();
        setTimeout(() => URL.revokeObjectURL(url), 10000);
      }));
      library.append(row);
    }
    if (saved.length) library.append(frame, button('Effacer les PDF de cet onglet', () => {
      for (const [key] of saved) {
        memory.delete(key);
        try { sessionStorage.removeItem(key); } catch (_) { /* storage disabled */ }
      }
      showLibrary();
    }));
    if (!library.open) library.showModal();
  }

  // Scroll continuously using animation frames. Maintain a fractional position
  // independently of scrollTop rounding and ease velocity at start/stop.
  let speed = 180, desired = 0, velocity = 0, target = null, modal = null;
  let raf = 0, previousTime = null, position = 0;
  function currentModal() {
    return document.activeElement?.closest('dialog:modal') ||
      Array.from(document.querySelectorAll('dialog:modal')).at(-1) || null;
  }
  function scrollTarget(dialog) {
    if (dialog) return dialog;
    return document.scrollingElement;
  }
  function stop(immediate = false) {
    desired = 0;
    if (immediate) {
      cancelAnimationFrame(raf);
      raf = 0; velocity = 0; target = null; modal = null; previousTime = null;
    }
  }
  function blocked() {
    return document.hidden || Boolean(document.querySelector('#analysis-overlay:not([hidden])'));
  }
  function tick(now) {
    if (!target || blocked() || currentModal() !== modal || !target.isConnected) {
      stop(true); return;
    }
    const dt = previousTime === null ? 0 : Math.min((now - previousTime) / 1000, 0.05);
    previousTime = now;
    const goal = desired * speed;
    const maxDelta = 900 * dt;
    velocity += Math.max(-maxDelta, Math.min(maxDelta, goal - velocity));
    const max = Math.max(0, target.scrollHeight - target.clientHeight);
    position = Math.max(0, Math.min(max, position + velocity * dt));
    target.scrollTo({top: position, behavior: 'instant'});
    if ((position === 0 && velocity < 0) || (position === max && velocity > 0) ||
        (desired === 0 && Math.abs(velocity) < 0.01)) {
      stop(true); return;
    }
    raf = requestAnimationFrame(tick);
  }
  function start(direction) {
    if (blocked()) return;
    if (desired === direction) { stop(); return; }
    const nextModal = currentModal();
    const next = scrollTarget(nextModal);
    if (!next || next.scrollHeight <= next.clientHeight) return;
    if (target !== next) {
      stop(true); target = next; modal = nextModal; position = target.scrollTop;
    }
    desired = direction;
    if (!raf) raf = requestAnimationFrame(tick);
  }
  const faster = () => { speed = Math.min(480, speed + 30); };
  const slower = () => { speed = Math.max(60, speed - 30); };
  document.addEventListener('keydown', event => {
    if (event.ctrlKey || event.metaKey || event.repeat || event.isComposing) return;
    const legacy = event.altKey && event.shiftKey;
    if (!legacy && (event.altKey || event.shiftKey && event.key !== '+')) return;
    // Avoid Windows' Alt+Shift input-language shortcut and browser shortcuts:
    // J/K/L (up/stop/down), +/- (speed), D (PDFs) work without modifiers.
    // Never capture plain letters or +/- while the user is editing a field.
    const focused = event.target;
    if (!legacy && focused instanceof Element &&
        (focused.closest('input, textarea, select, [role="textbox"]') ||
         focused.isContentEditable)) return;
    const action = legacy ? {
      ArrowDown: () => start(1), ArrowUp: () => start(-1), Space: () => stop(),
      ArrowRight: faster, ArrowLeft: slower, KeyD: showLibrary,
    }[event.code] : {
      j: () => start(-1), k: () => stop(), l: () => start(1),
      '+': faster, '-': slower, d: showLibrary,
    }[event.key.toLowerCase()];
    if (action) { event.preventDefault(); action(); }
  }, {capture: true});
  for (const type of ['wheel', 'touchstart', 'pointerdown']) {
    document.addEventListener(type, () => stop(true), {capture:true, passive:true});
  }
  window.addEventListener('blur', () => stop(true));
  window.addEventListener('pagehide', () => stop(true));
  document.addEventListener('visibilitychange', () => stop(true));
  window.jobAssistantRecording = {remember};
})();
