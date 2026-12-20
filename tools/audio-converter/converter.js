/**
 * Audio decode and encode. Decoding uses the browser's own codecs through
 * WebAudio, so the input formats that work depend on the browser.
 */

// decodeAudioData resamples to the context rate. 44.1 kHz is valid for both
// lamejs and WAV, so one fixed rate avoids a per-format resample step.
const SAMPLE_RATE = 44100;
const MAX_CHANNELS = 2;

/**
 * @param {File} file
 * @returns {Promise<AudioBuffer>} at most 2 channels, at SAMPLE_RATE
 */
export async function decodeAudio(file) {
  const bytes = await file.arrayBuffer();
  const context = new OfflineAudioContext(1, 1, SAMPLE_RATE);
  const decoded = await context.decodeAudioData(bytes);
  if (decoded.numberOfChannels <= MAX_CHANNELS) return decoded;
  return downmixToStereo(decoded);
}

// MP3 holds at most 2 channels. Rendering through a stereo context applies the
// WebAudio speaker downmix, so a 5.1 center channel (dialogue) is kept, not dropped.
function downmixToStereo(audioBuffer) {
  const context = new OfflineAudioContext(
    MAX_CHANNELS,
    audioBuffer.length,
    audioBuffer.sampleRate
  );
  const source = context.createBufferSource();
  source.buffer = audioBuffer;
  source.connect(context.destination);
  source.start();
  return context.startRendering();
}

function floatToInt16(sample) {
  const clamped = Math.max(-1, Math.min(1, sample));
  return clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff;
}

function writeAscii(view, offset, text) {
  for (let i = 0; i < text.length; i++) {
    view.setUint8(offset + i, text.charCodeAt(i));
  }
}

/**
 * 16-bit PCM WAV with the standard 44-byte header.
 * @param {AudioBuffer} audioBuffer
 * @returns {Blob}
 */
export function encodeWav(audioBuffer) {
  const channelCount = audioBuffer.numberOfChannels;
  const sampleRate = audioBuffer.sampleRate;
  const blockAlign = channelCount * 2;
  const dataSize = audioBuffer.length * blockAlign;
  const view = new DataView(new ArrayBuffer(44 + dataSize));

  writeAscii(view, 0, 'RIFF');
  view.setUint32(4, 36 + dataSize, true);
  writeAscii(view, 8, 'WAVE');
  writeAscii(view, 12, 'fmt ');
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, channelCount, true);
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * blockAlign, true);
  view.setUint16(32, blockAlign, true);
  view.setUint16(34, 16, true);
  writeAscii(view, 36, 'data');
  view.setUint32(40, dataSize, true);

  const channels = [];
  for (let channel = 0; channel < channelCount; channel++) {
    channels.push(audioBuffer.getChannelData(channel));
  }
  let offset = 44;
  for (let frame = 0; frame < audioBuffer.length; frame++) {
    for (const samples of channels) {
      view.setInt16(offset, floatToInt16(samples[frame]), true);
      offset += 2;
    }
  }
  return new Blob([view], { type: 'audio/wav' });
}

/**
 * Encode in a worker so a long file does not freeze the page.
 * @param {AudioBuffer} audioBuffer
 * @param {number} kbps constant bitrate
 * @param {(fraction: number) => void} onProgress
 * @returns {Promise<Blob>}
 */
export function encodeMp3(audioBuffer, kbps, onProgress) {
  return new Promise((resolve, reject) => {
    const worker = new Worker(new URL('./mp3-worker.js', import.meta.url));
    worker.onmessage = ({ data: message }) => {
      if (message.type === 'progress') {
        onProgress(message.fraction);
        return;
      }
      worker.terminate();
      if (message.type === 'done') {
        resolve(new Blob(message.chunks, { type: 'audio/mpeg' }));
      } else {
        reject(new Error(message.error));
      }
    };
    worker.onerror = event => {
      worker.terminate();
      reject(new Error(event.message || 'The MP3 worker failed to load.'));
    };

    const channels = [];
    for (let channel = 0; channel < audioBuffer.numberOfChannels; channel++) {
      channels.push(audioBuffer.getChannelData(channel));
    }
    worker.postMessage({ channels, sampleRate: audioBuffer.sampleRate, kbps });
  });
}
