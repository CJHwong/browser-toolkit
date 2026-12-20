/**
 * MP3 encoder worker. Receives float PCM channels, returns MP3 byte chunks.
 */

importScripts('./vendor/lame.min.js');

// One MPEG-1 Layer III frame holds 1152 samples per channel. Whole frames keep
// the lamejs internal buffer small.
const FRAME_SAMPLES = 1152;
const PROGRESS_EVERY_FRAMES = 200;

self.onmessage = ({ data: request }) => {
  try {
    self.postMessage({ type: 'done', chunks: encode(request) });
  } catch (error) {
    self.postMessage({ type: 'error', error: error.message || String(error) });
  }
};

function toInt16(samples) {
  const pcm = new Int16Array(samples.length);
  for (let i = 0; i < samples.length; i++) {
    const clamped = Math.max(-1, Math.min(1, samples[i]));
    pcm[i] = clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff;
  }
  return pcm;
}

function encode({ channels, sampleRate, kbps }) {
  const pcm = channels.map(toInt16);
  const encoder = new lamejs.Mp3Encoder(pcm.length, sampleRate, kbps);
  const totalSamples = pcm[0].length;
  const chunks = [];

  for (
    let start = 0, frame = 0;
    start < totalSamples;
    start += FRAME_SAMPLES, frame++
  ) {
    const end = start + FRAME_SAMPLES;
    const left = pcm[0].subarray(start, end);
    const right = pcm.length > 1 ? pcm[1].subarray(start, end) : undefined;
    pushChunk(chunks, encoder.encodeBuffer(left, right));
    if (frame % PROGRESS_EVERY_FRAMES === 0) {
      self.postMessage({
        type: 'progress',
        fraction: Math.min(end / totalSamples, 1),
      });
    }
  }
  pushChunk(chunks, encoder.flush());
  return chunks;
}

function pushChunk(chunks, chunk) {
  if (chunk.length > 0) chunks.push(chunk);
}
