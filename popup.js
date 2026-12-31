// =========================================================================
// Sandbox bridge (ffmpeg.wasm runs inside sandbox.html)
// =========================================================================
const sandboxFrame = document.createElement('iframe');
sandboxFrame.src = chrome.runtime.getURL('sandbox.html');
sandboxFrame.style.display = 'none';
document.body.appendChild(sandboxFrame);

const pending = new Map(); // jobId -> { resolve, reject }
let jobSeq = 0;

window.addEventListener('message', (event) => {
  const { type, jobId, data, error } = event.data || {};
  const job = pending.get(jobId);
  if (!job) return;

  if (type === 'merge-result' || type === 'transcode-result') {
    pending.delete(jobId);
    job.resolve(new Blob([data], { type: 'video/mp4' }));
  } else if (type === 'merge-error' || type === 'transcode-error') {
    pending.delete(jobId);
    job.reject(new Error(error));
  } else if (type === 'ffmpeg-log') {
    const s = document.getElementById('status');
    if (s) s.textContent = (data?.message || '').slice(0, 90);
  }
});

function mergeWithFfmpeg(buffers) {
  return new Promise((resolve, reject) => {
    const jobId = `hls_${++jobSeq}`;
    pending.set(jobId, { resolve, reject });
    sandboxFrame.contentWindow.postMessage(
      { type: 'merge', jobId, buffers }, '*', buffers
    );
  });
}

function mergeDashWithFfmpeg(videoBufs, audioBufs) {
  return new Promise((resolve, reject) => {
    const jobId = `dash_${++jobSeq}`;
    pending.set(jobId, { resolve, reject });
    sandboxFrame.contentWindow.postMessage(
      { type: 'merge-dash', jobId, videoBufs, audioBufs }, '*',
      [...videoBufs, ...audioBufs]
    );
  });
}

function transcodeWithFfmpeg(buffer, target) {
  return new Promise((resolve, reject) => {
    const jobId = `tx_${++jobSeq}`;
    pending.set(jobId, { resolve, reject });
    sandboxFrame.contentWindow.postMessage(
      { type: 'transcode', jobId, buffer, target }, '*', [buffer]
    );
  });
}

// =========================================================================
// Popup entry point
// =========================================================================
document.addEventListener('DOMContentLoaded', async () => {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (!tab) return;

  const data = await chrome.storage.session.get(`streams_${tab.id}`);
  const streams = data[`streams_${tab.id}`] || [];
  const listEl = document.getElementById('stream-list');
  listEl.innerHTML = '';

  if (!streams.length) {
    listEl.innerHTML =
      '<p>No streams detected. Play the video for a few seconds, then reopen.</p>' +
      '<p style="font-size:11px;color:#666">If still empty: reload the page after ' +
      'installing the extension, then play.</p>';
    return;
  }

  for (const s of streams) {
    const div = document.createElement('div');
    div.className = 'stream';
    div.innerHTML = `<div class="url">${s.url}</div><div class="qualities"></div>`;
    listEl.appendChild(div);
    const q = div.querySelector('.qualities');

    if (s.kind === 'hls')       await renderHlsQualities(s.url, q);
    else if (s.kind === 'dash') await renderDashQualities(s.url, q);
    else                        await renderDirectFile(s.url, q);
  }
});

// =========================================================================
// HLS
// =========================================================================
async function renderHlsQualities(masterUrl, container) {
  try {
    const text = await (await fetch(masterUrl)).text();

    if (!text.includes('#EXT-X-STREAM-INF')) {
      const btn = document.createElement('button');
      btn.textContent = 'Download (single quality)';
      btn.onclick = () => downloadHlsVariant(masterUrl, btn);
      container.appendChild(btn);
      return;
    }

    const lines = text.split('\n');
    const variants = [];
    for (let i = 0; i < lines.length; i++) {
      if (lines[i].startsWith('#EXT-X-STREAM-INF')) {
        const m = lines[i].match(/RESOLUTION=(\d+)x(\d+)/);
        const next = lines[i + 1]?.trim();
        if (next && !next.startsWith('#')) {
          variants.push({
            url: new URL(next, masterUrl).href,
            height: m ? parseInt(m[2], 10) : 0
          });
        }
      }
    }
    variants.sort((a, b) => b.height - a.height);

    for (const v of variants) {
      const label = document.createElement('label');
      const radio = document.createElement('input');
      radio.type = 'radio';
      radio.name = 'hls-' + masterUrl.slice(-8);
      radio.value = v.url;
      label.append(radio, ` ${v.height ? v.height + 'p' : 'unknown'}`);
      container.appendChild(label);
    }

    const btn = document.createElement('button');
    btn.textContent = 'Download Selected Quality';
    btn.onclick = () => {
      const sel = container.querySelector('input:checked');
      if (!sel) return alert('Pick a quality first.');
      btn.disabled = true;
      downloadHlsVariant(sel.value, btn);
    };
    container.appendChild(btn);
  } catch (e) {
    container.textContent = 'HLS parse error: ' + e.message;
  }
}

async function downloadHlsVariant(mediaPlaylistUrl, btnEl) {
  const statusEl = document.getElementById('status');
  try {
    statusEl.textContent = 'Fetching media playlist…';
    const text = await (await fetch(mediaPlaylistUrl)).text();

    if (text.includes('#EXT-X-KEY:') && !text.includes('METHOD=NONE')) {
      throw new Error('HLS is AES-128 encrypted — needs key handling (not implemented).');
    }

    const segments = text.split('\n')
      .map(l => l.trim())
      .filter(l => l && !l.startsWith('#'))
      .map(l => new URL(l, mediaPlaylistUrl).href);

    if (!segments.length) throw new Error('No segments in playlist.');

    statusEl.textContent = `Downloading ${segments.length} segments…`;
    const bufs = [];
    for (let i = 0; i < segments.length; i++) {
      bufs.push(await (await fetch(segments[i])).arrayBuffer());
      statusEl.textContent = `Segment ${i + 1}/${segments.length}`;
    }

    statusEl.textContent = 'Muxing with ffmpeg…';
    const mp4 = await mergeWithFfmpeg(bufs);
    const url = URL.createObjectURL(mp4);
    await chrome.downloads.download({ url, filename: 'video.mp4' });
    URL.revokeObjectURL(url);
    statusEl.textContent = 'Download started ✓';
  } catch (e) {
    statusEl.textContent = 'HLS error: ' + e.message;
    btnEl.disabled = false;
  }
}

// =========================================================================
// DASH (SegmentTemplate-based manifests)
// =========================================================================
async function renderDashQualities(mpdUrl, container) {
  try {
    const xml = new DOMParser().parseFromString(
      await (await fetch(mpdUrl)).text(), 'application/xml');
    const period = xml.querySelector('Period');
    if (!period) throw new Error('No <Period>');

    const videoReps = [], audioReps = [];
    for (const set of period.querySelectorAll('AdaptationSet')) {
      const mime = (set.getAttribute('mimeType')
                 || set.getAttribute('contentType') || '').toLowerCase();
      const isVideo = mime.startsWith('video');
      const isAudio = mime.startsWith('audio');
      if (!isVideo && !isAudio) continue;

      for (const rep of set.querySelectorAll('Representation')) {
        const base = rep.querySelector('BaseURL')?.textContent?.trim();
        const id = rep.getAttribute('id') || '';
        const bw = rep.getAttribute('bandwidth') || '';
        const height = parseInt(rep.getAttribute('height') || '0', 10);
        const tpl = set.querySelector('SegmentTemplate')
                 || rep.querySelector('SegmentTemplate');
        if (!tpl) continue;

        const initTpl = tpl.getAttribute('initialization');
        const mediaTpl = tpl.getAttribute('media');
        const startNum = parseInt(tpl.getAttribute('startNumber') || '1', 10);
        const duration = parseFloat(tpl.getAttribute('duration') || '0');
        const timescale = parseFloat(tpl.getAttribute('timescale') || '1');
        const periodDur = parseDuration(period.getAttribute('duration') || '0');
        const count = duration > 0 ? Math.ceil(periodDur / (duration / timescale)) : 0;
        const ctx = { repId: id, bandwidth: bw };

        const entry = {
          base: base ? new URL(base, mpdUrl).href : mpdUrl,
          init: initTpl ? expandTpl(initTpl, { ...ctx, number: startNum }) : null,
          media: mediaTpl, ctx, startNum, count, height
        };
        (isVideo ? videoReps : audioReps).push(entry);
      }
    }

    videoReps.sort((a, b) => b.height - a.height);
    if (!videoReps.length) { container.textContent = 'No video Representations.'; return; }

    for (const v of videoReps) {
      const label = document.createElement('label');
      const radio = document.createElement('input');
      radio.type = 'radio';
      radio.name = 'dash-' + mpdUrl.slice(-8);
      radio.value = JSON.stringify({ v, a: audioReps[0] || null });
      label.append(radio, ` ${v.height || '?'}p`);
      container.appendChild(label);
    }

    const btn = document.createElement('button');
    btn.textContent = 'Download Selected Quality';
    btn.onclick = () => {
      const sel = container.querySelector('input:checked');
      if (!sel) return alert('Pick a quality first.');
      btn.disabled = true;
      const { v, a } = JSON.parse(sel.value);
      downloadDash(v, a, btn);
    };
    container.appendChild(btn);
  } catch (e) {
    container.textContent = 'DASH parse error: ' + e.message;
  }
}

function expandTpl(tpl, { repId, bandwidth, number }) {
  return tpl
    .replace(/\$RepresentationID\$/g, repId || '')
    .replace(/\$Bandwidth\$/g, bandwidth || '')
    .replace(/\$Number(?:%0(\d+)d)?\$/g, (_, p) =>
      p ? String(number).padStart(+p, '0') : String(number));
}

function parseDuration(iso) {
  const m = /P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:([\d.]+)S)?/.exec(iso);
  if (!m) return 0;
  return (+m[1] || 0) * 86400 + (+m[2] || 0) * 3600 + (+m[3] || 0) * 60
       + (parseFloat(m[4]) || 0);
}

async function downloadDash(v, a, btnEl) {
  const statusEl = document.getElementById('status');
  try {
    const videoBufs = [];
    if (v.init) videoBufs.push(await (await fetch(new URL(v.init, v.base).href)).arrayBuffer());
    for (let i = 0; i < v.count; i++) {
      const u = new URL(expandTpl(v.media, { ...v.ctx, number: v.startNum + i }), v.base).href;
      videoBufs.push(await (await fetch(u)).arrayBuffer());
      statusEl.textContent = `Video ${i + 1}/${v.count}`;
    }

    const audioBufs = [];
    if (a) {
      if (a.init) audioBufs.push(await (await fetch(new URL(a.init, a.base).href)).arrayBuffer());
      for (let i = 0; i < a.count; i++) {
        const u = new URL(expandTpl(a.media, { ...a.ctx, number: a.startNum + i }), a.base).href;
        audioBufs.push(await (await fetch(u)).arrayBuffer());
      }
    }

    statusEl.textContent = 'Muxing with ffmpeg…';
    const mp4 = await mergeDashWithFfmpeg(videoBufs, audioBufs);
    const url = URL.createObjectURL(mp4);
    await chrome.downloads.download({ url, filename: 'video.mp4' });
    URL.revokeObjectURL(url);
    statusEl.textContent = 'Download started ✓';
  } catch (e) {
    statusEl.textContent = 'DASH error: ' + e.message;
    btnEl.disabled = false;
  }
}

// =========================================================================
// Direct MP4 / WebM — download or transcode to a chosen resolution
// =========================================================================
async function renderDirectFile(url, container) {
  const orig = document.createElement('button');
  orig.textContent = 'Download original quality';
  orig.onclick = () => {
    const name = decodeURIComponent(new URL(url).pathname.split('/').pop() || 'video.mp4');
    chrome.downloads.download({ url, filename: name });
  };
  container.appendChild(orig);

  const wrap = document.createElement('div');
  wrap.style.cssText = 'margin-top:8px';
  wrap.innerHTML = `
    <label style="font-size:12px">Convert to:
      <select class="target">
        <option value="640:360">360p</option>
        <option value="854:480">480p</option>
        <option value="1280:720">720p</option>
        <option value="1920:1080">1080p</option>
      </select>
    </label>
    <div><button class="do-tx">Transcode &amp; Download</button></div>
    <div class="warn" style="font-size:11px;color:#b00;margin-top:4px"></div>
  `;
  container.appendChild(wrap);

  const btn  = wrap.querySelector('.do-tx');
  const warn = wrap.querySelector('.warn');

  btn.onclick = async () => {
    const target = wrap.querySelector('.target').value;
    const [tw, th] = target.split(':').map(Number);
    warn.textContent = '';
    btn.disabled = true;
    try {
      warn.textContent = 'Fetching source (may take a while)…';
      const res = await fetch(url);
      if (!res.ok) throw new Error(`Fetch failed: ${res.status}`);
      const buf = await res.arrayBuffer();

      if (tw >= 1920 && buf.byteLength < 50 * 1024 * 1024) {
        warn.textContent = '⚠ Upscaling a small source won\\'t improve visible quality.';
      } else {
        warn.textContent = 'Transcoding in-browser — can take several minutes. Keep popup open.';
      }

      const mp4 = await transcodeWithFfmpeg(buf, target);
      const outUrl = URL.createObjectURL(mp4);
      await chrome.downloads.download({
        url: outUrl,
        filename: `video-${target.replace(':', 'x')}.mp4`
      });
      URL.revokeObjectURL(outUrl);
      warn.textContent = 'Done ✓';
    } catch (e) {
      warn.textContent = 'Error: ' + e.message;
    } finally {
      btn.disabled = false;
    }
  };
}