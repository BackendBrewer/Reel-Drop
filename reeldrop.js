'use strict';

const API_BASE = /* REELDROP_API_BASE */ '';
const CLOUD_MODE = Boolean(API_BASE);
const YOUTUBE_MAINTENANCE = true;
const $ = (selector) => document.querySelector(selector);
const form = $('#downloadForm');
const input = $('#videoUrl');
const quality = $('#quality');
const outputFormat = $('#outputFormat');
const statusBox = $('#status');
const summary = $('#summary');
const picker = $('#picker');
const source = $('#source');
const sample = $('#sample');
const modal = $('#modal');
const items = $('#items');
let connected = false;
let busy = false;

function readStorage(key) {
  try { return localStorage.getItem(key); } catch { return null; }
}
function writeStorage(key, value) {
  try { localStorage.setItem(key, value); } catch { /* Storage can be disabled. */ }
}
function element(tag, text, className = '') {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  if (className) node.className = className;
  return node;
}
function setStatus(text = '', state = '') {
  statusBox.replaceChildren();
  if (text) statusBox.textContent = text;
  statusBox.dataset.state = state;
}
function clearDetails() {
  summary.replaceChildren();
  setStatus();
}
function clearChoices() {
  source.replaceChildren();
  picker.hidden = true;
}
function setBusy(value) {
  busy = value;
  for (const control of form.querySelectorAll('button, input, select')) control.disabled = value;
  sample.disabled = value;
  form.setAttribute('aria-busy', String(value));
}
function bytesLabel(size) {
  return `${(size / 1048576).toFixed(2)} MB`;
}
function timeLabel(seconds) {
  const n = Math.max(0, Math.round(seconds));
  return [Math.floor(n / 3600), Math.floor(n / 60) % 60, n % 60]
    .slice(n >= 3600 ? 0 : 1).map((v) => String(v).padStart(2, '0')).join(':');
}

// Keep the previous theme preference and download history across frontend updates.
function applyTheme(dark) {
  document.body.classList.toggle('dark', dark);
  $('#theme').setAttribute('aria-pressed', String(dark));
}
applyTheme(readStorage('theme') === 'dark');
$('#theme').addEventListener('click', () => {
  const dark = !document.body.classList.contains('dark');
  applyTheme(dark);
  writeStorage('theme', dark ? 'dark' : 'light');
});
if (CLOUD_MODE) {
  $('#modeLabel').textContent = 'Private online mode';
  $('#cloudNote').hidden = false;
  $('#sourceHelp').textContent = 'Approved video platforms and direct media links. Sites may restrict cloud requests or require verification. Live, protected, and JavaScript-only streams are not supported.';
}

function showModal(title) {
  $('#modalHeading').textContent = title;
  items.replaceChildren();
  modal.showModal();
}
$('#closeBtn').addEventListener('click', () => modal.close());

function readHistory() {
  try {
    const data = JSON.parse(readStorage('reels') || '[]');
    return Array.isArray(data) ? data.filter((r) => typeof r?.name === 'string' && typeof r.when === 'string').slice(0, 20) : [];
  } catch { return []; }
}
function saveHistory(rows) {
  writeStorage('reels', JSON.stringify(rows.slice(0, 20)));
  updateRecent();
}
function renderHistory() {
  const rows = readHistory();
  items.replaceChildren();
  if (!rows.length) {
    items.append(element('p', 'No download requests in this browser yet.'));
    return;
  }
  rows.forEach((entry, index) => {
    const row = element('div', null, 'history-row');
    const content = element('div');
    const remove = element('button', 'Remove', 'secondary');
    remove.type = 'button';
    remove.setAttribute('aria-label', `Remove ${entry.name} from history`);
    remove.addEventListener('click', () => {
      rows.splice(index, 1);
      saveHistory(rows);
      renderHistory();
    });
    content.append(element('strong', entry.name), element('small', entry.when));
    row.append(content, remove);
    items.append(row);
  });
  const clear = element('button', 'Clear history', 'secondary');
  clear.type = 'button';
  clear.addEventListener('click', () => { saveHistory([]); renderHistory(); });
  items.append(clear);
}
$('#historyBtn').addEventListener('click', () => { showModal('Download history'); renderHistory(); });

// The access key is only sent during sign-in. The API issues an HttpOnly cookie.
async function sessionStatus() {
  const response = await fetch(`${API_BASE}/session`, { credentials: 'include', cache: 'no-store' });
  if (response.status === 204) return true;
  if (response.status === 401) return false;
  throw new Error('Session service unavailable');
}
async function requestAccess() {
  if (!CLOUD_MODE || connected) return true;
  try {
    if (await sessionStatus()) { connected = true; return true; }
  } catch {
    setStatus('Could not connect to the secure session service. Check the backend and retry.', 'error');
    return false;
  }
  const dialog = $('#cloudAccess');
  const field = $('#cloudKey');
  const remember = $('#cloudRemember');
  const error = $('#cloudAccessError');
  const connect = $('#cloudConnect');
  const cancel = $('#cloudCancel');
  remember.checked = false;
  error.textContent = '';
  return new Promise((resolve) => {
    let pending = false;
    function finish(accepted) {
      connected = accepted;
      field.value = '';
      dialog.oncancel = null;
      $('#accessForm').onsubmit = null;
      cancel.onclick = null;
      dialog.close();
      resolve(accepted);
    }
    async function signIn() {
      if (pending) return;
      const key = field.value.trim();
      if (!key) { field.focus(); return; }
      pending = true;
      [connect, cancel, field, remember].forEach((control) => { control.disabled = true; });
      error.textContent = 'Connecting securely...';
      try {
        const response = await fetch(`${API_BASE}/session`, {
          method: 'POST', credentials: 'include',
          headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${key}` },
          body: JSON.stringify({ remember: remember.checked }),
        });
        field.value = '';
        if (response.status === 401) { error.textContent = 'Access key rejected.'; return; }
        if (response.status === 429) { error.textContent = 'Too many attempts. Try again in a minute.'; return; }
        if (response.status !== 204) throw new Error('Login failed');
        if (!await sessionStatus()) {
          error.textContent = 'Your browser did not retain the secure cookie. Allow partitioned cookies for ReelDrop.';
          return;
        }
        finish(true);
      } catch {
        field.value = '';
        error.textContent = 'Could not connect. Please try again.';
      } finally {
        pending = false;
        [connect, cancel, field, remember].forEach((control) => { control.disabled = false; });
      }
    }
    $('#accessForm').onsubmit = (event) => { event.preventDefault(); signIn(); };
    cancel.onclick = () => { if (!pending) finish(false); };
    dialog.oncancel = (event) => { event.preventDefault(); if (!pending) finish(false); };
    dialog.showModal();
    field.focus();
  });
}
$('#help').addEventListener('click', () => {
  showModal(CLOUD_MODE ? 'Online access' : 'Local setup');
  if (!CLOUD_MODE) {
    items.append(element('p', 'Install Python 3.11+, FFmpeg and ffprobe. Node.js and Chrome or Edge are needed for dynamic page scans.'),
      element('p', 'Run Start.cmd and keep the terminal open. ReelDrop runs on this device at 127.0.0.1:8917.'));
    return;
  }
  items.append(element('p', 'ReelDrop uses a private access key and secure browser sessions. You can stay signed in for 7 days on a trusted device.'),
    element('p', 'The server allows one job at a time, up to 50 MiB per file. Some sources reject automated cloud requests.'));
  const signOut = element('button', 'Sign out', 'secondary');
  signOut.type = 'button';
  signOut.addEventListener('click', async () => {
    signOut.disabled = true;
    try {
      const response = await fetch(`${API_BASE}/session/logout`, {
        method: 'POST', credentials: 'include', headers: { 'Content-Type': 'application/json' }, body: '{}',
      });
      if (response.status !== 204) throw new Error('Sign-out failed');
      connected = false;
      modal.close();
      setStatus('Signed out.', 'success');
    } catch {
      signOut.textContent = 'Sign-out failed. Retry.';
      signOut.disabled = false;
    }
  });
  items.append(signOut);
});

function showChoices(choices) {
  clearChoices();
  source.add(new Option('Choose a video...', ''));
  for (const item of choices) source.add(new Option(`${item.title} / ${item.kind} / ${item.host}`, item.id));
  $('#count').textContent = `${choices.length} ${choices.length === 1 ? 'source' : 'sources'} found`;
  picker.hidden = false;
  if (choices.length === 1) source.selectedIndex = 1;
  setStatus(choices.length === 1 ? 'Source ready. Check the details or download.' : 'Choose a source before downloading.');
}
function showDetails(info) {
  const text = element('div');
  summary.replaceChildren();
  text.append(element('strong', info.title || 'Video'));
  if (info.partial) {
    text.append(element('p', info.author || 'YouTube'), element('p', 'Only basic details are available from this source.'));
  } else {
    const meta = [info.duration != null ? timeLabel(info.duration) : 'Duration unknown', info.height ? `${info.height}p` : null,
      info.ext?.toUpperCase(), info.size ? `About ${bytesLabel(info.size)}` : 'Size unknown'].filter(Boolean).join(' · ');
    text.append(element('p', [info.platform, info.kind].filter(Boolean).join(' · ')), element('p', meta));
    const formats = Array.isArray(info.heights) && info.heights.length ? `Available resolutions: ${info.heights.map((h) => `${h}p`).join(', ')}` : 'Source did not report resolutions.';
    text.append(element('p', formats + (info.silent ? ' No audio detected.' : '')));
    const chosen = (info.output_format || outputFormat.value).toUpperCase();
    text.append(element('p', 'Save as ' + chosen + (info.ext && info.ext.toUpperCase() !== chosen ? ' · Final size may differ after conversion.' : '')));
  }
  if (typeof info.poster === 'string' && /^data:image\/(jpeg|png|webp);base64,/.test(info.poster)) {
    const image = element('img');
    image.alt = 'Video thumbnail';
    image.src = info.poster;
    summary.append(image);
  }
  summary.append(text);
  setStatus();
  if (info.reason || info.verification) {
    setStatus(info.reason || 'YouTube requested sign-in or verification.', 'error');
  }
}
function showScanError(error, scan) {
  setStatus(error, 'error');
  if (!scan || (!scan.manualLink && !error.startsWith('No public video found'))) return;
  if (scan.manualLink) {
    const links = [...(scan.hostPages || [])].sort((a, b) => Number(b.generated) - Number(a.generated));
    setStatus('The source may require an extra step. Review its download options.');
    for (const item of links) {
      try {
        const url = new URL(item.url);
        if (url.protocol !== 'https:' || url.username || url.password) continue;
        const link = element('a', `${item.generated ? 'Open download options' : 'Open file page'} — ${url.hostname} — ${item.title}`);
        link.href = url.href;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        statusBox.append(link);
      } catch { /* Invalid source links are omitted. */ }
    }
  } else if (scan.rendered === false) {
    setStatus('No static video found. The browser scan did not finish.', 'error');
  } else if (scan.checked) {
    setStatus(`Checked ${scan.checked} linked pages. No public video was found.`, 'error');
  } else if (scan.players === 0) {
    setStatus('No embedded video found. Paste the page where the video actually plays.', 'error');
  }
}
function showProgress(event) {
  const parts = [event.track || 'Media', `${event.mb} MB`];
  if (event.pct != null) parts.push(`${event.pct}%`);
  if (event.speed) parts.push(`${(event.speed / 1048576).toFixed(2)} MB/s`);
  if (event.eta != null) parts.push(`${timeLabel(event.eta)} left`);
  setStatus(parts.join(' · '));
  const bar = element('progress');
  bar.max = 100;
  bar.setAttribute('aria-label', 'Current track progress');
  if (event.pct != null) bar.value = event.pct;
  statusBox.append(bar);
}
function saveVideo(file) {
  if (!/^\/file\/[a-f0-9]{40}$/.test(file.file)) throw new Error('Invalid file link');
  const link = element('a');
  link.href = API_BASE + file.file;
  link.rel = 'noreferrer';
  link.download = file.name;
  link.hidden = true;
  document.body.append(link);
  link.click();
  link.remove();
  setStatus(`Download requested — ${file.name} (${bytesLabel(file.size)})`, 'success');
  saveHistory([{ name: file.name, when: new Date().toLocaleString() }, ...readHistory()]);
}

// NDJSON is streamed from Python. Cancel the reader once a terminal event arrives.
async function* readEvents(response) {
  if (!response.body) throw new Error('Response stream unavailable');
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  try {
    while (true) {
      const { done, value } = await reader.read();
      buffer += decoder.decode(value, { stream: !done });
      const lines = buffer.split('\n');
      buffer = lines.pop();
      for (const line of lines) if (line.trim()) yield JSON.parse(line);
      if (done) {
        if (buffer.trim()) yield JSON.parse(buffer);
        return;
      }
    }
  } finally {
    try { await reader.cancel(); } catch { /* It may already be closed. */ }
    reader.releaseLock();
  }
}
function isYouTubeLink(value) {
  let candidate = value.trim().replace(/^["'\u201c]|["'\u201d]$/g, '').trim();
  const markdown = candidate.match(/^\[[^\]]*\]\((https?:\/\/\S+)\)$/i);
  if (markdown) candidate = markdown[1];
  else if (/\s|^[<(]/.test(candidate)) {
    const links = candidate.match(/https?:\/\/[^\s<>"']+/gi) || [];
    if (links.length !== 1) return false;
    candidate = links[0];
  }
  if (candidate.startsWith('//')) candidate = 'https:' + candidate;
  else if (!/^[a-z][a-z\d+.-]*:/i.test(candidate)) candidate = 'https://' + candidate;
  try {
    const url = new URL(candidate);
    if (!['http:', 'https:'].includes(url.protocol)) return false;
    const host = url.hostname.toLowerCase().replace(/\.$/, '');
    return ['youtube.com', 'youtu.be', 'youtube-nocookie.com']
      .some(domain => host === domain || host.endsWith('.' + domain));
  } catch {
    return false;
  }
}
function showPlatformMaintenance(url) {
  if (!YOUTUBE_MAINTENANCE || !isYouTubeLink(url)) return false;
  setStatus("YouTube is temporarily unavailable while we're working on improvements. Please use another supported platform for now.", 'maintenance');
  return true;
}
async function prepare(url, preview = false, scan = false) {
  if (busy) return;
  if (showPlatformMaintenance(url)) return;
  if (!picker.hidden && !source.value && !scan) {
    setStatus('Choose a video first.');
    source.focus();
    return;
  }
  setBusy(true);
  try {
    if (!await requestAccess()) return;
    clearDetails();
    setStatus(preview ? 'Reading video details...' : 'Preparing video...');
    const response = await fetch(`${API_BASE}/prepare`, {
      method: 'POST', credentials: CLOUD_MODE ? 'include' : 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url, preview, scan, source: source.value, quality: url === 'afterglow' ? 'best' : quality.value, format: outputFormat.value }),
    });
    if (response.status === 401) {
      connected = false;
      setStatus('Your secure session expired. Try again to sign in.', 'error');
      return;
    }
    if (response.status === 429) { setStatus('Too many requests. Wait a minute and try again.', 'error'); return; }
    if (response.status === 503) { setStatus('Processing server unavailable. Try again later.', 'error'); return; }
    if (!response.ok) throw new Error(`Server returned ${response.status}`);
    let pageScan = null;
    for await (const event of readEvents(response)) {
      if (event.pageScan) pageScan = event.pageScan;
      if (event.error) {
        if (event.error.includes('Selection expired')) clearChoices();
        showScanError(event.error, pageScan);
        return;
      }
      if (event.choices) { showChoices(event.choices); return; }
      if (event.info) { showDetails(event.info); return; }
      if (event.file) { saveVideo(event); return; }
      if (event.status) setStatus(event.status);
      if (event.mb != null) showProgress(event);
    }
    throw new Error('Processing ended unexpectedly');
  } catch {
    setStatus(CLOUD_MODE ? 'Connection to the processing server was interrupted. Retry in a moment.' : 'Connection interrupted. Make sure ReelDrop is running.', 'error');
  } finally {
    setBusy(false);
    if (!picker.hidden && !source.value) source.focus();
  }
}
function resetInput() {
  clearChoices();
  clearDetails();
  showPlatformMaintenance(input.value);
}
input.addEventListener('input', resetInput);
for (const control of [quality, outputFormat]) {
  control.addEventListener('change', () => {
    clearDetails();
    showPlatformMaintenance(input.value);
  });
}
source.addEventListener('change', () => { clearDetails(); if (source.value) prepare(input.value.trim(), true); });
form.addEventListener('submit', (event) => { event.preventDefault(); prepare(input.value.trim()); });
$('#details').addEventListener('click', () => { if (input.reportValidity()) prepare(input.value.trim(), true); });
$('#scan').addEventListener('click', () => {
  if (input.reportValidity()) { clearChoices(); prepare(input.value.trim(), true, true); }
});
$('#paste').addEventListener('click', async () => {
  input.focus();
  try {
    input.value = (await navigator.clipboard.readText()).replace(/[\r\n]+/g, ' ').slice(0, 8192);
    resetInput();
  } catch { setStatus('Use Ctrl + V to paste your link.'); }
});
input.addEventListener('paste', (event) => {
  const value = event.clipboardData?.getData('text');
  if (value && /[\r\n]/.test(value)) {
    event.preventDefault();
    input.setRangeText(value.replace(/[\r\n]+/g, ' '), input.selectionStart, input.selectionEnd, 'end');
    resetInput();
  }
});
const previewDialog = $('#preview');
const clip = $('#clip');
$('#watch').addEventListener('click', () => {
  previewDialog.showModal();
  clip.play().catch(() => { /* Native controls remain available. */ });
});
$('#dismiss').addEventListener('click', () => previewDialog.close());
previewDialog.addEventListener('close', () => clip.pause());
sample.addEventListener('click', () => { previewDialog.close(); clearChoices(); prepare('afterglow'); });


function updateRecent() {
  const rows = readHistory().slice(0, 3);
  $('#recent').hidden = !rows.length;
  $('#recent details').open = false;
  $('#recentSummary').textContent = rows.length === 1 ? 'Latest request in this browser' : 'Last ' + rows.length + ' requests in this browser';
  $('#recentList').replaceChildren(...rows.map(({name, when}) => {
    const row = element('div', null, 'history-row');
    row.append(element('strong', name), element('small', when));
    return row;
  }));
}
updateRecent();
window.addEventListener('storage', (event) => {
  if (event.key === 'reels' || event.key === null) {
    updateRecent();
    if (modal.open && $('#modalHeading').textContent === 'Download history') renderHistory();
  }
});
$('#manage').onclick = () => $('#historyBtn').click();
$('#trySample').onclick = () => $('#watch').click();

const platformTips = {
  YouTube: 'Copy the Share link from one video or Short. Avoid playlist and channel links.',
  Instagram: 'Use Copy link on a public Reel or video post.',
  TikTok: 'Open a public video and choose Share, then Copy link.',
  Facebook: 'Copy a public video or Reel link instead of a group or profile address.',
  X: 'Copy the address of the post containing the video.',
  Vimeo: 'Use a public video page, including its numeric video ID.',
  Dailymotion: 'Copy the video page or its dai.ly share link.',
  Reddit: 'Use the permalink of a public video post.',
  Pinterest: 'Copy the individual video Pin link.',
  Twitch: 'Choose a clip or recorded broadcast. Live channels are unsupported.',
  Snapchat: 'Use the share address of a public Spotlight video.',
  Rumble: 'Copy a single public video page.',
  Bilibili: 'Copy a video page or its b23.tv short link.',
  Bluesky: 'Copy the link to a public post containing a video.',
  LinkedIn: 'Copy the link to a public video post. Full linkedin.com post URLs and lnkd.in share links are accepted; the post must be accessible without signing in.',
  Telegram: 'Copy the t.me link to one public channel post.',
  VK: 'Use a public video page on VK or VK Video.'
};
if (CLOUD_MODE) $('#availability').textContent = 'Only platforms enabled by your server can be used. Public videos may still require verification.';
function platformGuide(selected) {
  showModal('Platform guide');
  const select = element('select');
  select.setAttribute('aria-label', 'Platform');
  const available = Object.keys(platformTips)
    .filter(name => !YOUTUBE_MAINTENANCE || name !== 'YouTube');
  for (const name of available) select.add(new Option(name, name));
  selected = available.includes(selected) ? selected : available[0];
  select.value = selected;
  const tip = element('p', platformTips[selected]);
  select.onchange = () => { tip.textContent = platformTips[select.value]; };
  const go = element('button', 'Enter video link', 'primary');
  go.onclick = () => { modal.close(); input.focus(); };
  items.append(select, tip, element('p', $('#availability').textContent), go);
  select.focus();
}
document.querySelectorAll('[data-platform]').forEach(button => {
  button.onclick = () => platformGuide(button.dataset.platform);
});
$('[data-platform="YouTube"]').hidden = YOUTUBE_MAINTENANCE;
$('#allPlatforms').onclick = () => platformGuide();

const pages = {
  About: ['ReelDrop helps you inspect and save videos you own or have permission to download. You can check file details, choose a resolution or look for clips embedded in a page.'],
  Privacy: ['This browser stores your theme and up to 20 requested filenames and times. Use History to clear them. Anyone using this browser profile can view those entries.',
    CLOUD_MODE ? 'Your link goes to the processing server, which requests the video from the source. The server uses temporary files and may log errors. Signing in uses a secure cookie. Sign out through Help on shared devices.' : 'Your local Python server processes links and contacts the source. Temporary files are normally removed after transfer or expiry.'],
  Terms: ['Only save content you own or have permission to download. Respect the source site’s terms and access restrictions. Keep any private access key to yourself.', 'Availability, format and quality depend on the source. Verify the saved file before deleting your original.']
};
document.querySelectorAll('[data-page]').forEach(button => {
  button.onclick = () => {
    const page = button.dataset.page;
    showModal(page);
    items.append(...pages[page].map(text => element('p', text)));
  };
});
