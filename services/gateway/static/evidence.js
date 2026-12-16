// ECHONIX AI — evidence-first views: reliable uploads, transcript versions, playback,
// verified action items, claim-level answers, benchmarks and privacy.
// Loaded after app.js; uses its helpers (api, escapeHtml, modal, badge, formatSeconds).

// ── Theme ──────────────────────────────────────────────────────────────────
function currentTheme() { return document.documentElement.classList.contains('dark') ? 'dark' : 'light' }
function toggleTheme() {
  const next = currentTheme() === 'dark' ? 'light' : 'dark'
  document.documentElement.classList.toggle('dark', next === 'dark')
  localStorage.setItem('theme', next)
  const btn = document.getElementById('theme-toggle')
  if (btn) btn.setAttribute('aria-label', next === 'dark' ? 'Switch to light theme' : 'Switch to dark theme')
}

function ts(value) {
  if (value === null || value === undefined || value < 0) return '—'
  const s = Math.max(0, Math.floor(value))
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = String(s % 60).padStart(2, '0')
  return h ? `${h}:${String(m).padStart(2, '0')}:${sec}` : `${m}:${sec}`
}

function chip(text, tone) { return `<span class="chip chip-${tone || 'neutral'}">${escapeHtml(text)}</span>` }

const STATUS_TONE = {
  agreed: 'ok', proposed: 'info', revised: 'warn', cancelled: 'muted', rejected: 'bad',
  verified: 'ok', partially_verified: 'warn', unverified: 'bad',
  SUPPORTED: 'ok', PARTIALLY_SUPPORTED: 'warn', UNSUPPORTED: 'bad', INSUFFICIENT_EVIDENCE: 'muted', ABSTAINED: 'muted',
  succeeded: 'ok', partial: 'warn', failed: 'bad', running: 'info', queued: 'muted',
  done: 'ok', pending: 'muted', skipped: 'muted',
}

// ── Authenticated audio playback ("listen to the evidence") ───────────────
const audioUrls = {}
let playerStop = null

async function audioUrlFor(meetingId) {
  if (audioUrls[meetingId]) return audioUrls[meetingId]
  const headers = {}
  const key = localStorage.getItem('cfg_api_key')
  if (key) headers['X-API-Key'] = key
  const r = await fetch(`/api/meetings/${meetingId}/audio`, { headers })
  if (!r.ok) throw new Error(r.status === 404 ? 'The original recording is not available for this meeting.' : `Audio unavailable (${r.status})`)
  audioUrls[meetingId] = URL.createObjectURL(await r.blob())
  return audioUrls[meetingId]
}

async function playSpan(meetingId, start, end, label) {
  const bar = ensurePlayerBar()
  const audio = bar.querySelector('audio')
  bar.querySelector('.player-label').textContent = label || `${ts(start)} – ${ts(end)}`
  bar.classList.add('open')
  if (start === null || start === undefined || start < 0) {
    bar.querySelector('.player-label').textContent = 'This evidence has no audio timestamp (typed or imported text).'
    return
  }
  try {
    const url = await audioUrlFor(meetingId)
    if (audio.src !== url) audio.src = url
    if (playerStop) audio.removeEventListener('timeupdate', playerStop)
    audio.currentTime = Math.max(0, start - 0.3)
    playerStop = () => { if (end && audio.currentTime >= end + 0.3) audio.pause() }
    audio.addEventListener('timeupdate', playerStop)
    await audio.play()
  } catch (error) {
    bar.querySelector('.player-label').textContent = error.message
  }
}

function ensurePlayerBar() {
  let bar = document.getElementById('player-bar')
  if (bar) return bar
  bar = document.createElement('div')
  bar.id = 'player-bar'
  bar.className = 'player-bar glass'
  bar.innerHTML = `<span class="eyebrow">Evidence playback</span><span class="player-label"></span>
    <audio controls preload="none"></audio>
    <button class="icon-btn" aria-label="Close player" onclick="closePlayer()">✕</button>`
  document.body.appendChild(bar)
  return bar
}

function closePlayer() {
  const bar = document.getElementById('player-bar')
  if (!bar) return
  bar.querySelector('audio').pause()
  bar.classList.remove('open')
}

function playButton(meetingId, start, end, label) {
  if (start === null || start === undefined || start < 0) return `<span class="chip chip-muted" title="No audio position">no timestamp</span>`
  return `<button class="play-btn" title="Play ${ts(start)}–${ts(end)}" aria-label="Play recording from ${ts(start)} to ${ts(end)}"
    onclick="event.stopPropagation();playSpan('${meetingId}', ${start}, ${end ?? 'null'}, '${escapeHtml(label || '').replace(/'/g, '&#39;')}')">▶ ${ts(start)}</button>`
}

// ── Reliable upload + job tracking ────────────────────────────────────────
async function sha256Hex(file) {
  const buffer = await file.arrayBuffer()
  const digest = await crypto.subtle.digest('SHA-256', buffer)
  return [...new Uint8Array(digest)].map(b => b.toString(16).padStart(2, '0')).join('')
}

function reliableUploadCard(meetingId) {
  return `<div class="card feature-card">
    <div class="eyebrow">Recommended</div>
    <h3 class="card-title">Process a recording with <span class="accent">evidence</span> tracking</h3>
    <p class="muted-text">Resumable, checksum-verified upload. Keeps the original transcript, every correction and exact timestamps. Re-submitting the same file never creates duplicates.</p>
    <div class="form-group"><label for="rel-file">Recording</label><input type="file" id="rel-file" accept="audio/*,video/mp4,video/webm"></div>
    <div class="option-grid">
      <label class="toggle"><input type="checkbox" id="rel-diarize" checked> Separate speakers (local)</label>
      <label class="toggle"><input type="checkbox" id="rel-llm"> LLM correction (guarded)</label>
      <label class="toggle"><input type="checkbox" id="rel-summary"> Summary</label>
      <label class="toggle"><input type="checkbox" id="rel-llm-actions"> LLM action items</label>
    </div>
    <div class="form-group"><label for="rel-terms">Glossary fixes <small>(one per line: wrong = correct)</small></label>
      <textarea id="rel-terms" rows="2" placeholder="North Wind = Northwind"></textarea></div>
    <div class="row"><button class="btn btn-primary" id="rel-submit" onclick="reliableUpload('${meetingId}')">Upload &amp; process <span aria-hidden="true">→</span></button>
      <span id="rel-progress" class="muted-text"></span></div>
    <div id="rel-job" style="margin-top:14px"></div>
  </div>`
}

function parseTerms(text) {
  const out = {}
  text.split('\n').forEach(line => {
    const [wrong, correct] = line.split('=').map(s => (s || '').trim())
    if (wrong && correct) out[wrong] = correct
  })
  return out
}

async function reliableUpload(meetingId) {
  const file = document.getElementById('rel-file').files[0]
  const progress = document.getElementById('rel-progress')
  const button = document.getElementById('rel-submit')
  if (!file) { progress.textContent = 'Choose a recording first.'; return }
  button.disabled = true
  try {
    progress.textContent = 'Computing checksum…'
    const sha256 = await sha256Hex(file)
    const init = await api('POST', '/api/uploads', { meeting_id: meetingId, filename: file.name, size: file.size, sha256 })
    let offset = 0
    const chunk = Math.min(init.chunk_max_bytes, 8 * 1024 * 1024)
    let retries = 0
    while (offset < file.size) {
      progress.textContent = `Uploading ${Math.round(offset / file.size * 100)}%`
      try {
        const res = await apiRaw('PUT', `/api/uploads/${init.upload_id}?offset=${offset}`, file.slice(offset, offset + chunk))
        offset = res.offset
        retries = 0
      } catch (error) {
        if (++retries > 5) throw error
        progress.textContent = `Connection problem — resuming (attempt ${retries})…`
        await new Promise(r => setTimeout(r, 1000 * retries))
        offset = (await api('GET', `/api/uploads/${init.upload_id}`)).offset   // resume where the server is
      }
    }
    progress.textContent = 'Verifying…'
    const done = await api('POST', `/api/uploads/${init.upload_id}/complete`)
    const job = await api('POST', `/api/meetings/${meetingId}/jobs`, {
      audio_ref: done.audio_ref, sha256: done.sha256,
      config: {
        diarize: document.getElementById('rel-diarize').checked,
        llm_correction: document.getElementById('rel-llm').checked,
        summary: document.getElementById('rel-summary').checked,
        llm_actions: document.getElementById('rel-llm-actions').checked,
        terms: parseTerms(document.getElementById('rel-terms').value),
      },
    })
    progress.textContent = job.duplicate_submission ? 'This exact recording and settings were already submitted — showing the existing job.' : 'Processing…'
    trackJob(job.id, 'rel-job')
  } catch (error) {
    progress.innerHTML = `<span class="text-bad">${escapeHtml(error.message)}</span>`
  } finally {
    button.disabled = false
  }
}

async function apiRaw(method, path, blob) {
  const headers = { 'Content-Type': 'application/octet-stream' }
  const key = localStorage.getItem('cfg_api_key')
  if (key) headers['X-API-Key'] = key
  const r = await fetch(path, { method, headers, body: blob })
  const data = await r.json().catch(() => ({}))
  if (!r.ok) throw new Error(typeof data.detail === 'string' ? data.detail : (data.detail?.message || r.statusText))
  return data
}

const STAGE_LABELS = { ingest: 'Verify upload', stt: 'Speech to text', dictionary: 'Glossary fixes', llm_correction: 'LLM correction',
  index: 'Search index', summary: 'Summary', actions: 'Action items' }

function renderJob(job) {
  const stages = Object.entries(STAGE_LABELS).map(([name, label]) => {
    const s = job.stages?.[name] || { status: 'pending' }
    const tone = STATUS_TONE[s.status] || 'muted'
    const detail = s.error ? `<div class="stage-error">${escapeHtml(s.error)}</div>` : ''
    const attempts = s.attempts > 1 ? ` · ${s.attempts} attempts` : ''
    return `<li class="stage stage-${tone}"><span class="stage-dot"></span><div><strong>${label}</strong>
      <small> ${escapeHtml(s.status)}${attempts}${s.interrupted ? ` · recovered after interruption` : ''}</small>${detail}</div></li>`
  }).join('')
  const banner = job.status === 'partial'
    ? `<div class="notice notice-warn"><strong>Partial result.</strong> ${escapeHtml(STAGE_LABELS[job.error_stage] || job.error_stage)} failed; earlier outputs are available and labelled. <button class="btn btn-ghost btn-sm" onclick="resumeJob('${job.id}')">Retry failed stage</button></div>`
    : job.status === 'failed'
      ? `<div class="notice notice-bad"><strong>Failed at ${escapeHtml(STAGE_LABELS[job.error_stage] || job.error_stage || 'unknown stage')}.</strong> ${escapeHtml(job.error || '')} <button class="btn btn-ghost btn-sm" onclick="resumeJob('${job.id}')">Retry</button></div>`
      : ''
  return `<div class="job-card"><div class="row"><span class="eyebrow">Job</span>${chip(job.status, STATUS_TONE[job.status])}
    ${job.submissions > 1 ? chip(`${job.submissions} submissions · 1 job`, 'info') : ''}
    ${job.recoveries ? chip(`recovered ${job.recoveries}×`, 'warn') : ''}</div>${banner}<ol class="stages">${stages}</ol></div>`
}

const jobTimers = {}
function trackJob(jobId, targetId) {
  clearInterval(jobTimers[targetId])
  const tick = async () => {
    try {
      const job = await api('GET', `/api/jobs/${jobId}`)
      const el = document.getElementById(targetId)
      if (!el) { clearInterval(jobTimers[targetId]); return }
      el.innerHTML = renderJob(job)
      if (['succeeded', 'partial', 'failed', 'cancelled'].includes(job.status)) clearInterval(jobTimers[targetId])
    } catch (_) { clearInterval(jobTimers[targetId]) }
  }
  tick()
  jobTimers[targetId] = setInterval(tick, 2000)
}

async function resumeJob(jobId) {
  try { await api('POST', `/api/jobs/${jobId}/resume`); trackJob(jobId, document.getElementById('rel-job') ? 'rel-job' : 'pipeline-jobs') }
  catch (error) { alert(error.message) }
}

async function renderPipelineTab(meetingId) {
  const el = document.getElementById('inner-pipeline')
  el.innerHTML = '<div class="empty"><span class="spinner"></span></div>'
  try {
    const jobs = await api('GET', `/api/meetings/${meetingId}/jobs`)
    el.innerHTML = jobs.length ? `<div id="pipeline-jobs">${jobs.map(renderJob).join('')}</div>`
      : '<div class="empty">No processing jobs yet. Use “Process a recording” on the Audio tab.</div>'
    const active = jobs.find(j => ['queued', 'running'].includes(j.status))
    if (active) trackJob(active.id, 'pipeline-jobs')
  } catch (error) { el.innerHTML = `<div class="notice notice-bad">${escapeHtml(error.message)}</div>` }
}

// ── Evidence transcript: versions, speakers, playback ─────────────────────
async function renderEvidenceTab(meetingId, versionNo) {
  const el = document.getElementById('inner-evidence')
  el.innerHTML = '<div class="empty"><span class="spinner"></span></div>'
  let manifest
  try { manifest = await api('GET', `/api/meetings/${meetingId}/transcript-versions`) }
  catch (_) { el.innerHTML = '<div class="empty">No time-aligned transcript yet. Process a recording to see evidence with timestamps.</div>'; return }
  if (!manifest.versions.length) { el.innerHTML = '<div class="empty">No time-aligned transcript yet.</div>'; return }
  const chosen = versionNo || manifest.versions[manifest.versions.length - 1].version
  const v = await api('GET', `/api/meetings/${meetingId}/transcript-versions/${chosen}`)
  const labels = [...new Set(v.segments.map(s => s.speaker))].filter(l => l && l !== 'UNKNOWN')
  const options = manifest.versions.map(m => `<option value="${m.version}" ${m.version === chosen ? 'selected' : ''}>v${m.version} · ${escapeHtml(m.stage)}${m.partial ? ' (partial)' : ''} · ${m.edit_count} edits${m.rejected_edit_count ? `, ${m.rejected_edit_count} rejected` : ''}</option>`).join('')
  const rows = v.segments.map(s => {
    const speaker = s.speaker_name ? `${escapeHtml(s.speaker_name)} <small>(${escapeHtml(s.speaker)}, named by a person)</small>`
      : s.speaker === 'UNKNOWN' ? '<span class="text-muted">Unknown speaker</span>' : escapeHtml(s.speaker)
    const flags = [
      s.confidence !== null && s.confidence !== undefined && s.confidence < -1 ? chip('low ASR confidence', 'warn') : '',
      (s.flags || []).includes('llm_edit_rejected') ? chip('correction rejected', 'info') : '',
      (s.flags || []).includes('end_time_estimated') ? chip('end time estimated', 'muted') : '',
    ].join('')
    return `<div class="segment"><div class="segment-meta">${playButton(meetingId, s.start, s.end, `${s.speaker_name || s.speaker} · ${ts(s.start)}`)}<span class="segment-speaker">${speaker}</span>${flags}<span class="segment-id">${s.id}</span></div><p>${escapeHtml(s.text)}</p></div>`
  }).join('')
  el.innerHTML = `<div class="toolbar">
      <div class="form-group" style="margin:0;min-width:260px"><label for="ev-version">Transcript version</label><select id="ev-version" onchange="renderEvidenceTab('${meetingId}', +this.value)">${options}</select></div>
      <div class="muted-text">Recording <code>${escapeHtml(v.recording_id.slice(0, 8))}</code> · ${escapeHtml(v.version_id)} · ${v.duration_seconds ? ts(v.duration_seconds) : 'no duration'} · produced by ${escapeHtml(Object.values(v.producer || {}).filter(x => typeof x === 'string').join(', ') || 'n/a')}</div>
      ${labels.length ? `<button class="btn btn-ghost btn-sm" onclick="openSpeakerNames('${meetingId}', ${JSON.stringify(labels).replace(/"/g, '&quot;')})">Name speakers</button>` : ''}
    </div>
    ${labels.length && !v.segments.some(s => s.speaker_name) ? '<div class="notice notice-info">Speakers are anonymous labels from local diarization. Names are only shown after a person assigns them.</div>' : ''}
    <div class="segments">${rows}</div>`
}

function openSpeakerNames(meetingId, labels) {
  const ov = modal(`<h2>Name speakers</h2><p class="muted-text">Listen to a few segments first. Your assignment is saved as a new transcript version; the diarization labels are kept.</p>
    ${labels.map(l => `<div class="form-group"><label>${escapeHtml(l)}</label><input data-label="${escapeHtml(l)}" placeholder="Person's name"></div>`).join('')}
    <div class="modal-footer"><button class="btn btn-ghost" onclick="this.closest('.modal-overlay').remove()">Cancel</button><button class="btn btn-primary" id="save-speakers">Save as new version</button></div>`)
  ov.querySelector('#save-speakers').onclick = async () => {
    const names = {}
    ov.querySelectorAll('input[data-label]').forEach(i => { if (i.value.trim()) names[i.dataset.label] = i.value.trim() })
    try { await api('POST', `/api/meetings/${meetingId}/speakers`, { names }); ov.remove(); renderEvidenceTab(meetingId) }
    catch (error) { alert(error.message) }
  }
}

async function renderCorrectionsTab(meetingId) {
  const el = document.getElementById('inner-corrections')
  el.innerHTML = '<div class="empty"><span class="spinner"></span></div>'
  try {
    const diff = await api('GET', `/api/meetings/${meetingId}/transcript-diff?base=1`)
    const changed = diff.changed_segments.map(c => `<div class="diff-row">${playButton(meetingId, c.start, c.end, c.segment_id)}
        <div><div class="diff-before">${escapeHtml(c.before)}</div><div class="diff-after">${escapeHtml(c.after)}</div>
        ${c.speaker_before !== c.speaker_after ? `<small class="muted-text">speaker: ${escapeHtml(c.speaker_before)} → ${escapeHtml(c.speaker_after)}</small>` : ''}</div></div>`).join('')
    const rejected = diff.rejected_edits.map(e => `<div class="diff-row"><span class="chip chip-bad">rejected</span>
        <div><div class="diff-before">${escapeHtml(e.before)}</div><div class="diff-proposed">${escapeHtml(e.after)}</div>
        <small class="muted-text">${escapeHtml(e.rejection_reason || '')}</small></div></div>`).join('')
    el.innerHTML = `<p class="muted-text">Original speech-to-text (<strong>${escapeHtml(diff.base)}</strong>) compared with <strong>${escapeHtml(diff.target)}</strong>. The original is never modified.</p>
      <h3 class="section-heading">Applied changes <span class="count">${diff.changed_segments.length}</span></h3>${changed || '<div class="empty">No changes.</div>'}
      <h3 class="section-heading">Rejected automatic edits <span class="count">${diff.rejected_edits.length}</span></h3>
      <p class="muted-text">Edits that would have changed a number, date, name or negation, or rewritten too much, are blocked and kept here for review.</p>${rejected || '<div class="empty">None.</div>'}`
  } catch (_) { el.innerHTML = '<div class="empty">No versioned transcript yet.</div>' }
}

// ── Verified action items ─────────────────────────────────────────────────
function renderActionCard(item, meetingId) {
  const owner = item.owner ? `${escapeHtml(item.owner)}${item.owner_source === 'speaker_label' ? ' <small>(speaker label)</small>' : ''}` : '<span class="text-muted">Not established</span>'
  const deadline = item.deadline ? escapeHtml(item.deadline) : '<span class="text-muted">Not stated</span>'
  const history = (item.history || []).map(h => `<li>${chip(h.status, STATUS_TONE[h.status])} <q>${escapeHtml(h.quote || '')}</q></li>`).join('')
  const dissent = (item.disagreement || []).map(d => `<li><strong>${escapeHtml(d.speaker)}</strong>: <q>${escapeHtml(d.quote)}</q></li>`).join('')
  return `<article class="action-card">
    <header>${chip(item.kind === 'decision' ? 'decision' : 'action', 'neutral')}${chip(item.status, STATUS_TONE[item.status])}${chip(item.verification.replace('_', ' '), STATUS_TONE[item.verification])}</header>
    <h3>${escapeHtml(item.task)}</h3>
    <dl><dt>Owner</dt><dd>${owner}</dd><dt>Deadline</dt><dd>${deadline}</dd><dt>Evidence</dt><dd>${playButton(meetingId, item.start_time, item.end_time, item.task)} <q>${escapeHtml(item.quote)}</q></dd></dl>
    ${dissent ? `<div class="notice notice-warn"><strong>Disagreement recorded</strong><ul>${dissent}</ul></div>` : ''}
    ${history ? `<details><summary>History</summary><ul class="history">${history}</ul></details>` : ''}
    ${(item.notes || []).length ? `<details><summary>Verification notes</summary><ul>${item.notes.map(n => `<li>${escapeHtml(n)}</li>`).join('')}</ul></details>` : ''}
  </article>`
}

async function renderMeetingActionsTab(meetingId) {
  const el = document.getElementById('inner-actions')
  el.innerHTML = '<div class="empty"><span class="spinner"></span></div>'
  const items = await api('GET', `/api/meetings/${meetingId}/action-items`).catch(() => [])
  el.innerHTML = items.length ? `<div class="action-grid">${items.map(i => renderActionCard(i, meetingId)).join('')}</div>`
    : '<div class="empty">No verified action items yet. They are extracted when a recording is processed.</div>'
}

async function renderActionItems() {
  const root = document.getElementById('tab-actions')
  const meetings = await api('GET', '/meetings')
  root.innerHTML = `<section class="page-head"><span class="eyebrow">Accountability</span><h2 class="display">Decisions &amp; <span class="accent">actions</span></h2>
    <p class="lede">Every item links to the words that established it. Owners and deadlines appear only when someone actually said them.</p></section>
    <div class="toolbar"><div class="form-group" style="margin:0;min-width:280px"><label for="actions-meeting">Meeting</label>
      <select id="actions-meeting" onchange="loadActionItems()"><option value="">Choose a meeting</option>${meetings.map(m => `<option value="${m.id}">${escapeHtml(m.title)} · ${escapeHtml(m.date)}</option>`).join('')}</select></div>
      <div class="form-group" style="margin:0"><label for="actions-status">Status</label><select id="actions-status" onchange="loadActionItems()"><option value="">All</option>${['agreed', 'proposed', 'revised', 'cancelled', 'rejected'].map(s => `<option>${s}</option>`).join('')}</select></div></div>
    <div id="actions-results"><div class="empty">Choose a meeting.</div></div>`
}

async function loadActionItems() {
  const meeting = document.getElementById('actions-meeting').value
  const status = document.getElementById('actions-status').value
  const out = document.getElementById('actions-results')
  if (!meeting) { out.innerHTML = '<div class="empty">Choose a meeting.</div>'; return }
  const items = (await api('GET', `/api/meetings/${meeting}/action-items`)).filter(i => !status || i.status === status)
  out.innerHTML = items.length ? `<div class="action-grid">${items.map(i => renderActionCard(i, meeting)).join('')}</div>` : '<div class="empty">No matching items.</div>'
}

// ── Claim-level answers ───────────────────────────────────────────────────
function renderRagMessage(message) {
  if (message.role === 'user') return `<div class="message user">${escapeHtml(message.text)}</div>`
  if (message.grounding_status === 'ERROR') return `<div class="message assistant"><div class="notice notice-bad">${escapeHtml(message.text)}</div></div>`
  const claims = (message.claims || []).filter(c => c.status !== 'UNSUPPORTED').map(c => {
    const ev = c.evidence
    const evidence = ev ? `<div class="claim-evidence">${playButton(ev.recording_id, ev.start_time, ev.end_time, `${ev.title || ''} · ${ev.speaker || ''}`)}
        <span class="segment-speaker">${escapeHtml(ev.speaker || 'Unknown speaker')}</span><span class="muted-text">${escapeHtml(ev.title || '')} ${ev.meeting_date ? '· ' + escapeHtml(ev.meeting_date) : ''} · ${escapeHtml(ev.transcript_version || '')}</span>
        <q>${escapeHtml(ev.quote)}</q></div>` : ''
    return `<li class="claim claim-${STATUS_TONE[c.status]}">${chip(c.status === 'SUPPORTED' ? 'supported' : 'partly supported', STATUS_TONE[c.status])} ${escapeHtml(c.text)}${evidence}</li>`
  }).join('')
  const removed = (message.removed_claims || []).length
  const uncertainty = (message.uncertainty || []).map(n => `<li>${escapeHtml(n)}</li>`).join('')
  const body = message.abstained
    ? `<div class="notice notice-info"><strong>Not enough evidence.</strong> ${escapeHtml(message.text)}</div>`
    : claims ? `<ul class="claims">${claims}</ul>` : `<div class="md-body">${safeMarkdown(message.text)}</div>`
  return `<div class="message assistant">${body}
    ${removed ? `<div class="notice notice-warn">${removed} statement(s) were removed because the transcripts did not support them.</div>` : ''}
    ${uncertainty ? `<details class="uncertainty" open><summary>Uncertainty</summary><ul>${uncertainty}</ul></details>` : ''}
    <div class="message-meta">${chip(message.grounding_status || '', STATUS_TONE[message.grounding_status])}<span>${escapeHtml(message.model_used || 'no model')}</span><span>${message.latency_ms || 0} ms</span></div>
    ${(message.citations || []).length ? `<details><summary>Retrieved sources (${message.citations.length})</summary>${message.citations.map(c => `<div class="source-row">${playButton(c.recording_id, c.start_time, c.end_time, c.title)}<strong>${escapeHtml(c.label || '')}</strong> ${escapeHtml(c.title || '')} <small class="muted-text">${escapeHtml(c.speaker || '')} · ${escapeHtml(c.transcript_version || '')}</small></div>`).join('')}</details>` : ''}
  </div>`
}

// ── Benchmarks ───────────────────────────────────────────────────────────
function pct(v) { return v === null || v === undefined ? '—' : `${(v * 100).toFixed(1)}%` }

function statTile(value, label) { return `<div class="stat"><span class="stat-number">${value}</span><span class="stat-label">${label}</span></div>` }

async function renderBenchmarks() {
  const root = document.getElementById('tab-benchmarks')
  root.innerHTML = '<div class="empty"><span class="spinner"></span></div>'
  let data
  try { data = await api('GET', '/api/rag/benchmarks') } catch (error) { root.innerHTML = `<div class="notice notice-bad">${escapeHtml(error.message)}</div>`; return }
  const t = data.transcription?.aggregate?.eval
  const qa = data.qa?.sources
  const act = data.actions?.runs
  const sum = data.summaries?.runs
  const sections = []
  sections.push(`<section class="page-head"><span class="eyebrow">Measured, not claimed</span><h2 class="display">Benchmark <span class="accent">evidence</span></h2>
    <p class="lede">Every number below was produced by the scripts in <code>evaluation/</code> on synthetic, consented recordings. Failures are listed alongside successes.</p></section>`)
  if (t) {
    const rows = Object.entries(t).map(([name, a]) => `<tr><td>${escapeHtml(name)}</td><td>${pct(a.wer)}</td><td>${pct(a.cer_mean)}</td><td>${pct(a.number_error_rate)}</td><td>${pct(a.date_error_rate)}</td><td>${pct(a.name_error_rate)}</td><td>${pct(a.critical_fact_error_rate)}</td><td>${a.corrected ?? '—'}</td><td>${a.introduced ?? '—'}</td></tr>`).join('')
    sections.push(`<div class="card blueprint"><h3 class="card-title">Transcription &amp; correction <small class="muted-text">eval split · ${t.raw?.ref_words ?? ''} reference words</small></h3>
      <div class="stats">${statTile(pct(t.raw?.wer), 'raw word error rate')}${statTile(pct(t.raw?.critical_fact_error_rate), 'raw critical-fact error rate')}${statTile(t.llm?.introduced ?? '—', 'errors introduced by unguarded LLM')}</div>
      <div class="table-wrap"><table><thead><tr><th>Configuration</th><th>WER</th><th>CER</th><th>Numbers</th><th>Dates</th><th>Names</th><th>Critical facts</th><th>Fixed</th><th>Introduced</th></tr></thead><tbody>${rows}</tbody></table></div></div>`)
  }
  if (qa) {
    const rows = Object.entries(qa).map(([name, s]) => { const m = s.summary; return `<tr><td>${escapeHtml(name)}</td><td>${pct(m.retrieval_recall_at_k)}</td><td>${pct(m.answer_correct)}</td><td>${pct(m.unanswerable_abstention)}</td><td>${pct(m.false_abstention)}</td><td>${pct(m.evidence_accuracy)}</td><td>${pct(m.unsupported_claim_rate)}</td><td>${m.latency_ms.median} ms</td></tr>` }).join('')
    const failures = Object.entries(qa).flatMap(([name, s]) => s.questions.filter(q => !['correct', 'correct_abstention'].includes(q.outcome)).map(q => `<li>${chip(name, 'neutral')} ${chip(q.outcome.replace('_', ' '), 'bad')} <strong>${escapeHtml(q.id)}</strong> ${escapeHtml(q.question)}</li>`)).join('')
    sections.push(`<div class="card"><h3 class="card-title">Question answering <small class="muted-text">${data.qa.model} · top-${data.qa.top_k}</small></h3>
      <div class="table-wrap"><table><thead><tr><th>Transcript</th><th>Evidence recall@k</th><th>Correct</th><th>Abstains on unanswerable</th><th>False abstention</th><th>Evidence accuracy</th><th>Unsupported claims</th><th>Median latency</th></tr></thead><tbody>${rows}</tbody></table></div>
      <details><summary>Failed questions</summary><ul class="failures">${failures || '<li>None</li>'}</ul></details></div>`)
  }
  if (act) {
    const rows = Object.entries(act).map(([name, r]) => { const m = r.summary; return `<tr><td>${escapeHtml(name)}</td><td>${pct(m.recall)}</td><td>${pct(m.precision)}</td><td>${pct(m.owner_accuracy)}</td><td>${pct(m.deadline_accuracy)}</td><td>${pct(m.status_accuracy)}</td><td>${m.invented_owners}</td><td>${m.invented_deadlines}</td><td>${m.suggestions_promoted_to_agreed}</td></tr>` }).join('')
    sections.push(`<div class="card"><h3 class="card-title">Action items &amp; decisions</h3><div class="table-wrap"><table><thead><tr><th>Run</th><th>Recall</th><th>Precision</th><th>Owner</th><th>Deadline</th><th>Status</th><th>Invented owners</th><th>Invented deadlines</th><th>Suggestions promoted</th></tr></thead><tbody>${rows}</tbody></table></div></div>`)
  }
  if (sum) {
    const rows = Object.entries(sum).map(([name, r]) => { const m = r.summary; return `<tr><td>${escapeHtml(name)}</td><td>${pct(m.preserved)}</td><td>${pct(m.omitted)}</td><td>${pct(m.contradicted)}</td><td>${m.unsupported_tokens_vs_reference}</td><td>${m.mean_words}</td></tr>` }).join('')
    sections.push(`<div class="card"><h3 class="card-title">Summary factuality</h3><div class="table-wrap"><table><thead><tr><th>Run</th><th>Facts preserved</th><th>Omitted</th><th>Contradicted</th><th>Unsupported tokens</th><th>Words</th></tr></thead><tbody>${rows}</tbody></table></div></div>`)
  }
  if (sections.length === 1) sections.push('<div class="empty">No benchmark has been run yet. See REPRODUCIBILITY.md.</div>')
  root.innerHTML = `<div class="page">${sections.join('')}</div>`
}

// ── Privacy panel (appended to Settings) ─────────────────────────────────
async function renderPrivacyPanel() {
  const host = document.getElementById('tab-settings')
  if (!host || document.getElementById('privacy-panel')) return
  const panel = document.createElement('div')
  panel.id = 'privacy-panel'
  panel.className = 'card'
  panel.innerHTML = `<h3 class="card-title">Access &amp; <span class="accent">privacy</span></h3>
    <div class="form-group"><label for="cfg-api-key">API key <small>(only if the server sets API_KEY; stored in this browser)</small></label>
      <input id="cfg-api-key" type="password" autocomplete="off" value="${escapeHtml(localStorage.getItem('cfg_api_key') || '')}" onchange="localStorage.setItem('cfg_api_key', this.value.trim())"></div>
    <div id="privacy-where"><span class="spinner"></span></div>`
  host.appendChild(panel)
  try {
    const p = await api('GET', '/api/privacy/processing')
    const rows = Object.entries(p).filter(([, v]) => v && typeof v === 'object').map(([k, v]) => `<tr><td>${escapeHtml(k.replace(/_/g, ' '))}</td><td>${escapeHtml(v.component)}</td><td>${v.location.includes('EXTERNAL') || v.location.startsWith('external') ? chip(v.location, 'warn') : chip(v.location, 'ok')}</td></tr>`).join('')
    document.getElementById('privacy-where').innerHTML = `<div class="table-wrap"><table><thead><tr><th>Component</th><th>Engine</th><th>Where data goes</th></tr></thead><tbody>${rows}</tbody></table></div>
      <p class="muted-text">Authentication ${p.auth_required ? 'is required' : '<strong>is off</strong> (set API_KEY on the server)'} · Retention: ${p.retention_days ? p.retention_days + ' days' : 'until deleted'}</p>`
  } catch (error) { document.getElementById('privacy-where').textContent = error.message }
}
