const SHORTEST = 10;
const LONGEST = 30;
const STRIP_SPAN = 90;
const DESTINATIONS = ["YouTube Shorts", "Instagram Reels", "TikTok"];
const STORE_KEY = "ezprop-clip-editor";

const $ = id => document.getElementById(id);
const clamp = (value, low, high) => Math.min(high, Math.max(low, value));
const tenth = value => Math.round(value * 10) / 10;
const source = $("source");
const preview = $("preview");
const picture = preview.getContext("2d");
// A second copy of the video draws the film strip, so playback never jumps.
const sampler = Object.assign(document.createElement("video"), {muted: true, preload: "auto", playsInline: true});
const canRecord = Boolean(window.MediaRecorder && preview.captureStream && source.captureStream);

const clips = [];
let length = 0;
let cut = {start: 0, end: 0};
let view = {start: 0, span: 0};
let playingCut = false;
let recording = null;
let objectUrl = null;
let posting = readPosting();

function readPosting() {
  try {
    const saved = JSON.parse(localStorage.getItem(STORE_KEY));
    if (Array.isArray(saved)) return DESTINATIONS.filter(name => saved.includes(name));
  } catch {
    // Start with every destination when nothing readable was saved.
  }
  return [...DESTINATIONS];
}

function timecode(seconds, decimals = 1) {
  const units = 10 ** decimals;
  const total = Math.round(Math.max(0, seconds) * units);
  const whole = Math.floor(total / units);
  const hours = Math.floor(whole / 3600);
  const minutes = Math.floor(whole / 60) % 60;
  const rest = String(whole % 60).padStart(2, "0") + (decimals ? `.${total % units}` : "");
  return hours ? `${hours}:${String(minutes).padStart(2, "0")}:${rest}` : `${minutes}:${rest}`;
}

function parseTimecode(text) {
  const parts = text.trim().split(":").map(part => part.trim() ? Number(part) : NaN);
  if (parts.length > 3 || parts.some(part => !Number.isFinite(part) || part < 0)) return null;
  return parts.reduce((total, part) => total * 60 + part, 0);
}

let toastTimer;
function toast(message) {
  $("toast").textContent = message;
  $("toast").classList.add("is-shown");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => $("toast").classList.remove("is-shown"), 3600);
}

function seek(video, time) {
  return new Promise((resolve, reject) => {
    const done = () => {
      clearTimeout(timer);
      resolve();
    };
    const timer = setTimeout(() => {
      video.removeEventListener("seeked", done);
      reject(new Error("The video did not move to that time."));
    }, 5000);
    video.addEventListener("seeked", done, {once: true});
    video.currentTime = time;
  });
}

/* ---------- Opening a video ---------- */

function openFile(file) {
  if (!file || recording) return;
  if (!file.type.startsWith("video/")) return toast("Choose an MP4, WebM or MOV video.");
  if (file.size > 2_000_000_000) return toast("Choose a video smaller than 2 GB.");
  const url = URL.createObjectURL(file);
  openVideo(url, file.name, url);
}

function openVideo(url, name, ownedUrl = null) {
  const probe = Object.assign(document.createElement("video"), {preload: "metadata"});
  const refuse = message => {
    if (ownedUrl) URL.revokeObjectURL(ownedUrl);
    toast(message);
  };
  probe.onerror = () => refuse("This browser cannot play that video. Try an MP4.");
  probe.onloadedmetadata = () => {
    if (recording) return refuse("Finish the current recording first.");
    if (!probe.videoWidth || !Number.isFinite(probe.duration)) return refuse("This browser cannot play that video. Try an MP4.");
    if (probe.duration < SHORTEST) return refuse(`Choose a video that is at least ${SHORTEST} seconds long.`);
    source.pause();
    playingCut = false;
    length = Math.floor(probe.duration * 10) / 10;
    view = {start: 0, span: Math.min(length, STRIP_SPAN)};
    cut = {start: 0, end: Math.min(20, length)};
    source.src = sampler.src = url;
    if (objectUrl) URL.revokeObjectURL(objectUrl);
    objectUrl = ownedUrl;

    const ratio = probe.videoWidth / probe.videoHeight;
    $("stage").style.setProperty("--ratio", ratio);
    $("stage").style.setProperty("--crop-w", `${Math.min(1, 9 / 16 / ratio) * 100}%`);
    $("stage").style.setProperty("--crop-h", `${Math.min(1, ratio / (9 / 16)) * 100}%`);
    $("source-name").textContent = name;
    $("length").textContent = timecode(length, 0);
    $("scrub").max = length;
    $("overview").hidden = length <= STRIP_SPAN;
    $("clip-caption").value = "";
    $("cut-problem").textContent = canRecord ? "" : "Creating a clip needs a current version of Chrome or Edge.";
    $("create-clip").disabled = !canRecord;
    $("welcome").hidden = true;
    $("workspace").hidden = $("bar-tools").hidden = false;
    showView();
    scrollTo({top: 0});
  };
  probe.src = url;
}

/* ---------- Timeline ---------- */

// The edge being held moves freely and the other one follows to keep the clip 10 to 30 seconds long.
function setCut(edge, time) {
  let {start, end} = cut;
  if (edge === "start") {
    start = clamp(time, 0, length - SHORTEST);
    end = Math.min(length, clamp(end, start + SHORTEST, start + LONGEST));
  } else if (edge === "end") {
    end = clamp(time, SHORTEST, length);
    start = Math.max(0, clamp(start, end - LONGEST, end - SHORTEST));
  } else {
    const span = end - start;
    start = clamp(time, 0, length - span);
    end = start + span;
  }
  cut = {start: tenth(start), end: tenth(end)};
  showCut();
}

function showCut() {
  $("cut").style.left = `${(cut.start - view.start) / view.span * 100}%`;
  $("cut").style.width = `${(cut.end - cut.start) / view.span * 100}%`;
  $("overview-cut").style.left = `${cut.start / length * 100}%`;
  $("overview-cut").style.width = `${(cut.end - cut.start) / length * 100}%`;
  $("clip-start").value = timecode(cut.start);
  $("clip-end").value = timecode(cut.end);
  $("cut-length").textContent = `${(cut.end - cut.start).toFixed(1)} s`;
  for (const [edge, low, high] of [["start", 0, length - SHORTEST], ["end", SHORTEST, length]]) {
    const handle = $(`handle-${edge}`);
    handle.setAttribute("aria-valuemin", low);
    handle.setAttribute("aria-valuemax", high);
    handle.setAttribute("aria-valuenow", cut[edge]);
    handle.setAttribute("aria-valuetext", timecode(cut[edge]));
  }
  showTime();
}

function showTime() {
  const time = source.currentTime;
  const along = (time - view.start) / view.span;
  $("now").textContent = timecode(time);
  $("playhead").style.transform = `translateX(${along * $("strip").clientWidth}px)`;
  $("playhead").hidden = along < 0 || along > 1;
  $("scrub").value = time;
  $("scrub").setAttribute("aria-valuetext", timecode(time));
  $("scrub").style.setProperty("--level", `${time / length * 100}%`);
}

function showView() {
  $("ruler").replaceChildren(...Array.from({length: 7}, (_, index) => {
    const mark = document.createElement("span");
    mark.textContent = timecode(view.start + view.span * index / 6, 0);
    return mark;
  }));
  showCut();
  drawStripSoon();
}

// Long videos show a 90 second stretch of film around the time being worked on.
function lookAt(time) {
  const start = clamp(time - view.span / 2, 0, length - view.span);
  if (start === view.start) return;
  view.start = start;
  showView();
}

function keepInView(time) {
  if (time < view.start || time > view.start + view.span) lookAt(time);
}

let stripTimer;
let stripRun = 0;
function drawStripSoon() {
  const run = ++stripRun;
  clearTimeout(stripTimer);
  stripTimer = setTimeout(() => drawStrip(run), 140);
}

async function drawStrip(run) {
  const canvas = $("frames");
  const scale = Math.min(2, devicePixelRatio);
  const width = Math.round(canvas.clientWidth * scale);
  const height = Math.round(canvas.clientHeight * scale);
  if (!width || !height) return;
  canvas.width = width;
  canvas.height = height;
  const context = canvas.getContext("2d");
  const ratio = parseFloat($("stage").style.getPropertyValue("--ratio"));
  const count = Math.max(6, Math.round(width / (height * Math.max(ratio, 1))));
  const cell = width / count;
  try {
    for (let index = 0; index < count; index += 1) {
      await seek(sampler, view.start + (index + .5) * view.span / count);
      if (run !== stripRun) return;
      const zoom = Math.max(cell / sampler.videoWidth, height / sampler.videoHeight);
      const [cropWidth, cropHeight] = [cell / zoom, height / zoom];
      context.drawImage(sampler, (sampler.videoWidth - cropWidth) / 2, (sampler.videoHeight - cropHeight) / 2,
        cropWidth, cropHeight, index * cell, 0, cell - scale, height);
    }
  } catch {
    // The strip is a visual aid. Trimming works without it.
  }
}

$("strip").addEventListener("pointerdown", event => {
  if (event.button) return;
  event.preventDefault();
  const strip = $("strip");
  const box = strip.getBoundingClientRect();
  const timeAt = x => clamp(view.start + (x - box.left) / box.width * view.span, view.start, view.start + view.span);
  const handle = event.target.closest(".handle");
  const edge = handle ? handle.id.replace("handle-", "") : event.target.closest(".cut") ? "both" : null;
  const grabbed = timeAt(event.clientX);
  const first = cut.start;
  let moved = false;
  playingCut = false;
  handle?.focus({preventScroll: true});
  strip.setPointerCapture(event.pointerId);
  const move = ({clientX}) => {
    if (!moved && Math.abs(clientX - event.clientX) < 3) return;
    moved = true;
    const time = timeAt(clientX);
    if (edge) {
      strip.classList.add("is-trimming");
      source.pause();
      setCut(edge, edge === "both" ? first + time - grabbed : time);
    }
    source.currentTime = edge === "end" ? cut.end : edge ? cut.start : time;
  };
  const release = () => {
    strip.classList.remove("is-trimming");
    strip.removeEventListener("pointermove", move);
    strip.removeEventListener("pointerup", release);
    strip.removeEventListener("pointercancel", release);
    if (!moved && !handle) source.currentTime = grabbed;
  };
  strip.addEventListener("pointermove", move);
  strip.addEventListener("pointerup", release);
  strip.addEventListener("pointercancel", release);
});

for (const edge of ["start", "end"]) {
  const nudge = time => {
    setCut(edge, time);
    keepInView(cut[edge]);
    playingCut = false;
    source.currentTime = cut[edge];
  };
  $(`handle-${edge}`).addEventListener("keydown", event => {
    const step = {ArrowLeft: -.1, ArrowDown: -.1, ArrowRight: .1, ArrowUp: .1, PageDown: -5, PageUp: 5}[event.key];
    if (!step) return;
    event.preventDefault();
    nudge(cut[edge] + step);
  });
  $(`clip-${edge}`).addEventListener("change", event => {
    const time = parseTimecode(event.target.value);
    if (time === null) showCut();
    else nudge(time);
  });
  $(`mark-${edge}`).addEventListener("click", () => setCut(edge, source.currentTime));
}

$("scrub").addEventListener("input", event => {
  playingCut = false;
  source.currentTime = event.target.valueAsNumber;
  lookAt(event.target.valueAsNumber);
});
new ResizeObserver(() => {
  if (!length) return;
  showTime();
  drawStripSoon();
}).observe($("strip"));

/* ---------- Playback ---------- */

function play() {
  source.play().catch(error => error.name === "AbortError" || toast("The browser blocked playback. Press play again."));
}

function togglePlay() {
  playingCut = false;
  if (source.paused) play();
  else source.pause();
}

$("play").addEventListener("click", togglePlay);
source.addEventListener("click", togglePlay);
$("play-cut").addEventListener("click", () => {
  source.currentTime = cut.start;
  playingCut = true;
  keepInView(cut.start);
  play();
});

function tick() {
  if (playingCut && source.currentTime >= cut.end) source.currentTime = cut.start;
  keepInView(source.currentTime);
  showTime();
  if (recording) drawPreview();
  recording?.check();
  if (!source.paused) requestAnimationFrame(tick);
}

source.addEventListener("play", () => {
  for (const other of document.querySelectorAll(".ez-player.is-playing video")) other.pause();
  $("play").classList.add("is-playing");
  $("play").setAttribute("aria-label", "Pause");
  requestAnimationFrame(tick);
});
source.addEventListener("pause", () => {
  $("play").classList.remove("is-playing");
  $("play").setAttribute("aria-label", "Play");
});
// Frames stop arriving when the tab is hidden, but time updates do not.
source.addEventListener("timeupdate", () => recording?.check());
source.addEventListener("seeked", showTime);
// A video can report that it is loaded or has moved before it has a picture, so draw when a frame really arrives.
(function onFrame() {
  drawPreview();
  source.requestVideoFrameCallback(onFrame);
})();
$("clip-grid").addEventListener("play", () => recording || source.pause(), true);

const volume = document.querySelector(".preview-volume input");
const setVolume = () => { source.volume = volume.valueAsNumber / 100; };
volume.addEventListener("input", setVolume);
setVolume();

document.addEventListener("keydown", event => {
  if (!length || recording || event.ctrlKey || event.metaKey || event.altKey) return;
  if (event.target.closest("input, textarea, button, a")) return;
  const key = event.key.toLowerCase();
  if (key === " ") togglePlay();
  else if (key === "i") setCut("start", source.currentTime);
  else if (key === "o") setCut("end", source.currentTime);
  else return;
  event.preventDefault();
});

/* ---------- Picture: the preview canvas is also what gets recorded ---------- */

function wrap(text, width) {
  const lines = [];
  for (const word of text.split(/\s+/)) {
    const longer = `${lines.at(-1)} ${word}`;
    if (lines.length && picture.measureText(longer).width <= width) lines[lines.length - 1] = longer;
    else lines.push(word);
  }
  return lines;
}

function drawPreview() {
  if (!source.videoWidth) return;
  const {width, height} = preview;
  const zoom = Math.max(width / source.videoWidth, height / source.videoHeight);
  const [drawnWidth, drawnHeight] = [source.videoWidth * zoom, source.videoHeight * zoom];
  picture.drawImage(source, (width - drawnWidth) / 2, (height - drawnHeight) / 2, drawnWidth, drawnHeight);
  const caption = $("clip-caption").value.trim().toLocaleUpperCase();
  if (!caption) return;

  const room = width - 110;
  let size = 60;
  let lines;
  do {
    size -= 2;
    picture.font = `700 ${size}px Arial, sans-serif`;
    lines = wrap(caption, room);
  } while (size > 22 && (lines.length > 4 || lines.some(line => picture.measureText(line).width > room)));
  Object.assign(picture, {textAlign: "center", lineJoin: "round", lineWidth: 9, strokeStyle: "#101210", fillStyle: "#fff"});
  lines.forEach((line, index) => {
    const y = height * .77 - (lines.length - 1 - index) * size * 1.16;
    picture.strokeText(line, width / 2, y, room);
    picture.fillText(line, width / 2, y, room);
  });
}

$("clip-caption").addEventListener("input", () => {
  if (canRecord) $("cut-problem").textContent = "";
  drawPreview();
});

/* ---------- Recording ---------- */

function showRecording(active) {
  $("desk").inert = $("bar-tools").inert = $("cut-fields").disabled = active;
  $("create-clip").hidden = active;
  $("rendering").hidden = !active;
  $("rendered").style.transform = "scaleX(0)";
  document.body.classList.toggle("is-recording", active);
}

async function recordCut(job) {
  const {start, end} = cut;
  const chunks = [];
  const stream = new MediaStream([...preview.captureStream(30).getVideoTracks(), ...source.captureStream().getAudioTracks()]);
  const preferred = "video/webm;codecs=vp9,opus";
  const recorder = new MediaRecorder(stream, {mimeType: MediaRecorder.isTypeSupported(preferred) ? preferred : "video/webm"});
  const stop = () => recorder.state !== "inactive" && recorder.stop();
  let timer;
  try {
    await new Promise((resolve, reject) => {
      recorder.ondataavailable = ({data}) => data.size && chunks.push(data);
      recorder.onstop = resolve;
      recorder.onerror = ({error}) => reject(error);
      timer = setTimeout(() => reject(new Error("Recording timed out.")), (end - start) * 2500);
      job.stop = stop;
      job.check = () => {
        $("rendered").style.transform = `scaleX(${clamp((source.currentTime - start) / (end - start), 0, 1)})`;
        if (source.currentTime >= end || source.ended) stop();
      };
      recorder.start(250);
      source.play().catch(error => job.cancelled || reject(error));
    });
  } finally {
    clearTimeout(timer);
    source.pause();
    stop();
    stream.getTracks().forEach(track => track.stop());
  }
  return new Blob(chunks, {type: "video/webm"});
}

$("cut-form").addEventListener("submit", async event => {
  event.preventDefault();
  if (recording || !canRecord) return;
  const caption = $("clip-caption").value.trim();
  if (!caption) {
    $("cut-problem").textContent = "Add a caption for the clip.";
    $("clip-caption").focus();
    return;
  }
  const job = recording = {cancelled: false, check() {}, stop() {}};
  playingCut = false;
  source.pause();
  showRecording(true);
  $("cancel").focus();
  try {
    await seek(source, cut.start);
    drawPreview();
    const still = Object.assign(document.createElement("canvas"), {width: 108, height: 192});
    still.getContext("2d").drawImage(preview, 0, 0, 108, 192);
    const blob = job.cancelled ? null : await recordCut(job);
    if (job.cancelled) return;
    addClip({...cut, url: URL.createObjectURL(blob), still: still.toDataURL("image/jpeg", .8), copy: caption, from: $("source-name").textContent});
  } catch (error) {
    console.error(error);
    $("cut-problem").textContent = "The browser could not record this clip. Try again.";
  } finally {
    recording = null;
    showRecording(false);
  }
});

$("cancel").addEventListener("click", () => {
  if (!recording) return;
  recording.cancelled = true;
  recording.stop();
});

/* ---------- Clips and the posting list ---------- */

function addClip(details) {
  const clip = {...details, number: clips.length + 1, decision: null};
  clips.push(clip);
  const name = `Clip ${clip.number}`;
  const card = $("clip-template").content.firstElementChild.cloneNode(true);
  const video = card.querySelector("video");
  // Recorded WebM files do not say how long they are until the player has been to the end.
  video.addEventListener("loadedmetadata", () => {
    if (Number.isFinite(video.duration)) return;
    video.addEventListener("durationchange", () => { video.currentTime = 0; }, {once: true});
    video.currentTime = Number.MAX_SAFE_INTEGER;
  }, {once: true});
  video.dataset.src = clip.url;
  video.setAttribute("aria-label", name);
  const toggle = card.querySelector(".ez-player-toggle");
  toggle.dataset.name = name;
  toggle.setAttribute("aria-label", `Play ${name}`);
  card.querySelector(".ez-range").setAttribute("aria-label", `Seek ${name}`);
  card.querySelector("h3").textContent = name;
  card.querySelector(".clip-source").textContent = clip.from;
  card.querySelector(".clip-time").innerHTML = `<b>${timecode(clip.start)}–${timecode(clip.end)}</b> · ${(clip.end - clip.start).toFixed(1)} s`;
  const copy = card.querySelector("textarea");
  copy.value = clip.copy;
  copy.addEventListener("input", () => {
    clip.copy = copy.value;
    showPosting();
  });
  const choices = card.querySelectorAll("[data-decision]");
  for (const button of choices) button.addEventListener("click", () => {
    clip.decision = clip.decision === button.dataset.decision ? null : button.dataset.decision;
    for (const choice of choices) choice.setAttribute("aria-pressed", choice.dataset.decision === clip.decision);
    showPosting();
  });
  const download = card.querySelector("a");
  download.href = clip.url;
  download.download = `ezprop-clip-${clip.number}.webm`;
  $("clip-grid").prepend(card);
  $("clips").hidden = false;
  card.scrollIntoView({behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "center"});
}

const approvedClips = () => clips.filter(clip => clip.decision === "Approved");

function showPosting() {
  const approved = approvedClips();
  $("posting").hidden = !approved.length;
  $("download-queue").disabled = !posting.length;
  $("posting-list").replaceChildren(...approved.map(clip => {
    const row = document.createElement("li");
    const name = document.createElement("strong");
    const copy = document.createElement("p");
    name.textContent = `Clip ${clip.number}`;
    copy.textContent = clip.copy;
    row.append(Object.assign(new Image(), {src: clip.still, alt: ""}), name, copy);
    return row;
  }));
}

for (const name of DESTINATIONS) {
  const label = document.createElement("label");
  const box = Object.assign(document.createElement("input"), {type: "checkbox", checked: posting.includes(name)});
  box.addEventListener("change", () => {
    posting = DESTINATIONS.filter(item => item === name ? box.checked : posting.includes(item));
    try {
      localStorage.setItem(STORE_KEY, JSON.stringify(posting));
    } catch {
      // The choice still applies to this visit.
    }
    showPosting();
  });
  label.append(box, name);
  $("destinations").append(label);
}

$("download-queue").addEventListener("click", () => {
  const rows = [["Clip", "Duration (sec)", "Destination", "Post copy"], ...approvedClips().flatMap(clip =>
    posting.map(name => [`Clip ${clip.number}`, (clip.end - clip.start).toFixed(1), name, clip.copy]))];
  const csv = rows.map(row => row.map(cell => `"${cell.replace(/"/g, '""')}"`).join(",")).join("\r\n");
  // The leading mark makes Excel read accents and emoji correctly.
  const url = URL.createObjectURL(new Blob(["﻿", csv], {type: "text/csv;charset=utf-8"}));
  Object.assign(document.createElement("a"), {href: url, download: "ezprop-posting-list.csv"}).click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});

/* ---------- Choosing a file ---------- */

$("video-file").addEventListener("change", event => {
  openFile(event.target.files[0]);
  event.target.value = "";
});
$("open-sample").addEventListener("click", () => openVideo("./assets/sample.mp4", "Sample video"));

const carriesFile = event => event.dataTransfer?.types.includes("Files");
let dragDepth = 0;
function showDrop(depth) {
  dragDepth = Math.max(0, depth);
  $("drop-veil").classList.toggle("is-shown", dragDepth > 0);
}
addEventListener("dragenter", event => carriesFile(event) && showDrop(dragDepth + 1));
addEventListener("dragleave", event => carriesFile(event) && showDrop(dragDepth - 1));
addEventListener("dragover", event => carriesFile(event) && event.preventDefault());
addEventListener("drop", event => {
  if (!carriesFile(event)) return;
  event.preventDefault();
  showDrop(0);
  openFile(event.dataTransfer.files[0]);
});
