const API = ''  // same origin

// ── Server info (loaded once at startup) ───────────────────────────────────
let serverInfo = null
async function loadServerInfo() {
  try { serverInfo = await fetch(API + '/info').then(r => r.ok ? r.json() : null) }
  catch (_) { serverInfo = null }
  return serverInfo
}

// ── Config (localStorage) ──────────────────────────────────────────────────
function getCfg() {
  const tempStr      = localStorage.getItem('cfg_llm_temperature')
  const topPStr      = localStorage.getItem('cfg_llm_top_p')
  const maxTokensStr = localStorage.getItem('cfg_llm_max_tokens')
  return {
    stt_url: localStorage.getItem('cfg_stt_url') || '',
    llm_base_url: localStorage.getItem('cfg_llm_url') || '',
    llm_model: localStorage.getItem('cfg_llm_model') || '',
    llm_api_key: localStorage.getItem('cfg_llm_key') || '',
    llm_temperature: tempStr !== null && tempStr !== '' ? parseFloat(tempStr) : null,
    llm_top_p: topPStr !== null && topPStr !== '' ? parseFloat(topPStr) : null,
    llm_max_tokens: maxTokensStr !== null && maxTokensStr !== '' ? parseInt(maxTokensStr) : null,
  }
}

// ── Utilities ──────────────────────────────────────────────────────────────
async function api(method, path, body, isForm) {
  const opts = { method, headers: {} }
  if (body && !isForm) { opts.headers['Content-Type'] = 'application/json'; opts.body = JSON.stringify(body) }
  if (body && isForm) opts.body = body
  const r = await fetch(API + path, opts)
  if (r.status === 204) return null
  const data = await r.json().catch(() => ({}))
  if (!r.ok) throw new Error(data.detail || r.statusText)
  return data
}

function fmtTime(iso) {
  const s = iso.endsWith('Z') ? iso : iso + 'Z'
  return new Date(s).toLocaleString('en-US', { hour12: false })
}

function badge(status) {
  return `<span class="badge badge-${status}">${status}</span>`
}

function modal(html, onClose) {
  const ov = document.createElement('div')
  ov.className = 'modal-overlay'
  ov.innerHTML = `<div class="modal">${html}</div>`
  ov.addEventListener('click', e => { if (e.target === ov) { ov.remove(); onClose?.() } })
  document.body.appendChild(ov)
  return ov
}

function showTab(name) {
  const tabs = ['meetings','rag','actions','benchmarks','prompts','aggregations','settings']
  tabs.forEach(t => {
    document.getElementById(`tab-${t}`).style.display = t === name ? '' : 'none'
  })
  document.querySelectorAll('.tab-btn').forEach((b,i) => {
    b.classList.toggle('active', tabs[i] === name)
  })
  if (name === 'meetings') renderMeetings()
  if (name === 'rag') renderRagChat()
  if (name === 'actions') renderActionItems()
  if (name === 'benchmarks') renderBenchmarks()
  if (name === 'prompts') renderPrompts()
  if (name === 'aggregations') renderAggregations()
  if (name === 'settings') renderSettings()
}

function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>'"]/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;',"'":'&#39;','"':'&quot;'}[char]))
}

// Preserve Markdown syntax while treating any embedded HTML as plain text.
function safeMarkdown(value) {
  const escaped = escapeHtml(value)
  return window.marked ? marked.parse(escaped) : escaped
}

function formatSeconds(value) {
  if (value === null || value === undefined) return ''
  const seconds = Math.max(0, Math.floor(value))
  const m = Math.floor(seconds / 60)
  const s = String(seconds % 60).padStart(2, '0')
  return `${m}:${s}`
}

function watchTask(taskId, onUpdate) {
  const es = new EventSource(`${API}/tasks/${taskId}/stream`)
  es.onmessage = e => {
    const task = JSON.parse(e.data)
    onUpdate(task)
    if (['done','failed','cancelled'].includes(task.status)) es.close()
  }
  es.onerror = () => es.close()
  return es
}

// ── Meetings Tab ───────────────────────────────────────────────────────────
let selectedMeeting = null
let meetingsById = {}
let promptsById = {}
const transcriptTextByMeeting = {}

async function renderMeetings() {
  const el = document.getElementById('tab-meetings')
  el.innerHTML = '<div class="panel"><div class="panel-left" id="meeting-list"></div><div class="panel-right" id="meeting-detail"><div class="empty">Select a meeting or create a new one</div></div></div>'
  await loadMeetingList()
}

async function loadMeetingList() {
  const el = document.getElementById('meeting-list')
  const meetings = await api('GET', '/meetings')
  meetingsById = Object.fromEntries(meetings.map(m => [m.id, m]))
  el.innerHTML = `
    <div class="row" style="margin-bottom:12px">
      <span class="section-title" style="flex:1">Meetings</span>
      <button class="btn btn-primary btn-sm" onclick="openCreateMeeting()">+ New</button>
    </div>
    ${meetings.length ? meetings.map(m => `
      <div class="meeting-item ${selectedMeeting?.id === m.id ? 'active' : ''}" onclick="selectMeetingById('${m.id}')">
        <h3>${escapeHtml(m.title)}</h3>
        <small>${escapeHtml(m.date)} · ${escapeHtml(m.language)}</small>
      </div>`).join('') : '<div class="empty">No meetings yet</div>'}
  `
}

function selectMeetingById(meetingId) {
  const meeting = meetingsById[meetingId]
  if (meeting) selectMeeting(meeting)
}

function openCreateMeeting() {
  const ov = modal(`
    <h2>New Meeting</h2>
    <div class="form-group"><label>Title (optional)</label><input id="m-title" placeholder="Automatically named from the date"></div>
    <div class="form-group"><label>Date (optional)</label><input id="m-date" type="date"></div>
    <div class="form-group"><label>Language</label>
      <select id="m-lang"><option value="en">English</option><option value="zh">Mandarin Chinese</option></select>
    </div>
    <div class="modal-footer">
      <button class="btn btn-outline" onclick="this.closest('.modal-overlay').remove()">Cancel</button>
      <button class="btn btn-primary" onclick="createMeeting()">Create</button>
    </div>
  `)
}

async function createMeeting() {
  const title = document.getElementById('m-title').value.trim() || null
  const date = document.getElementById('m-date').value || null
  const language = document.getElementById('m-lang').value
  try {
    const m = await api('POST', '/meetings', { title, date, language })
    document.querySelector('.modal-overlay')?.remove()
    selectedMeeting = m
    await loadMeetingList()
    selectMeeting(m)
  } catch(e) { alert(e.message) }
}

async function selectMeeting(m) {
  selectedMeeting = m
  await loadMeetingList()
  const el = document.getElementById('meeting-detail')
  el.innerHTML = renderMeetingDetail(m)
  loadMeetingDetail(m.id)
}

function renderMeetingDetail(m) {
  return `
    <div class="row" style="margin-bottom:16px">
      <div style="flex:1">
        <h2 style="font-size:18px">${escapeHtml(m.title)}</h2>
        <small style="color:var(--muted)">${escapeHtml(m.date)} · ${escapeHtml(m.language)}</small>
      </div>
      <button class="btn btn-outline btn-sm" onclick="openEditMeeting()">Edit</button>
      <button class="btn btn-danger btn-sm" onclick="deleteMeeting('${m.id}')">Delete</button>
    </div>
    <div class="inner-tabs">
      <button class="inner-tab active" onclick="switchInnerTab('audio',this)">Audio</button>
      <button class="inner-tab" onclick="switchInnerTab('transcript',this)">Transcript</button>
      <button class="inner-tab" onclick="switchInnerTab('summary',this)">Summary</button>
      <button class="inner-tab" onclick="switchInnerTab('tasks',this)">Tasks</button>
    </div>
    <div id="inner-audio"></div>
    <div id="inner-transcript" style="display:none"></div>
    <div id="inner-summary" style="display:none"></div>
    <div id="inner-tasks" style="display:none"></div>
  `
}

async function loadMeetingDetail(meetingId) {
  renderAudioTab(meetingId)
}

function switchInnerTab(name, btn) {
  ['audio','transcript','summary','tasks'].forEach(t => {
    document.getElementById(`inner-${t}`).style.display = t === name ? '' : 'none'
  })
  document.querySelectorAll('.inner-tab').forEach(b => b.classList.remove('active'))
  btn.classList.add('active')
  if (name === 'transcript') renderTranscriptTab(selectedMeeting.id)
  if (name === 'summary') renderSummaryTab(selectedMeeting.id)
  if (name === 'tasks') renderTasksTab(selectedMeeting.id)
}

// Audio tab
function renderAudioTab(meetingId) {
  const isWhisperX = serverInfo?.stt_backend === 'whisperx'
  const whisperxFields = isWhisperX ? `
        <div class="form-group">
          <label>Hotwords <small style="color:var(--muted)">(WhisperX, comma-separated; improves proper-noun recognition)</small></label>
          <input type="text" id="audio-hotwords" placeholder="Example: eXmp-q911, DQE, Ubuntu" value="${escapeHtml(serverInfo?.stt_hotwords || '')}">
        </div>
        <div class="form-group">
          <label>Initial Prompt <small style="color:var(--muted)">(WhisperX context hint)</small></label>
          <input type="text" id="audio-initial-prompt" placeholder="Example: This is an English project meeting" value="${escapeHtml(serverInfo?.stt_initial_prompt || '')}">
        </div>` : ''
  const youtubeWhisperxFields = isWhisperX ? `
        <div class="form-group">
          <label>Hotwords <small style="color:var(--muted)">(WhisperX, comma-separated; improves proper-noun recognition)</small></label>
          <input type="text" id="youtube-hotwords" placeholder="Example: product names, people, technical terms" value="${escapeHtml(serverInfo?.stt_hotwords || '')}">
        </div>
        <div class="form-group">
          <label>Initial Prompt <small style="color:var(--muted)">(WhisperX context hint)</small></label>
          <input type="text" id="youtube-initial-prompt" placeholder="Example: This is an English technical presentation" value="${escapeHtml(serverInfo?.stt_initial_prompt || '')}">
        </div>` : ''
  document.getElementById('inner-audio').innerHTML = `
    <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:16px">
      <button class="btn btn-primary btn-sm" id="mode-audio-btn" onclick="switchInputMode('audio','${meetingId}')">Meeting Recording</button>
      <button class="btn btn-outline btn-sm" id="mode-youtube-btn" onclick="switchInputMode('youtube','${meetingId}')">YouTube Video</button>
      <button class="btn btn-outline btn-sm" id="mode-text-btn" onclick="switchInputMode('text','${meetingId}')">Enter Transcript</button>
    </div>
    <div id="input-mode-audio">
      <div class="card">
        <div class="form-group"><label>Audio</label><input type="file" id="audio-file" accept="audio/*"></div>
        <div class="form-group"><label>Language</label>
          <select id="audio-lang"><option value="en">English</option><option value="zh">Mandarin Chinese</option></select>
        </div>${whisperxFields}
        <button class="btn btn-primary" id="audio-submit-btn" onclick="uploadAudio('${meetingId}')">Upload and Transcribe</button>
      </div>
      <div id="audio-task-status"></div>
    </div>
    <div id="input-mode-youtube" style="display:none">
      <div class="card">
        <div class="form-group">
          <label>YouTube Video URL</label>
          <input type="url" id="youtube-url" placeholder="https://www.youtube.com/watch?v=...">
          <small style="color:var(--muted);font-size:11px">Public videos only. Playlists and live streams are not supported.</small>
        </div>
        <div class="form-group"><label>Language</label>
          <select id="youtube-lang"><option value="en">English</option><option value="zh">Mandarin Chinese</option></select>
        </div>${youtubeWhisperxFields}
        <button class="btn btn-primary" id="youtube-submit-btn" onclick="importYouTubeVideo('${meetingId}')">Import and Transcribe</button>
      </div>
      <div id="youtube-task-status"></div>
    </div>
    <div id="input-mode-text" style="display:none">
      <div class="card">
        <div class="form-group"><label>Language</label>
          <select id="text-lang"><option value="en">English</option><option value="zh">Mandarin Chinese</option></select>
        </div>
        <div class="form-group"><label>Transcript Content</label>
          <textarea id="transcript-text" style="min-height:200px" placeholder="Paste or enter the transcript..."></textarea>
        </div>
        <button class="btn btn-primary" onclick="submitTranscriptText('${meetingId}')">Save Transcript</button>
      </div>
      <div id="text-submit-status"></div>
    </div>
  `
}

function switchInputMode(mode, meetingId) {
  document.getElementById('input-mode-audio').style.display = mode === 'audio' ? '' : 'none'
  document.getElementById('input-mode-youtube').style.display = mode === 'youtube' ? '' : 'none'
  document.getElementById('input-mode-text').style.display = mode === 'text' ? '' : 'none'
  document.getElementById('mode-audio-btn').className = `btn btn-sm ${mode === 'audio' ? 'btn-primary' : 'btn-outline'}`
  document.getElementById('mode-youtube-btn').className = `btn btn-sm ${mode === 'youtube' ? 'btn-primary' : 'btn-outline'}`
  document.getElementById('mode-text-btn').className = `btn btn-sm ${mode === 'text' ? 'btn-primary' : 'btn-outline'}`
}

async function submitTranscriptText(meetingId) {
  const text = document.getElementById('transcript-text').value.trim()
  if (!text) return alert('Please enter transcript content')
  const language = document.getElementById('text-lang').value
  const el = document.getElementById('text-submit-status')
  try {
    await api('POST', `/meetings/${meetingId}/transcript`, { text, language })
    el.innerHTML = `<div class="task-bar" style="margin-top:8px;color:var(--success)">✓ Transcript saved. Open the Summary tab to generate a summary.</div>`
  } catch(e) { alert(e.message) }
}

async function uploadAudio(meetingId) {
  const file = document.getElementById('audio-file').files[0]
  if (!file) return alert('Please select an audio file')
  const lang = document.getElementById('audio-lang').value
  const cfg = getCfg()
  const form = new FormData()
  form.append('audio', file)
  let qs = `language=${lang}`
  if (cfg.stt_url) qs += `&stt_url=${encodeURIComponent(cfg.stt_url)}`
  const hotwordsEl = document.getElementById('audio-hotwords')
  const promptEl = document.getElementById('audio-initial-prompt')
  if (hotwordsEl && hotwordsEl.value.trim()) qs += `&hotwords=${encodeURIComponent(hotwordsEl.value.trim())}`
  if (promptEl && promptEl.value.trim()) qs += `&initial_prompt=${encodeURIComponent(promptEl.value.trim())}`
  const button = document.getElementById('audio-submit-btn')
  button.disabled = true
  button.textContent = 'Submitting...'
  try {
    const res = await api('POST', `/meetings/${meetingId}/audio?${qs}`, form, true)
    button.textContent = 'Transcribing...'
    const el = document.getElementById('audio-task-status')
    el.innerHTML = `<div class="task-bar">Transcription task submitted ${badge('pending')} <span id="stt-status"></span></div>`
    watchTask(res.task_id, task => {
      document.getElementById('stt-status').innerHTML = badge(task.status) + (task.error ? ` ${escapeHtml(task.error)}` : '')
      if (['done','failed','cancelled'].includes(task.status)) {
        button.disabled = false
        button.textContent = 'Upload and Transcribe'
      }
    })
  } catch(e) {
    button.disabled = false
    button.textContent = 'Upload and Transcribe'
    alert(e.message)
  }
}

async function importYouTubeVideo(meetingId) {
  const url = document.getElementById('youtube-url').value.trim()
  if (!url) return alert('Please enter a YouTube video URL')

  const cfg = getCfg()
  const hotwordsValue = document.getElementById('youtube-hotwords')?.value.trim() || ''
  const initialPrompt = document.getElementById('youtube-initial-prompt')?.value.trim() || ''
  const body = {
    url,
    language: document.getElementById('youtube-lang').value,
    stt_url: cfg.stt_url || null,
    hotwords: hotwordsValue ? hotwordsValue.split(',').map(word => word.trim()).filter(Boolean) : null,
    initial_prompt: initialPrompt || null,
  }

  const button = document.getElementById('youtube-submit-btn')
  button.disabled = true
  button.textContent = 'Submitting...'
  try {
    const res = await api('POST', `/meetings/${meetingId}/youtube`, body)
    button.textContent = 'Transcribing...'
    const el = document.getElementById('youtube-task-status')
    el.innerHTML = `<div class="task-bar">YouTube import submitted ${badge('pending')} <span id="youtube-status"></span></div>`
    watchTask(res.task_id, task => {
      const status = document.getElementById('youtube-status')
      if (!status) return
      status.innerHTML = badge(task.status) + (task.error ? ` ${escapeHtml(task.error)}` : '')
      if (task.status === 'done') {
        status.innerHTML += ' · Transcript ready'
      }
      if (['done','failed','cancelled'].includes(task.status)) {
        button.disabled = false
        button.textContent = 'Import and Transcribe'
      }
    })
  } catch(e) {
    button.disabled = false
    button.textContent = 'Import and Transcribe'
    alert(e.message)
  }
}

// Transcript tab
async function renderTranscriptTab(meetingId) {
  const el = document.getElementById('inner-transcript')
  el.innerHTML = '<div class="empty">Loading...</div>'
  try {
    const t = await api('GET', `/meetings/${meetingId}/transcript`)
    transcriptTextByMeeting[meetingId] = t.corrected || ''
    el.innerHTML = `
      <div class="section-title">Original Transcript</div>
      <div class="pre">${escapeHtml(t.raw || '(Not generated yet)')}</div>
      <hr class="divider">
      <div class="row" style="margin-bottom:10px">
        <span class="section-title" style="flex:1">Corrected Transcript</span>
        <button class="btn btn-outline btn-sm" onclick="openCorrectDialog('${meetingId}')">Correct Again</button>
        <button class="btn btn-outline btn-sm" onclick="openManualEdit('${meetingId}')">Edit Manually</button>
      </div>
      <div class="pre" id="corrected-text">${escapeHtml(t.corrected || '(Not corrected yet)')}</div>
      <div id="correct-task-status"></div>
    `
  } catch(e) {
    el.innerHTML = `<div class="empty">${escapeHtml(e.message)}</div>`
  }
}

function openCorrectDialog(meetingId) {
  const ov = modal(`
    <h2>Correct Transcript</h2>
    <div class="form-group">
      <label>Custom terms (one per line, format: incorrect=correct)</label>
      <textarea id="correct-terms" placeholder="queue-in=Qwen&#10;hugging face=Hugging Face"></textarea>
    </div>
    <div class="modal-footer">
      <button class="btn btn-outline" onclick="this.closest('.modal-overlay').remove()">Cancel</button>
      <button class="btn btn-primary" onclick="startCorrection('${meetingId}')">Start Correction</button>
    </div>
  `)
}

async function startCorrection(meetingId) {
  const raw = document.getElementById('correct-terms').value
  const terms = {}
  raw.split('\n').forEach(line => {
    const [k, v] = line.split('=')
    if (k && v) terms[k.trim()] = v.trim()
  })
  document.querySelector('.modal-overlay')?.remove()
  const cfg = getCfg()
  const body = { terms }
  if (cfg.llm_base_url) body.llm_base_url = cfg.llm_base_url
  if (cfg.llm_model) body.llm_model = cfg.llm_model
  if (cfg.llm_api_key) body.llm_api_key = cfg.llm_api_key
  if (cfg.llm_temperature !== null) body.temperature = cfg.llm_temperature
  if (cfg.llm_top_p !== null) body.top_p = cfg.llm_top_p
  if (cfg.llm_max_tokens !== null) body.max_tokens = cfg.llm_max_tokens
  try {
    const res = await api('POST', `/meetings/${meetingId}/correct`, body)
    const el = document.getElementById('correct-task-status')
    if (el) {
      el.innerHTML = `<div class="task-bar" style="margin-top:8px">Correcting ${badge('running')} <span id="corr-status"></span></div>`
      watchTask(res.task_id, task => {
        document.getElementById('corr-status').innerHTML = badge(task.status)
        if (task.status === 'done') renderTranscriptTab(meetingId)
      })
    }
  } catch(e) { alert(e.message) }
}

function openManualEdit(meetingId) {
  const current = transcriptTextByMeeting[meetingId] || ''
  const ov = modal(`
    <h2>Edit Corrected Transcript</h2>
    <div class="form-group"><textarea id="manual-text" style="min-height:200px">${escapeHtml(current)}</textarea></div>
    <div class="modal-footer">
      <button class="btn btn-outline" onclick="this.closest('.modal-overlay').remove()">Cancel</button>
      <button class="btn btn-primary" onclick="saveManualEdit('${meetingId}')">Save</button>
    </div>
  `)
}

async function saveManualEdit(meetingId) {
  const corrected = document.getElementById('manual-text').value
  try {
    await api('PUT', `/meetings/${meetingId}/transcript`, { corrected })
    document.querySelector('.modal-overlay')?.remove()
    renderTranscriptTab(meetingId)
  } catch(e) { alert(e.message) }
}

// Summary tab
async function renderSummaryTab(meetingId) {
  const el = document.getElementById('inner-summary')
  el.innerHTML = '<div class="empty">Loading...</div>'
  try {
    const [summaries, prompts, transcript] = await Promise.all([
      api('GET', `/meetings/${meetingId}/summaries`),
      api('GET', '/prompts'),
      api('GET', `/meetings/${meetingId}/transcript`).catch(() => null),
    ])
    const customPrompts = prompts.filter(p => !p.is_builtin)
    const builtinScenes = prompts.filter(p => p.is_builtin && p.scene !== 'aggregation')
    const hasCorrected = !!(transcript && transcript.corrected)

    el.innerHTML = `
      <div class="card">
        <div class="section-title" style="margin-bottom:12px">Generate Summary</div>
        <div class="form-group"><label>Transcript Source</label>
          <div style="display:flex;gap:16px;padding:4px 0">
            <label style="text-transform:none;letter-spacing:0;font-weight:400;display:inline-flex;align-items:center;gap:6px;white-space:nowrap;width:auto;${hasCorrected ? '' : 'opacity:0.4;cursor:not-allowed'}">
              <input type="radio" name="sum-source" value="corrected" ${hasCorrected ? 'checked' : 'disabled'} style="width:auto"> Corrected
            </label>
            <label style="text-transform:none;letter-spacing:0;font-weight:400;display:inline-flex;align-items:center;gap:6px;white-space:nowrap;width:auto">
              <input type="radio" name="sum-source" value="raw" ${hasCorrected ? '' : 'checked'} style="width:auto"> Original Transcript
            </label>
          </div>
        </div>
        <div class="form-group"><label>Prompt</label>
          <select id="sum-prompt">
            ${builtinScenes.map(p => `<option value="scene:${escapeHtml(p.scene)}">${escapeHtml(p.name)}</option>`).join('')}
            ${customPrompts.length ? `<option disabled>── Custom ──</option>` : ''}
            ${customPrompts.map(p => `<option value="custom:${p.id}">${escapeHtml(p.name)}</option>`).join('')}
          </select>
        </div>
        <div class="form-group"><label>Roles and Context (optional)</label>
          <textarea id="sum-extra-prompt" placeholder="Markdown supported. Add participant roles, meeting background, or other context." style="min-height:80px"></textarea>
        </div>
        <button class="btn btn-primary" onclick="startSummary('${meetingId}')">Generate Summary</button>
        <div id="summary-task-status"></div>
      </div>
      <div class="section-title" style="margin:16px 0 10px">Summary History (${summaries.length})</div>
      ${summaries.length ? (() => {
        const _sceneNames = { weekly_standup:'Weekly Standup', project_review:'Project Review', client_interview:'Customer Interview', general:'General Meeting' }
        const _pMap = Object.fromEntries(prompts.map(p => [p.id, p.name]))
        // newest first
        const sorted = [...summaries].sort((a,b) => new Date(b.created_at) - new Date(a.created_at))
        return sorted.map((s, idx) => {
          const cacheKey = `sum_${s.id}`
          _dlCache[cacheKey] = { content: s.content, filename: `${selectedMeeting.title}_${selectedMeeting.date}.md` }
          const promptLabel = s.prompt_id ? (_pMap[s.prompt_id] || 'Custom Prompt')
                            : s.scene     ? (_sceneNames[s.scene] || s.scene)
                            : 'Unknown'
          const modelLabel = s.model_name ? s.model_name : ''
          const isOpen = idx < 5  // newest 5 expanded by default
          const bodyId = `sum-body-${s.id}`
          const arrowId = `sum-arrow-${s.id}`
          return `
          <div class="card" style="margin-bottom:10px">
            <div class="row" style="margin-bottom:0;cursor:pointer" onclick="toggleSummaryCard('${bodyId}','${arrowId}')">
              <small style="color:var(--muted);flex:1">${fmtTime(s.created_at)}</small>
              <span style="font-size:11px;color:var(--muted);padding:2px 8px;border-radius:4px;margin-right:2px">${escapeHtml(promptLabel)}</span>
              ${modelLabel ? `<span style="font-size:11px;color:var(--muted);background:#f1f5f9;border:1px solid var(--border);padding:2px 8px;border-radius:4px;margin-right:6px;font-family:monospace">${escapeHtml(modelLabel)}</span>` : ''}
              <button class="btn btn-outline btn-sm" onclick="event.stopPropagation();downloadCached('${cacheKey}')">Download</button>
              <button class="btn btn-danger btn-sm" onclick="event.stopPropagation();deleteSummary('${meetingId}','${s.id}')">Delete</button>
              <span id="${arrowId}" style="margin-left:8px;font-size:12px;color:var(--muted);transition:transform 0.15s;display:inline-block;transform:${isOpen ? 'rotate(180deg)' : 'rotate(0deg)'}">▼</span>
            </div>
            <div id="${bodyId}" style="margin-top:${isOpen ? '10px' : '0'};display:${isOpen ? '' : 'none'}">
              <div class="md-body">${safeMarkdown(s.content)}</div>
            </div>
          </div>`
        }).join('')
      })() : '<div class="empty">No summaries yet</div>'}
    `
  } catch(e) {
    el.innerHTML = `<div class="empty">${escapeHtml(e.message)}</div>`
  }
}

async function startSummary(meetingId) {
  const promptVal = document.getElementById('sum-prompt').value
  const isCustom = promptVal.startsWith('custom:')
  const scene = isCustom ? 'general' : promptVal.replace('scene:', '')
  const promptId = isCustom ? promptVal.replace('custom:', '') : null
  const useCorrected = document.querySelector('input[name="sum-source"]:checked').value === 'corrected'
  const extraPrompt = document.getElementById('sum-extra-prompt').value.trim() || null
  const cfg = getCfg()
  const body = { scene, prompt_id: promptId, use_corrected: useCorrected, extra_system_prompt: extraPrompt }
  if (cfg.llm_base_url) body.llm_base_url = cfg.llm_base_url
  if (cfg.llm_model) body.llm_model = cfg.llm_model
  if (cfg.llm_api_key) body.llm_api_key = cfg.llm_api_key
  if (cfg.llm_temperature !== null) body.temperature = cfg.llm_temperature
  if (cfg.llm_top_p !== null) body.top_p = cfg.llm_top_p
  if (cfg.llm_max_tokens !== null) body.max_tokens = cfg.llm_max_tokens
  try {
    const res = await api('POST', `/meetings/${meetingId}/summarize`, body)
    const el = document.getElementById('summary-task-status')
    el.innerHTML = `<div class="task-bar" style="margin-top:8px">Generating summary <span id="sum-status">${badge('pending')}</span></div>`
    watchTask(res.task_id, task => {
      document.getElementById('sum-status').innerHTML = badge(task.status) + (task.error ? ` ${escapeHtml(task.error)}` : '')
      if (task.status === 'done') renderSummaryTab(meetingId)
    })
  } catch(e) { alert(e.message) }
}

function toggleSummaryCard(bodyId, arrowId) {
  const body = document.getElementById(bodyId)
  const arrow = document.getElementById(arrowId)
  if (!body) return
  const opening = body.style.display === 'none'
  body.style.display = opening ? '' : 'none'
  body.style.marginTop = opening ? '10px' : '0'
  if (arrow) arrow.style.transform = opening ? 'rotate(180deg)' : 'rotate(0deg)'
}

async function deleteSummary(meetingId, summaryId) {
  if (!confirm('Delete this summary?')) return
  try {
    await api('DELETE', `/meetings/${meetingId}/summaries/${summaryId}`)
    renderSummaryTab(meetingId)
  } catch(e) { alert(e.message) }
}

// Tasks tab
async function renderTasksTab(meetingId) {
  const el = document.getElementById('inner-tasks')
  el.innerHTML = '<div class="empty">Loading...</div>'
  try {
    const tasks = await api('GET', `/tasks?meeting_id=${meetingId}`)
    el.innerHTML = `
      <div class="section-title" style="margin-bottom:10px">Task History (${tasks.length})</div>
      ${tasks.length ? tasks.map(t => `
        <div class="task-bar" style="flex-wrap:wrap;gap:6px">
          <span style="font-weight:600">${t.task_type}</span>
          ${badge(t.status)}
          <span style="color:var(--muted);font-size:11px;flex:1">${fmtTime(t.created_at)}</span>
          ${['pending','running'].includes(t.status) ? `<button class="btn btn-danger btn-sm" onclick="cancelTask('${t.id}','${meetingId}')">Cancel</button>` : ''}
          ${t.error ? `<div style="width:100%;color:var(--danger);font-size:12px">${escapeHtml(t.error)}</div>` : ''}
        </div>`).join('') : '<div class="empty">No tasks yet</div>'}
    `
  } catch(e) { el.innerHTML = `<div class="empty">${escapeHtml(e.message)}</div>` }
}

async function cancelTask(taskId, meetingId) {
  try {
    await api('POST', `/tasks/${taskId}/cancel`)
    renderTasksTab(meetingId)
  } catch(e) { alert(e.message) }
}

// Edit / Delete meeting
function openEditMeeting() {
  const m = selectedMeeting
  const ov = modal(`
    <h2>Edit Meeting</h2>
    <div class="form-group"><label>Title</label><input id="edit-title" value="${escapeHtml(m.title)}"></div>
    <div class="form-group"><label>Date</label><input id="edit-date" type="date" value="${m.date}"></div>
    <div class="form-group"><label>Language</label>
      <select id="edit-lang"><option value="zh" ${m.language==='zh'?'selected':''}>Mandarin Chinese</option><option value="en" ${m.language==='en'?'selected':''}>English</option></select>
    </div>
    <div class="modal-footer">
      <button class="btn btn-outline" onclick="this.closest('.modal-overlay').remove()">Cancel</button>
      <button class="btn btn-primary" onclick="updateMeeting('${m.id}')">Save</button>
    </div>
  `)
}

async function updateMeeting(meetingId) {
  const title = document.getElementById('edit-title').value.trim()
  const date = document.getElementById('edit-date').value
  const language = document.getElementById('edit-lang').value
  try {
    const m = await api('PUT', `/meetings/${meetingId}`, { title, date, language })
    document.querySelector('.modal-overlay')?.remove()
    selectedMeeting = m
    await loadMeetingList()
    document.querySelector('.panel-right').querySelector('h2').textContent = m.title
  } catch(e) { alert(e.message) }
}

async function deleteMeeting(meetingId) {
  if (!confirm('Delete this meeting? Its transcript and summaries will also be deleted.')) return
  try {
    await api('DELETE', `/meetings/${meetingId}`)
    selectedMeeting = null
    await renderMeetings()
  } catch(e) { alert(e.message) }
}

// ── Prompts Tab ────────────────────────────────────────────────────────────
async function renderPrompts() {
  const el = document.getElementById('tab-prompts')
  el.innerHTML = '<div class="empty">Loading...</div>'
  try {
    const prompts = await api('GET', '/prompts')
    promptsById = Object.fromEntries(prompts.map(p => [p.id, p]))
    el.innerHTML = `
      <div class="row" style="margin-bottom:16px">
        <span style="font-size:16px;font-weight:700;flex:1">Prompt Templates</span>
        <button class="btn btn-primary" onclick="openCreatePrompt()">+ New Custom Prompt</button>
      </div>
      <div class="section-title" style="margin-bottom:8px">Built-in Templates</div>
      ${prompts.filter(p=>p.is_builtin).map(p => `
        <div class="prompt-card">
          <h3>${escapeHtml(p.name)}</h3>
          <div class="scene">${escapeHtml(p.scene)}</div>
          <div class="pre" style="max-height:100px;font-size:12px">${escapeHtml(p.system_prompt)}</div>
        </div>`).join('')}
      <div class="section-title" style="margin:16px 0 8px">Custom Templates</div>
      <div id="custom-prompts">
        ${prompts.filter(p=>!p.is_builtin).length ? prompts.filter(p=>!p.is_builtin).map(p => renderPromptCard(p)).join('') : '<div class="empty">No custom templates yet</div>'}
      </div>
    `
  } catch(e) { el.innerHTML = `<div class="empty">${escapeHtml(e.message)}</div>` }
}

function renderPromptCard(p) {
  return `
    <div class="prompt-card" id="prompt-${p.id}">
      <div class="row" style="margin-bottom:4px">
        <h3 style="flex:1">${escapeHtml(p.name)}</h3>
        <button class="btn btn-outline btn-sm" onclick="openEditPromptById('${p.id}')">Edit</button>
        <button class="btn btn-danger btn-sm" onclick="deletePrompt('${p.id}')">Delete</button>
      </div>
      <div class="pre" style="max-height:120px;font-size:12px">${escapeHtml(p.system_prompt)}</div>
    </div>`
}

function openCreatePrompt() {
  modal(`
    <h2>New Custom Prompt</h2>
    <div class="form-group"><label>Name</label><input id="p-name" placeholder="Example: Engineering Weekly"></div>
    <div class="form-group"><label>System Prompt</label><textarea id="p-prompt" style="min-height:160px" placeholder="You are..."></textarea></div>
    <div class="modal-footer">
      <button class="btn btn-outline" onclick="this.closest('.modal-overlay').remove()">Cancel</button>
      <button class="btn btn-primary" onclick="createPrompt()">Create</button>
    </div>
  `)
}

async function createPrompt() {
  const name = document.getElementById('p-name').value.trim()
  const system_prompt = document.getElementById('p-prompt').value.trim()
  if (!name || !system_prompt) return alert('Please enter a name and prompt')
  try {
    await api('POST', '/prompts', { name, system_prompt })
    document.querySelector('.modal-overlay')?.remove()
    renderPrompts()
  } catch(e) { alert(e.message) }
}

function openEditPromptById(promptId) {
  const p = promptsById[promptId]
  if (!p) return
  modal(`
    <h2>Edit Prompt</h2>
    <div class="form-group"><label>Name</label><input id="ep-name" value="${escapeHtml(p.name)}"></div>
    <div class="form-group"><label>System Prompt</label><textarea id="ep-prompt" style="min-height:160px">${escapeHtml(p.system_prompt)}</textarea></div>
    <div class="modal-footer">
      <button class="btn btn-outline" onclick="this.closest('.modal-overlay').remove()">Cancel</button>
      <button class="btn btn-primary" onclick="updatePrompt('${p.id}')">Save</button>
    </div>
  `)
}

async function updatePrompt(promptId) {
  const name = document.getElementById('ep-name').value.trim()
  const system_prompt = document.getElementById('ep-prompt').value.trim()
  try {
    await api('PUT', `/prompts/${promptId}`, { name, system_prompt })
    document.querySelector('.modal-overlay')?.remove()
    renderPrompts()
  } catch(e) { alert(e.message) }
}

async function deletePrompt(promptId) {
  if (!confirm('Delete this prompt?')) return
  try {
    await api('DELETE', `/prompts/${promptId}`)
    renderPrompts()
  } catch(e) { alert(e.message) }
}

// ── Aggregations Tab ───────────────────────────────────────────────────────
async function renderAggregations() {
  const el = document.getElementById('tab-aggregations')
  el.innerHTML = '<div class="empty">Loading...</div>'
  try {
    const [meetings, aggs, prompts] = await Promise.all([
      api('GET', '/meetings'),
      api('GET', '/documents/aggregations'),
      api('GET', '/prompts'),
    ])
    const customPrompts = prompts.filter(p => !p.is_builtin)
    const meetingMap = Object.fromEntries(meetings.map(m => [m.id, m]))
    const promptMap = Object.fromEntries(prompts.filter(p => p.id).map(p => [p.id, p.name]))
    el.innerHTML = `
      <div class="aggregation-layout">
        <div style="flex:1">
          <div class="row" style="margin-bottom:12px">
            <span style="font-size:16px;font-weight:700;flex:1">Cross-meeting Aggregation</span>
          </div>
          <div class="card">
            <div class="section-title" style="margin-bottom:10px">Select Meetings (at least 2)</div>
            ${meetings.map(m => `
              <label style="display:flex;align-items:center;gap:8px;margin-bottom:8px;cursor:pointer">
                <input type="checkbox" value="${m.id}" class="agg-meeting-cb" style="width:auto">
                <span>${escapeHtml(m.title)} <small style="color:var(--muted)">${escapeHtml(m.date)}</small></span>
              </label>`).join('')}
            <hr class="divider">
            <div class="form-group"><label>Prompt</label>
              <select id="agg-prompt">
                <option value="">Cross-meeting Aggregation (default)</option>
                ${customPrompts.length ? `<option disabled>── Custom ──</option>` : ''}
                ${customPrompts.map(p => `<option value="${p.id}">${escapeHtml(p.name)}</option>`).join('')}
              </select>
            </div>
            <div class="form-group"><label>Additional Context (optional)</label>
              <textarea id="agg-extra-prompt" placeholder="Markdown supported. Add participant roles, project background, or other context." style="min-height:80px"></textarea>
            </div>
            <button class="btn btn-primary" onclick="startAggregation()">Start Aggregation</button>
            <div id="agg-task-status"></div>
          </div>
        </div>
        <div style="flex:2">
          <div class="section-title" style="margin-bottom:10px">Aggregation Results (${aggs.length})</div>
          ${aggs.length ? aggs.map(a => {
            const cacheKey = `agg_${a.id}`
            _dlCache[cacheKey] = { content: a.content, filename: `aggregation_${a.created_at.slice(0,10)}.md` }
            return `
            <div class="card" style="margin-bottom:12px">
              <div class="row" style="margin-bottom:4px">
                <small style="color:var(--muted);flex:1">${fmtTime(a.created_at)}</small>
                <small style="color:var(--muted);margin-right:8px">Prompt: ${escapeHtml(a.prompt_id ? (promptMap[a.prompt_id] || a.prompt_id) : 'Cross-meeting Aggregation')}</small>
                <button class="btn btn-outline btn-sm" onclick="downloadCached('${cacheKey}')">Download</button>
              </div>
              <div style="margin-bottom:8px;font-size:12px;color:var(--muted);display:flex;flex-wrap:wrap;gap:4px">
                Sources: ${a.source_meeting_ids.map(id => {
                  const m = meetingMap[id]
                  return `<span style="background:var(--bg);border:1px solid var(--border);border-radius:4px;padding:1px 6px">${escapeHtml(m ? `${m.title} · ${m.date}` : id)}</span>`
                }).join('')}
              </div>
              <div class="md-body">${safeMarkdown(a.content)}</div>
            </div>`
          }).join('') : '<div class="empty">No aggregation results yet</div>'}
        </div>
      </div>
    `
  } catch(e) { el.innerHTML = `<div class="empty">${escapeHtml(e.message)}</div>` }
}

async function startAggregation() {
  const ids = [...document.querySelectorAll('.agg-meeting-cb:checked')].map(c => c.value)
  if (ids.length < 2) return alert('Please select at least two meetings')
  const promptId = document.getElementById('agg-prompt').value || null
  const extraPrompt = document.getElementById('agg-extra-prompt').value.trim() || null
  const cfg = getCfg()
  const body = { meeting_ids: ids, prompt_id: promptId, extra_system_prompt: extraPrompt }
  if (cfg.llm_base_url) body.llm_base_url = cfg.llm_base_url
  if (cfg.llm_model) body.llm_model = cfg.llm_model
  if (cfg.llm_api_key) body.llm_api_key = cfg.llm_api_key
  if (cfg.llm_temperature !== null) body.temperature = cfg.llm_temperature
  if (cfg.llm_top_p !== null) body.top_p = cfg.llm_top_p
  if (cfg.llm_max_tokens !== null) body.max_tokens = cfg.llm_max_tokens
  try {
    const res = await api('POST', '/documents/aggregate', body)
    const el = document.getElementById('agg-task-status')
    el.innerHTML = `<div class="task-bar" style="margin-top:8px">Aggregating <span id="agg-status">${badge('pending')}</span></div>`
    watchTask(res.task_id, task => {
      document.getElementById('agg-status').innerHTML = badge(task.status)
      if (task.status === 'done') renderAggregations()
    })
  } catch(e) { alert(e.message) }
}

// ── Download ───────────────────────────────────────────────────────────────
const _dlCache = {}

function downloadContent(content, filename) {
  const safe = filename.replace(/[/\\?%*:|"<>]/g, '_')
  const blob = new Blob([content], { type: 'text/markdown; charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = safe
  document.body.appendChild(a)
  a.click()
  document.body.removeChild(a)
  URL.revokeObjectURL(url)
}

function downloadCached(key) {
  const entry = _dlCache[key]
  if (!entry) return
  downloadContent(entry.content, entry.filename)
}

// ── Settings Tab ───────────────────────────────────────────────────────────
function _refreshModelDatalist(models) {
  const dl = document.getElementById('llm-models-list')
  if (!dl) return
  dl.innerHTML = models.map(m => `<option value="${escapeHtml(m)}">`).join('')
}

function _infoRow(label, serverVal, overrideVal) {
  const mono = 'background:var(--bg);border:1px solid var(--border);border-radius:4px;padding:4px 10px;font-size:12px;font-family:monospace;word-break:break-all'
  const badge = '<span style="margin-left:6px;background:#fef3c7;color:#92400e;border-radius:4px;padding:1px 6px;font-size:10px;font-weight:700">Overridden</span>'
  const muted = 'font-size:11px;color:var(--muted);margin-top:4px'
  let html = `<div style="font-size:11px;font-weight:600;color:var(--muted);text-transform:uppercase;letter-spacing:0.05em;margin-bottom:6px">${label}</div>`
  if (overrideVal) {
    html += `<div><span style="${mono}">${escapeHtml(overrideVal)}</span>${badge}</div>`
    if (serverVal) html += `<div style="${muted}">Server default: ${escapeHtml(serverVal)}</div>`
  } else {
    html += `<span style="${mono}">${escapeHtml(serverVal ?? '—')}</span>`
  }
  return `<div>${html}</div>`
}

async function renderSettings() {
  const el = document.getElementById('tab-settings')
  let serverInfo = null
  try { serverInfo = await api('GET', '/info') } catch(_) {}

  const ovSttUrl      = localStorage.getItem('cfg_stt_url')         || ''
  const ovLlmUrl      = localStorage.getItem('cfg_llm_url')         || ''
  const ovLlmModel    = localStorage.getItem('cfg_llm_model')        || ''
  const ovLlmKey      = localStorage.getItem('cfg_llm_key')          || ''
  const ovTemperature = localStorage.getItem('cfg_llm_temperature')  || ''
  const ovTopP        = localStorage.getItem('cfg_llm_top_p')        || ''
  const ovMaxTokens   = localStorage.getItem('cfg_llm_max_tokens')   || ''
  const cachedModels  = JSON.parse(localStorage.getItem('cfg_llm_available_models') || '[]')

  el.innerHTML = `
    <div style="max-width:520px">
      <div style="font-size:16px;font-weight:700;margin-bottom:20px">Service Settings</div>

      <div class="card" style="margin-bottom:12px">
        <div class="section-title" style="margin-bottom:14px">Effective Configuration</div>
        <div style="display:flex;flex-direction:column;gap:14px">
          ${_infoRow('STT Backend', serverInfo?.stt_backend, null)}
          ${_infoRow('STT Model', serverInfo?.stt_model, null)}
          ${_infoRow('STT URL', serverInfo?.stt_service_url, ovSttUrl)}
          ${_infoRow('LLM Model', serverInfo?.llm_model, ovLlmModel)}
          ${_infoRow('LLM Base URL', serverInfo?.llm_base_url || '(Not configured)', ovLlmUrl)}
        </div>
      </div>

      <div class="card">
        <div class="section-title" style="margin-bottom:12px">STT Service Override (optional)</div>
        <div class="form-group">
          <label>STT Service URL</label>
          <div style="display:flex;gap:6px">
            <input id="cfg-stt-url" placeholder="http://localhost:8080" value="${escapeHtml(ovSttUrl)}" style="flex:1">
            <button class="btn btn-outline btn-sm" onclick="probeField('stt')">Test</button>
          </div>
          <div id="probe-stt-msg" style="font-size:11px;margin-top:4px"></div>
          <small style="color:var(--muted);font-size:11px">Leave blank to use the server default</small>
        </div>
      </div>

      <div class="card" style="margin-top:12px">
        <div class="section-title" style="margin-bottom:12px">LLM Service Override (optional)</div>
        <div class="form-group">
          <label>LLM Base URL</label>
          <div style="display:flex;gap:6px">
            <input id="cfg-llm-url" placeholder="http://localhost:11434" value="${escapeHtml(ovLlmUrl)}" style="flex:1">
            <button class="btn btn-outline btn-sm" onclick="probeField('llm')">Test</button>
          </div>
          <div id="probe-llm-msg" style="font-size:11px;margin-top:4px"></div>
          <small style="color:var(--muted);font-size:11px">Leave blank to use the server default</small>
        </div>
        <div class="form-group">
          <label>LLM Model</label>
          <input id="cfg-llm-model" list="llm-models-list" placeholder="gpt-4o / ollama/llama3.2" value="${escapeHtml(ovLlmModel)}">
          <datalist id="llm-models-list"></datalist>
        </div>
        <div class="form-group">
          <label>API Key</label>
          <input id="cfg-llm-key" type="password" placeholder="sk-..." value="${escapeHtml(ovLlmKey)}">
        </div>
        <div style="display:flex;gap:12px">
          <div class="form-group" style="flex:1">
            <label>Temperature <small style="color:var(--muted)">optional</small></label>
            <input id="cfg-llm-temperature" type="number" min="0" max="2" step="0.1" placeholder="Model default" value="${escapeHtml(ovTemperature)}">
          </div>
          <div class="form-group" style="flex:1">
            <label>Top P <small style="color:var(--muted)">optional</small></label>
            <input id="cfg-llm-top-p" type="number" min="0" max="1" step="0.01" placeholder="Model default" value="${escapeHtml(ovTopP)}">
          </div>
          <div class="form-group" style="flex:1">
            <label>Max Tokens <small style="color:var(--muted)">default: 16384</small></label>
            <input id="cfg-llm-max-tokens" type="number" min="1" step="1" placeholder="16384" value="${escapeHtml(ovMaxTokens)}">
          </div>
        </div>
      </div>

      <div style="margin-top:16px;display:flex;gap:8px">
        <button class="btn btn-primary" onclick="saveSettings()">Save</button>
        <button class="btn btn-outline" onclick="clearSettings()">Clear Settings</button>
      </div>
      <div id="settings-msg" style="margin-top:10px;font-size:13px"></div>
    </div>
  `
  if (cachedModels.length) _refreshModelDatalist(cachedModels)
}

async function probeField(type) {
  const msgEl = document.getElementById(`probe-${type}-msg`)
  msgEl.style.color = 'var(--muted)'
  msgEl.textContent = 'Testing…'
  try {
    let result
    if (type === 'stt') {
      const url = document.getElementById('cfg-stt-url').value.trim()
      if (!url) { msgEl.textContent = 'Enter a URL first'; return }
      result = await api('GET', `/probe/stt?url=${encodeURIComponent(url)}`)
    } else {
      const url = document.getElementById('cfg-llm-url').value.trim()
      const key = document.getElementById('cfg-llm-key').value.trim()
      if (!url) { msgEl.textContent = 'Enter a URL first'; return }
      const qs = `/probe/llm?url=${encodeURIComponent(url)}${key ? '&api_key=' + encodeURIComponent(key) : ''}`
      result = await api('GET', qs)
    }
    if (result.ok) {
      msgEl.style.color = 'var(--success)'
      const models = result.models || []
      msgEl.textContent = models.length
        ? `✓ Connection successful · ${models.length}  models: ${models.join(', ')}`
        : '✓ Connection successful'
      // cache model list for the model input datalist
      if (models.length) {
        localStorage.setItem('cfg_llm_available_models', JSON.stringify(models))
        _refreshModelDatalist(models)
      }
    } else {
      msgEl.style.color = 'var(--danger)'
      msgEl.textContent = `✗ ${result.detail}`
    }
  } catch(e) {
    msgEl.style.color = 'var(--danger)'
    msgEl.textContent = `✗ ${e.message}`
  }
}

async function saveSettings() {
  const sttUrl      = document.getElementById('cfg-stt-url').value.trim()
  const llmUrl      = document.getElementById('cfg-llm-url').value.trim()
  const llmModel    = document.getElementById('cfg-llm-model').value.trim()
  const llmKey      = document.getElementById('cfg-llm-key').value.trim()
  const temperature = document.getElementById('cfg-llm-temperature').value.trim()
  const topP        = document.getElementById('cfg-llm-top-p').value.trim()
  const maxTokens   = document.getElementById('cfg-llm-max-tokens').value.trim()
  const msgEl       = document.getElementById('settings-msg')

  // Probe non-empty URLs before saving
  const probes = []
  if (sttUrl)  probes.push(api('GET', `/probe/stt?url=${encodeURIComponent(sttUrl)}`).then(r => ({ type: 'STT', ...r })))
  if (llmUrl)  probes.push(api('GET', `/probe/llm?url=${encodeURIComponent(llmUrl)}${llmKey ? '&api_key=' + encodeURIComponent(llmKey) : ''}`).then(r => ({ type: 'LLM', ...r })))

  if (probes.length) {
    msgEl.style.color = 'var(--muted)'
    msgEl.textContent = 'Checking connections…'
    const results = await Promise.all(probes)
    const failed  = results.filter(r => !r.ok)
    if (failed.length) {
      const summary = failed.map(r => `${r.type}: ${r.detail}`).join('\n')
      const proceed = confirm(`The following URLs could not be reached:\n\n${summary}\n\nSave these settings anyway?`)
      if (!proceed) {
        msgEl.style.color = 'var(--danger)'
        msgEl.textContent = failed.map(r => `✗ ${r.type}: ${r.detail}`).join('  ')
        return
      }
    }
  }

  localStorage.setItem('cfg_stt_url',          sttUrl)
  localStorage.setItem('cfg_llm_url',          llmUrl)
  localStorage.setItem('cfg_llm_model',        llmModel)
  localStorage.setItem('cfg_llm_key',          llmKey)
  localStorage.setItem('cfg_llm_temperature',  temperature)
  localStorage.setItem('cfg_llm_top_p',        topP)
  localStorage.setItem('cfg_llm_max_tokens',   maxTokens)
  await renderSettings()
  const m = document.getElementById('settings-msg')
  if (m) {
    m.style.color = 'var(--success)'
    m.textContent = '✓ Saved'
    setTimeout(() => { if (m) m.textContent = '' }, 2000)
  }
}

function clearSettings() {
  ['cfg_stt_url','cfg_llm_url','cfg_llm_model','cfg_llm_key','cfg_llm_available_models','cfg_llm_temperature','cfg_llm_top_p','cfg_llm_max_tokens'].forEach(k => localStorage.removeItem(k))
  renderSettings()
}

// ── RAG Chat ──────────────────────────────────────────────────────────────
let ragMeetings = []
let ragMessages = []

function renderRagModelOptions() {
  const models = [...new Set(serverInfo?.rag?.models || [])]
  return '<option value="auto">Auto route</option>' + models
    .map(model => `<option value="${escapeHtml(model)}">${escapeHtml(model)}</option>`)
    .join('')
}

async function renderRagChat() {
  const root = document.getElementById('tab-rag')
  root.innerHTML = '<div class="empty"><span class="spinner" style="display:inline-block"></span><br><br>Loading knowledge workspace…</div>'
  try {
    const [meetings, suggestions] = await Promise.all([
      api('GET', '/meetings'), api('GET', '/api/rag/suggestions')
    ])
    ragMeetings = meetings
    root.innerHTML = `
      <div class="rag-layout">
        <aside class="rag-sidebar">
          <div class="card">
            <div class="section-title">Knowledge scope</div>
            <label class="meeting-check"><input id="rag-all" type="checkbox" onchange="toggleAllRagMeetings(this.checked)"><span><strong>All meetings</strong><br><small>Cross-meeting search</small></span></label>
            <div id="rag-meeting-list">${meetings.length ? meetings.map(m => `
              <label class="meeting-check"><input class="rag-meeting" type="checkbox" value="${m.id}"><span><strong>${escapeHtml(m.title)}</strong><br><small>${escapeHtml(m.date)}</small></span></label>
            `).join('') : '<div class="empty">Create a meeting and add a transcript first.</div>'}</div>
          </div>
          <div class="card">
            <div class="section-title">Add knowledge</div>
            <div class="form-group"><label for="rag-document">TXT, MD, PDF or DOCX</label><input id="rag-document" type="file" accept=".txt,.md,.pdf,.docx"></div>
            <div class="form-group"><label for="rag-document-meeting">Link to meeting</label><select id="rag-document-meeting"><option value="">General knowledge</option>${meetings.map(m => `<option value="${m.id}">${escapeHtml(m.title)}</option>`).join('')}</select></div>
            <button class="btn btn-outline" onclick="uploadRagDocument()">Upload & index</button>
            <div id="rag-upload-status" style="margin-top:8px;color:var(--muted)"></div>
          </div>
        </aside>
        <section class="card chat-shell">
          <div class="chat-header"><div><h2>Ask your meetings</h2><small style="color:var(--muted)">Hybrid retrieval · cited answers · local models</small></div>
            <select id="rag-model" aria-label="Answer model" style="width:auto">${renderRagModelOptions()}</select>
          </div>
          <div id="rag-stream" class="chat-stream" aria-live="polite">${ragMessages.length ? ragMessages.map(renderRagMessage).join('') : '<div class="empty">Select one or more meetings, then ask a question grounded in your records.</div>'}</div>
          <div class="composer">
            <div class="suggestions">${suggestions.suggestions.map(s => `<button class="suggestion" onclick="useRagSuggestion(this.textContent)">${escapeHtml(s)}</button>`).join('')}</div>
            <div class="composer-row"><textarea id="rag-question" placeholder="Ask about decisions, owners, deadlines, or changes across meetings…" onkeydown="ragKeydown(event)"></textarea><button id="rag-send" class="btn btn-primary" onclick="askRag()">Ask</button></div>
            <small style="color:var(--muted)">Answers are constrained to indexed evidence. Verify critical decisions in the cited transcript.</small>
          </div>
        </section>
      </div>`
  } catch (error) {
    root.innerHTML = `<div class="card"><strong>Could not load RAG workspace</strong><p style="color:var(--danger);margin-top:8px">${escapeHtml(error.message)}</p></div>`
  }
}

function toggleAllRagMeetings(checked) {
  document.querySelectorAll('.rag-meeting').forEach(input => { input.checked = checked })
}

function selectedRagMeetings() {
  return [...document.querySelectorAll('.rag-meeting:checked')].map(input => input.value)
}

function useRagSuggestion(text) {
  const input = document.getElementById('rag-question')
  input.value = text
  input.focus()
}

function ragKeydown(event) {
  if (event.key === 'Enter' && !event.shiftKey) { event.preventDefault(); askRag() }
}

function renderRagMessage(message) {
  if (message.role === 'user') return `<div class="message user">${escapeHtml(message.text)}</div>`
  const citations = (message.citations || []).map((source, index) => `
    <button class="citation" onclick='showCitation(${JSON.stringify(source).replace(/'/g, "&#39;")})'>
      <strong>[${index + 1}] ${escapeHtml(source.title || 'Meeting transcript')}</strong>
      ${source.start_time !== null ? `<span class="tag">${formatSeconds(source.start_time)}</span>` : ''}
      <br><small>${escapeHtml(source.excerpt)}</small>
    </button>`).join('')
  return `<div class="message assistant"><div class="md-body" style="border:0;padding:0;max-height:none">${safeMarkdown(message.text)}</div>
    <div class="message-meta"><span>${escapeHtml(message.model_used || 'No model')}</span><span>· ${escapeHtml(message.complexity || '')}</span><span>· ${escapeHtml(message.grounding_status || '')}</span><span>· ${message.latency_ms || 0} ms</span></div>${citations}</div>`
}

async function askRag() {
  const input = document.getElementById('rag-question')
  const button = document.getElementById('rag-send')
  const question = input.value.trim()
  const meetingIds = selectedRagMeetings()
  if (!question) return
  if (!meetingIds.length) { alert('Select at least one meeting for an authorized search scope.'); return }
  ragMessages.push({role:'user', text:question})
  const stream = document.getElementById('rag-stream')
  stream.innerHTML = ragMessages.map(renderRagMessage).join('') + '<div class="message assistant"><span class="spinner" style="display:inline-block;vertical-align:middle"></span> Retrieving evidence and generating…</div>'
  stream.scrollTop = stream.scrollHeight
  input.value = ''
  button.disabled = true
  try {
    const result = await api('POST', '/api/rag/ask', {question, meeting_ids:meetingIds, model:document.getElementById('rag-model').value, top_k:5})
    ragMessages.push({role:'assistant', ...result, text:result.answer})
  } catch (error) {
    ragMessages.push({role:'assistant', text:`Request failed: ${error.message}`, grounding_status:'ERROR', citations:[]})
  } finally {
    button.disabled = false
    stream.innerHTML = ragMessages.map(renderRagMessage).join('')
    stream.scrollTop = stream.scrollHeight
  }
}

function showCitation(source) {
  modal(`<h2>${escapeHtml(source.title || 'Source evidence')}</h2><p><span class="tag">Chunk ${escapeHtml(source.chunk_id)}</span>${source.start_time !== null ? `<span class="tag">${formatSeconds(source.start_time)}–${formatSeconds(source.end_time)}</span>` : ''}</p><div class="pre" style="margin-top:12px">${escapeHtml(source.excerpt)}</div><div class="modal-footer"><button class="btn btn-primary" onclick="this.closest('.modal-overlay').remove()">Close</button></div>`)
}

async function uploadRagDocument() {
  const file = document.getElementById('rag-document').files[0]
  const status = document.getElementById('rag-upload-status')
  if (!file) { status.textContent = 'Choose a document first.'; return }
  const form = new FormData(); form.append('document', file)
  const meeting = document.getElementById('rag-document-meeting').value
  if (meeting) form.append('meeting_id', meeting)
  status.innerHTML = '<span class="spinner" style="display:inline-block;vertical-align:middle"></span> Indexing…'
  try {
    const result = await api('POST', '/api/rag/documents', form, true)
    status.style.color = 'var(--success)'; status.textContent = `Indexed ${result.chunks_indexed} chunks.`
  } catch (error) { status.style.color = 'var(--danger)'; status.textContent = error.message }
}

// ── Action items and benchmarks ───────────────────────────────────────────
async function renderActionItems() {
  const root = document.getElementById('tab-actions')
  const meetings = await api('GET', '/meetings')
  root.innerHTML = `<div class="card" style="max-width:1000px;margin:auto"><h2>Action-items dashboard</h2><p style="color:var(--muted);margin:6px 0 18px">Extract proposed tasks from verified transcript evidence. Review before treating any assignment as confirmed.</p>
    <div class="row"><select id="actions-meeting" style="max-width:420px"><option value="">Choose a meeting</option>${meetings.map(m => `<option value="${m.id}">${escapeHtml(m.title)} · ${escapeHtml(m.date)}</option>`).join('')}</select><select id="actions-model" style="width:auto">${renderRagModelOptions()}</select><button class="btn btn-primary" onclick="loadActionItems()">Extract items</button></div>
    <div id="actions-results" style="margin-top:18px"><div class="empty">Select a meeting to identify tasks, proposed owners, and explicit due dates.</div></div></div>`
}

async function loadActionItems() {
  const meeting = document.getElementById('actions-meeting').value
  const output = document.getElementById('actions-results')
  if (!meeting) { output.innerHTML = '<div class="empty">Choose a meeting first.</div>'; return }
  output.innerHTML = '<div class="empty"><span class="spinner" style="display:inline-block"></span><br><br>Extracting grounded action items…</div>'
  try {
    const data = await api('POST', '/api/rag/action-items', {question:'Extract action items', meeting_ids:[meeting], model:document.getElementById('actions-model').value, top_k:8})
    output.innerHTML = data.items.length ? data.items.map((item, i) => `<div class="prompt-card"><div class="row"><span class="tag">Proposed</span><strong>${i + 1}. ${escapeHtml(item.task || item.description || 'Action item')}</strong></div><p style="margin-top:8px">Owner: ${escapeHtml(item.proposed_assignee || item.proposedAssignee || item.assignee || 'Not explicitly stated')} · Due: ${escapeHtml(item.due_date || item.dueDate || 'Not explicitly stated')} · Priority: ${escapeHtml(item.priority || 'Unspecified')}</p><small>${escapeHtml(item.evidence || item.source || item.sourceCitation || '')}</small></div>`).join('') : '<div class="empty">No structured action items were returned. The model may be unavailable or the evidence may not contain explicit tasks.</div>'
  } catch(error) { output.innerHTML = `<div class="empty" style="color:var(--danger)">${escapeHtml(error.message)}</div>` }
}

async function renderBenchmarks() {
  const root = document.getElementById('tab-benchmarks')
  root.innerHTML = '<div class="empty"><span class="spinner" style="display:inline-block"></span><br><br>Loading benchmark report…</div>'
  try {
    const data = await api('GET', '/api/rag/benchmarks')
    if (!data.runs.length) {
      root.innerHTML = '<div class="card" style="max-width:1000px;margin:auto"><h2>Model benchmarks</h2><div class="empty">No measured benchmark run exists yet.<br><br><code>python evaluation/benchmark_models.py</code><br><br>Results will appear here after Ollama models are installed and the benchmark is executed.</div></div>'
      return
    }
    const best = data.runs[0]
    root.innerHTML = `<div style="max-width:1100px;margin:auto"><div class="card"><h2>Model benchmarks</h2><p style="color:var(--muted);margin:6px 0 16px">Measured on identical questions and retrieval settings. No synthetic scores are shown.</p><div class="metric-grid"><div class="metric">Completed runs<strong>${data.runs.length}</strong></div><div class="metric">Latest model<strong style="font-size:16px">${escapeHtml(best.model || best.configuration)}</strong></div><div class="metric">Mean latency<strong>${escapeHtml(best.mean_latency_ms ?? '—')} ms</strong></div><div class="metric">Grounded rate<strong>${escapeHtml(best.grounded_rate ?? '—')}</strong></div></div></div>
      <div class="card" style="overflow:auto"><table style="width:100%;border-collapse:collapse"><thead><tr><th>Configuration</th><th>Questions</th><th>Mean latency</th><th>P95</th><th>Correctness</th><th>Unsupported claims</th></tr></thead><tbody>${data.runs.map(run => `<tr><td>${escapeHtml(run.configuration || run.model)}</td><td>${escapeHtml(run.questions)}</td><td>${escapeHtml(run.mean_latency_ms)} ms</td><td>${escapeHtml(run.p95_latency_ms)} ms</td><td>${escapeHtml(run.correctness ?? 'N/A')}</td><td>${escapeHtml(run.unsupported_claim_rate ?? 'N/A')}</td></tr>`).join('')}</tbody></table></div></div>`
  } catch(error) { root.innerHTML = `<div class="card"><strong>Benchmark report unavailable</strong><p style="color:var(--danger);margin-top:8px">${escapeHtml(error.message)}</p></div>` }
}

// Init
loadServerInfo()
renderMeetings()
