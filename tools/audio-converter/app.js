import { decodeAudio, encodeMp3, encodeWav } from './converter.js';

const fileInput = document.getElementById('file-input');
const dropZone = document.getElementById('drop-zone');
const formatSelect = document.getElementById('format');
const bitrateField = document.getElementById('bitrate-field');
const bitrateSelect = document.getElementById('bitrate');
const convertButton = document.getElementById('convert');
const clearButton = document.getElementById('clear');
const jobList = document.getElementById('jobs');

/** @type {{file: File, settingsKey: string|null, downloadUrl: string|null, row: object}[]} */
const jobs = [];
let converting = false;

function currentSettings() {
  const format = formatSelect.value;
  const kbps = Number(bitrateSelect.value);
  const key = format === 'mp3' ? `mp3-${kbps}` : format;
  return { format, kbps, key };
}

function formatSize(bytes) {
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

function outputName(inputName, extension) {
  return `${inputName.replace(/\.[^.]+$/, '')}.${extension}`;
}

function createRow(file) {
  const item = document.createElement('li');
  item.className = 'job';
  item.innerHTML = `
    <div class="job-head">
      <span class="job-name"></span>
      <span class="job-status">Ready</span>
    </div>
    <progress class="job-progress" max="1" value="0"></progress>
    <a class="job-download" hidden>Download</a>`;
  item.querySelector('.job-name').textContent =
    `${file.name} (${formatSize(file.size)})`;
  jobList.appendChild(item);
  return {
    item,
    status: item.querySelector('.job-status'),
    progress: item.querySelector('.job-progress'),
    download: item.querySelector('.job-download'),
  };
}

function setStatus(job, text, state) {
  job.row.status.textContent = text;
  job.row.item.dataset.state = state;
}

function releaseDownload(job) {
  if (job.downloadUrl) URL.revokeObjectURL(job.downloadUrl);
  job.downloadUrl = null;
  job.row.download.hidden = true;
}

function addFiles(fileList) {
  for (const file of fileList) {
    jobs.push({
      file,
      settingsKey: null,
      downloadUrl: null,
      row: createRow(file),
    });
  }
  updateButtons();
}

async function encode(audioBuffer, settings, onProgress) {
  if (settings.format === 'wav') return encodeWav(audioBuffer);
  return encodeMp3(audioBuffer, settings.kbps, onProgress);
}

async function convertJob(job, settings) {
  releaseDownload(job);
  job.row.progress.value = 0;
  setStatus(job, 'Decoding...', 'working');

  let audioBuffer;
  try {
    audioBuffer = await decodeAudio(job.file);
  } catch (error) {
    console.error('[audio-converter] decode failed', job.file.name, error);
    setStatus(
      job,
      `Failed: this browser cannot decode this file (${error.message})`,
      'failed'
    );
    return;
  }

  setStatus(job, 'Encoding...', 'working');
  try {
    const blob = await encode(audioBuffer, settings, fraction => {
      job.row.progress.value = fraction;
      setStatus(job, `Encoding ${Math.round(fraction * 100)}%`, 'working');
    });
    job.downloadUrl = URL.createObjectURL(blob);
    job.settingsKey = settings.key;
    job.row.download.href = job.downloadUrl;
    job.row.download.download = outputName(job.file.name, settings.format);
    job.row.download.hidden = false;
    job.row.progress.value = 1;
    setStatus(job, `Done (${formatSize(blob.size)})`, 'done');
  } catch (error) {
    console.error('[audio-converter] encode failed', job.file.name, error);
    setStatus(job, `Failed: ${error.message}`, 'failed');
  }
}

// Sequential on purpose: each decoded file holds about 10 MB per minute of
// audio in memory, so a parallel batch of long files can exhaust a phone.
async function convertAll() {
  const settings = currentSettings();
  converting = true;
  updateButtons();
  for (const job of jobs) {
    if (job.settingsKey !== settings.key) await convertJob(job, settings);
  }
  converting = false;
  updateButtons();
}

function clearJobs() {
  for (const job of jobs) {
    releaseDownload(job);
    job.row.item.remove();
  }
  jobs.length = 0;
  updateButtons();
}

function updateButtons() {
  const settingsKey = currentSettings().key;
  const hasWork = jobs.some(job => job.settingsKey !== settingsKey);
  convertButton.disabled = converting || !hasWork;
  clearButton.disabled = converting || jobs.length === 0;
}

fileInput.addEventListener('change', () => {
  addFiles(fileInput.files);
  fileInput.value = '';
});

dropZone.addEventListener('dragover', event => {
  event.preventDefault();
  dropZone.classList.add('dragging');
});
dropZone.addEventListener('dragleave', () =>
  dropZone.classList.remove('dragging')
);
dropZone.addEventListener('drop', event => {
  event.preventDefault();
  dropZone.classList.remove('dragging');
  addFiles(event.dataTransfer.files);
});

formatSelect.addEventListener('change', () => {
  bitrateField.hidden = formatSelect.value !== 'mp3';
  updateButtons();
});
bitrateSelect.addEventListener('change', updateButtons);
convertButton.addEventListener('click', convertAll);
clearButton.addEventListener('click', clearJobs);
