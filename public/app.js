const jobListRoot = document.getElementById('jobs');
const form = document.getElementById('job-form');
const promptInput = document.getElementById('prompt');
const approvalToggle = document.getElementById('approval-toggle');

let jobs = [];
let lastRendered = '';
let pollTimer = null;

function statusLabel(value) {
  return String(value || 'queued')
    .replace(/_/g, ' ')
    .replace(/\b\w/g, (match) => match.toUpperCase());
}

function escapeHtml(value) {
  return String(value ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function safeUrl(value) {
  const url = String(value || '');
  return url.startsWith('/') || url.startsWith('https://') ? escapeHtml(url) : '';
}

function artifactUrl(job, name) {
  return job.modelUrl && job.modelUrl.startsWith('/api/') ? `/api/jobs/${encodeURIComponent(job.id)}/artifacts/${name}` : '';
}

async function fetchJson(url, options = {}) {
  const response = await fetch(url, options);
  if (!response.ok) {
    const errorText = await response.text();
    throw new Error(errorText || `Request failed: ${response.status}`);
  }
  return response.json();
}

async function loadJobs() {
  jobs = await fetchJson('/api/jobs');
  renderJobs();
}

function renderJob(job) {
  const images = Array.isArray(job.renderImages) ? job.renderImages.map(safeUrl).filter(Boolean) : [];
  const renderBlock = images.length
    ? images.map((src) => `<img class="preview-image" src="${src}" alt="Model preview for ${escapeHtml(job.id)}" />`).join('')
    : '<p class="muted">No render previews yet.</p>';

  const modelUrl = safeUrl(job.modelUrl);
  const gcodeUrl = safeUrl(job.gcodeUrl);
  const stepUrl = artifactUrl(job, 'model.step');
  const codeUrl = artifactUrl(job, 'model_code.py');
  const busy = job.status === 'generating';
  const canApprove = ['awaiting_approval', 'failed'].includes(job.status) && modelUrl;
  const canPrint = ['awaiting_approval', 'ready_to_print', 'uploaded', 'failed'].includes(job.status) && modelUrl;
  const canRevise = !['queued', 'generating', 'exporting', 'printing'].includes(job.status);

  return `
    <article class="job-card ${escapeHtml(job.status)}">
      <div class="job-header">
        <div>
          <div class="job-id">${escapeHtml(job.id)}</div>
          <h3>${escapeHtml(statusLabel(job.status))}</h3>
        </div>
        <span class="status-badge">${escapeHtml(job.status)}</span>
      </div>

      <p class="job-prompt">${escapeHtml(job.prompt)}</p>
      <p class="job-summary">${escapeHtml(job.summary || 'Workflow is running.')}</p>

      <div class="render-area">${renderBlock}</div>

      <div class="actions">
        ${modelUrl ? `<button type="button" data-action="view" data-id="${escapeHtml(job.id)}" data-url="${modelUrl}">View in 3D</button>` : ''}
        ${canApprove ? `<button type="button" class="secondary" data-action="approve" data-id="${escapeHtml(job.id)}">Approve</button>` : ''}
        ${canRevise ? `<button type="button" class="secondary" data-action="iterate" data-id="${escapeHtml(job.id)}" ${busy ? 'disabled' : ''}>Request revision</button>` : ''}
        ${canPrint ? `<button type="button" data-action="print" data-id="${escapeHtml(job.id)}">Trigger print</button>` : ''}
      </div>

      <div class="links">
        ${modelUrl ? `<a href="${modelUrl}">Download STL</a>` : ''}
        ${stepUrl ? `<a href="${stepUrl}">Download STEP</a>` : ''}
        ${codeUrl ? `<a href="${codeUrl}">FreeCAD script</a>` : ''}
        ${gcodeUrl ? `<a href="${gcodeUrl}">Download G-code</a>` : ''}
      </div>
    </article>
  `;
}

function renderJobs() {
  const html = jobs.length
    ? jobs.map(renderJob).join('')
    : '<p class="empty">No jobs yet. Submit the first request to begin the workflow.</p>';

  if (html === lastRendered) return;
  lastRendered = html;
  jobListRoot.innerHTML = html;
}

jobListRoot.addEventListener('click', async (event) => {
  const button = event.target.closest('[data-action]');
  if (!button) return;

  const { action, id } = button.dataset;

  try {
    if (action === 'view') {
      const job = jobs.find((entry) => entry.id === id);
      if (window.openModelViewer) {
        window.openModelViewer(button.dataset.url, job ? job.prompt.slice(0, 80) : '3D preview');
      } else {
        alert('The 3D viewer could not load (it needs internet access for three.js).');
      }
      return;
    }

    if (action === 'approve') {
      await fetchJson(`/api/jobs/${id}/approve`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ user: 'web-user' })
      });
    }

    if (action === 'iterate') {
      const revisionPrompt = window.prompt('What should change in the next revision?');
      if (!revisionPrompt) return;

      await fetchJson(`/api/jobs/${id}/iterate`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ prompt: revisionPrompt })
      });
    }

    if (action === 'print') {
      await fetchJson(`/api/jobs/${id}/trigger-print`, { method: 'POST' });
    }

    await loadJobs();
  } catch (error) {
    alert(error.message || 'An error occurred.');
  }
});

form.addEventListener('submit', async (event) => {
  event.preventDefault();

  const prompt = promptInput.value.trim();
  if (!prompt) {
    alert('Please describe the object first.');
    return;
  }

  try {
    await fetchJson('/api/jobs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        prompt,
        requireApproval: approvalToggle.checked,
        approvalMode: approvalToggle.checked ? 'approval' : 'one-shot'
      })
    });

    promptInput.value = '';
    await loadJobs();
  } catch (error) {
    alert(error.message || 'Unable to create the job.');
  }
});

async function startPolling() {
  await loadJobs();
  pollTimer = setInterval(loadJobs, 5000);
}

startPolling();
