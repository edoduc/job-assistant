/* Statut lu depuis PostgreSQL : la page ne simule jamais une progression. */
(() => {
  const progress = document.getElementById('collection-progress');
  const label = document.getElementById('task-label');
  const detail = document.getElementById('task-detail');
  const bar = document.getElementById('task-bar');
  const result = document.getElementById('task-result');
  const button = document.getElementById('manual-collect');
  const worker = document.getElementById('worker-state');
  const automation = document.getElementById('automation-state');
  let previous = null;
  let firstLoad = true;

  async function refresh() {
    try {
      const response = await fetch('/runs/status', {cache: 'no-store'});
      if (!response.ok) throw new Error('HTTP ' + response.status);
      const state = await response.json();
      worker.textContent = state.worker_online ? 'Worker actif' : 'Worker non détecté';
      automation.textContent = state.automation_enabled ? 'activée' : 'désactivée';
      const task = state.task;
      const running = task && (task.status === 'PENDING' || task.status === 'RUNNING');
      button.disabled = Boolean(running);
      progress.hidden = !running;
      if (running) {
        label.textContent = task.status === 'PENDING' ? 'Collecte en attente du worker' : `Collecte ${task.kind === 'AUTO' ? 'automatique' : 'manuelle'} en cours`;
        detail.textContent = task.source_total
          ? `${task.source_done} / ${task.source_total} source(s) · ${task.current_source || 'enregistrement'}`
          : 'En attente de démarrage';
        bar.style.width = task.source_total
          ? `${Math.round(task.source_done / task.source_total * 100)}%` : '0%';
        result.hidden = true;
      } else if (task) {
        result.hidden = false;
        result.textContent = `Demande #${task.id} : ${task.status}` +
          (task.run_id ? ` · collecte #${task.run_id}` : '') +
          (task.error ? ` · ${task.error}` : '');
        if (!firstLoad && (previous === task.id + ':RUNNING' || previous === task.id + ':PENDING')) {
          window.location.reload();
        }
      }
      previous = task ? task.id + ':' + task.status : null;
      firstLoad = false;
    } catch (_) {
      worker.textContent = 'Statut indisponible';
    }
  }
  void refresh();
  window.setInterval(() => { if (!document.hidden) void refresh(); }, 2500);
})();
