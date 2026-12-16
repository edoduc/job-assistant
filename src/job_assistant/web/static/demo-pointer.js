"use strict";
// Recording-only pointer. Loaded exclusively by the demo stack.
(() => {
  window.jobAssistantDemo = true;
  const style = document.createElement('style');
  style.textContent = `
    html.demo-pointer-active, html.demo-pointer-active * { cursor: none !important; }
    .demo-pointer-layer {
      position: fixed; inset: 0; pointer-events: none !important;
      z-index: 2147483647; overflow: visible; user-select: none;
    }
    .demo-pointer-layer *, .demo-pointer-dot, .demo-pointer-wave { pointer-events: none !important; }
    .demo-pointer-dot, .demo-pointer-wave {
      position: absolute; left: 0; top: 0; border-radius: 50%;
      box-sizing: border-box; translate: -50% -50%;
    }
    .demo-pointer-dot {
      width: 15px; height: 15px; background: #13a5ba; border: 2px solid white;
      box-shadow: 0 0 0 1px #0e7490, 0 2px 6px #19344f55;
      opacity: 0; transition: opacity .16s ease;
    }
    .demo-pointer-dot.visible { opacity: 1; }
    .demo-pointer-wave {
      width: 18px; height: 18px; border: 2.5px solid #13a5ba;
      animation: demo-pointer-wave .48s ease-out forwards;
    }
    @keyframes demo-pointer-wave { from { transform: scale(1); opacity: 1; }
      to { transform: scale(4); opacity: 0; } }
  `;
  document.head.append(style);
  const layer = document.createElement('div');
  layer.className = 'demo-pointer-layer';
  layer.setAttribute('aria-hidden', 'true');
  const dot = document.createElement('span');
  dot.className = 'demo-pointer-dot';
  layer.append(dot);
  document.body.append(layer);
  const key = 'job-assistant.demo-pointer.v1';
  let enabled = true;
  try { enabled = sessionStorage.getItem(key) !== 'off'; } catch (_) { /* optional */ }
  let timer;
  function hide() { clearTimeout(timer); dot.classList.remove('visible'); }
  function apply() {
    document.documentElement.classList.toggle('demo-pointer-active', enabled);
    if (!enabled) {
      hide();
      layer.querySelectorAll('.demo-pointer-wave').forEach(wave => wave.remove());
    }
  }
  function position(event) {
    // Native modal dialogs occupy the browser's top layer; move the overlay
    // inside the actual dialog under the pointer. Neither the overlay nor its
    // children can receive clicks, focus or pointer events.
    const parent = event.target instanceof Element && event.target.closest('dialog[open]');
    const host = parent || document.body;
    if (layer.parentElement !== host) {
      layer.querySelectorAll('.demo-pointer-wave').forEach(wave => wave.remove());
      host.append(layer);
    }
    // Fixed positioning is relative to the viewport in the current dialogs.
    const rect = layer.getBoundingClientRect();
    const x = event.clientX - rect.left, y = event.clientY - rect.top;
    dot.style.left = `${x}px`;
    dot.style.top = `${y}px`;
    dot.classList.add('visible');
    clearTimeout(timer);
    timer = setTimeout(hide, 1800);
    return {x, y};
  }
  document.addEventListener('pointermove', event => {
    if (enabled && event.pointerType === 'mouse') position(event);
  }, {capture: true, passive: true});
  document.addEventListener('pointerdown', event => {
    if (!enabled || event.pointerType !== 'mouse' || event.button !== 0) return;
    const {x, y} = position(event);
    const wave = document.createElement('span');
    wave.className = 'demo-pointer-wave';
    wave.style.left = `${x}px`;
    wave.style.top = `${y}px`;
    layer.append(wave);
    wave.addEventListener('animationend', () => wave.remove(), {once: true});
    setTimeout(() => wave.remove(), 600);
  }, {capture: true, passive: true});
  document.addEventListener('pointerout', event => {
    if (!event.relatedTarget || event.relatedTarget instanceof HTMLIFrameElement) hide();
  }, {capture: true, passive: true});
  window.addEventListener('blur', hide);
  document.addEventListener('visibilitychange', hide);
  document.addEventListener('keydown', event => {
    if (event.altKey && event.shiftKey && event.code === 'KeyP' && !event.repeat) {
      enabled = !enabled;
      try { sessionStorage.setItem(key, enabled ? 'on' : 'off'); } catch (_) { /* optional */ }
      apply();
      event.preventDefault();
    }
  });
  apply();
})();
