// Runs inside sandbox.html — relaxed CSP allows wasm + blob workers
import { FFmpeg } from 'https://unpkg.com/@ffmpeg/ffmpeg@0.12.10/dist/esm/index.js';
import { toBlobURL } from 'https://unpkg.com/@ffmpeg/util@0.12.1/dist/esm/index.js';

const CORE = 'https://unpkg.com/@ffmpeg/core@0.12.6/dist/esm';
const ffmpeg = new FFmpeg();
let loaded = false;

async function ensureLoaded() {
  if (loaded) return;
  await ffmpeg.load({
    coreURL:   await toBlobURL(`${CORE}/ffmpeg-core.js`,        'text/javascript'),
    wasmURL:   await toBlobURL(`${CORE}/ffmpeg-core.wasm`,      'application/wasm'),
    workerURL: await toBlobURL(`${CORE}/ffmpeg-core.worker.js`, 'text/javascript'),
  });
  loaded = true;
}

ffmpeg.on('log', ({ message }) => {
  parent.postMessage({ type: 'ffmpeg-log', data: { message } }, '*');
});

window.addEventListener('message', async (event) => {
  const msg = event.data || {};
  const { type, jobId } = msg;
  if (!type) return;

  // -------------------------------------------------------------------
  // 1. HLS: array of .ts segments → concat → MP4
  // -------------------------------------------------------------------
  if (type === 'merge') {
    try {
      await ensureLoaded();
      const names = [];
      for (let i = 0; i < msg.buffers.length; i++) {
        const n = `s_${String(i).padStart(5, '0')}.ts`;
        await ffmpeg.writeFile(n, new Uint8Array(msg.buffers[i]));
        names.push(n);
      }
      const list = names.map(n => `file '${n}'`).join('\n');
      await ffmpeg.writeFile('list.txt', new TextEncoder().encode(list));

      await ffmpeg.exec([
        '-f', 'concat', '-safe', '0', '-i', 'list.txt',
        '-c', 'copy', '-movflags', '+faststart', 'out.mp4'
      ]);

      const out = await ffmpeg.readFile('out.mp4');
      parent.postMessage(
        { type: 'merge-result', jobId, data: out.buffer }, '*', [out.buffer]
      );

      for (const n of names) await ffmpeg.deleteFile(n);
      await ffmpeg.deleteFile('list.txt');
      await ffmpeg.deleteFile('out.mp4');
    } catch (err) {
      parent.postMessage({ type: 'merge-error', jobId, error: String(err) }, '*');
    }
    return;
  }

  // -------------------------------------------------------------------
  // 2. DASH: video + audio fMP4 segments → mux
  // -------------------------------------------------------------------
  if (type === 'merge-dash') {
    try {
      await ensureLoaded();
      const { videoBufs = [], audioBufs = [] } = msg;

      // Concatenate each track: init + media segments form a valid fMP4
      const vBlob = new Uint8Array(
        videoBufs.reduce((acc, b) => acc + b.byteLength, 0));
      let off = 0;
      for (const b of videoBufs) { vBlob.set(new Uint8Array(b), off); off += b.byteLength; }
      await ffmpeg.writeFile('v.mp4', vBlob);

      let aArgs = [];
      if (audioBufs.length) {
        const aBlob = new Uint8Array(
          audioBufs.reduce((acc, b) => acc + b.byteLength, 0));
        off = 0;
        for (const b of audioBufs) { aBlob.set(new Uint8Array(b), off); off += b.byteLength; }
        await ffmpeg.writeFile('a.mp4', aBlob);
        aArgs = ['-i', 'a.mp4'];
      }

      await ffmpeg.exec([
        '-i', 'v.mp4', ...aArgs,
        '-c', 'copy', '-movflags', '+faststart', 'out.mp4'
      ]);

      const out = await ffmpeg.readFile('out.mp4');
      parent.postMessage(
        { type: 'merge-result', jobId, data: out.buffer }, '*', [out.buffer]
      );

      await ffmpeg.deleteFile('v.mp4');
      if (audioBufs.length) await ffmpeg.deleteFile('a.mp4');
      await ffmpeg.deleteFile('out.mp4');
    } catch (err) {
      parent.postMessage({ type: 'merge-error', jobId, error: String(err) }, '*');
    }
    return;
  }

  // -------------------------------------------------------------------
  // 3. Transcode direct file to a target resolution
  // -------------------------------------------------------------------
  if (type === 'transcode') {
    try {
      await ensureLoaded();
      await ffmpeg.writeFile('in.mp4', new Uint8Array(msg.buffer));
      const [w, h] = msg.target.split(':');

      await ffmpeg.exec([
        '-i', 'in.mp4',
        '-vf', `scale=${w}:${h}:force_original_aspect_ratio=decrease,` +
               `pad=${w}:${h}:(ow-iw)/2:(oh-ih)/2`,
        '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '23',
        '-c:a', 'aac', '-b:a', '128k',
        '-movflags', '+faststart',
        'out.mp4'
      ]);

      const out = await ffmpeg.readFile('out.mp4');
      parent.postMessage(
        { type: 'transcode-result', jobId, data: out.buffer }, '*', [out.buffer]
      );

      await ffmpeg.deleteFile('in.mp4');
      await ffmpeg.deleteFile('out.mp4');
    } catch (err) {
      parent.postMessage({ type: 'transcode-error', jobId, error: String(err) }, '*');
    }
    return;
  }
});