/* Clip players, hover posters and preview volume, shared by the studio and the clip editor.
   Everything is delegated from the document because Streamlit mounts and replaces markup at will. */
(() => {
  const VOLUME_KEY = "youtube-clipper.preview-volume";
  const playerOf = target => target.closest?.(".ez-player");
  const clock = seconds => {
    const whole = Math.max(0, Math.floor(Number.isFinite(seconds) ? seconds : 0));
    return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, "0")}`;
  };

  let volume = 100;
  try {
    const saved = localStorage.getItem(VOLUME_KEY);
    if (saved !== null && Number.isFinite(Number(saved))) volume = Math.min(100, Math.max(0, Number(saved)));
  } catch {
    // Storage can be disabled. The control still works for this visit.
  }

  // Footage loads as it comes into view, so a long library opens immediately.
  const visible = new IntersectionObserver(entries => {
    for (const {isIntersecting, target} of entries) {
      if (!isIntersecting) continue;
      visible.unobserve(target);
      target.src = target.dataset.src;
    }
  }, {rootMargin: "300px"});

  function paint(range, percent) {
    range.style.setProperty("--level", `${percent}%`);
  }

  function showVolume(slider) {
    slider.value = volume;
    slider.setAttribute("aria-valuetext", `${volume}%`);
    paint(slider, volume);
    slider.parentElement.querySelector("output").value = `${volume}%`;
  }

  function showTime(player) {
    const video = player.querySelector("video");
    const range = player.querySelector(".ez-range");
    const portion = video.duration ? video.currentTime / video.duration : 0;
    range.value = portion * 1000;
    range.setAttribute("aria-valuetext", `${clock(video.currentTime)} of ${clock(video.duration)}`);
    paint(range, portion * 100);
    player.querySelector(".ez-player-time").textContent = `${clock(video.currentTime)} / ${clock(video.duration)}`;
  }

  // Streamlit's own video element serves export previews. It gets the same controls as every other clip.
  function adopt(video) {
    const player = video.parentElement;
    const subtitles = video.querySelector("track");
    video.controls = false;
    video.volume = volume / 100;
    player.classList.add("ez-player");
    player.insertAdjacentHTML("beforeend", `
      <button type="button" class="ez-player-toggle" data-name="export preview" aria-label="Play export preview"></button>
      <div class="ez-player-bar"><input class="ez-range" type="range" min="0" max="1000" value="0" aria-label="Seek export preview">
      <span class="ez-player-time">0:00</span>
      ${subtitles ? '<button type="button" class="ez-player-captions" aria-label="Captions" aria-pressed="true"></button>' : ""}
      <button type="button" class="ez-player-mute" aria-label="Mute"></button>
      <button type="button" class="ez-player-full" aria-label="Full screen"></button></div>`);
    if (subtitles) subtitles.track.mode = "showing";
    if (video.readyState >= 1) showTime(player);
    if (video.readyState >= 2) video.classList.add("is-ready");
  }

  function prepare(root) {
    for (const video of root.querySelectorAll('video[data-testid="stVideo"]:not([data-ez-seen])')) {
      video.dataset.ezSeen = "";
      adopt(video);
    }
    for (const video of root.querySelectorAll("video[data-src]:not([data-ez-seen])")) {
      video.dataset.ezSeen = "";
      video.volume = volume / 100;
      visible.observe(video);
    }
    for (const image of root.querySelectorAll(":is(.source-poster, .snapshot-thumbnail, .discover-preview) img:not(.is-ready)")) {
      if (image.complete && image.naturalWidth) image.classList.add("is-ready");
    }
    for (const slider of root.querySelectorAll(".preview-volume input:not([data-ez-seen])")) {
      slider.dataset.ezSeen = "";
      showVolume(slider);
    }
  }

  function toggle(player) {
    const video = player.querySelector("video");
    if (!video.paused) return video.pause();
    for (const other of document.querySelectorAll(".ez-player.is-playing video")) if (other !== video) other.pause();
    if (!video.src && video.dataset.src) video.src = video.dataset.src;
    video.play().catch(() => {});
  }

  document.addEventListener("click", event => {
    const player = playerOf(event.target);
    if (!player) return;
    const video = player.querySelector("video");
    if (event.target.closest(".ez-player-toggle") || event.target === video) toggle(player);
    else if (event.target.closest(".ez-player-mute")) video.muted = !video.muted;
    else if (event.target.closest(".ez-player-captions")) {
      const [track] = video.textTracks;
      track.mode = track.mode === "showing" ? "hidden" : "showing";
      event.target.setAttribute("aria-pressed", track.mode === "showing");
    } else if (event.target.closest(".ez-player-full")) {
      if (document.fullscreenElement) document.exitFullscreen();
      else player.requestFullscreen?.();
    }
  });

  document.addEventListener("input", event => {
    if (event.target.matches(".ez-player .ez-range")) {
      const video = playerOf(event.target).querySelector("video");
      if (video.duration) video.currentTime = event.target.value / 1000 * video.duration;
    } else if (event.target.matches(".preview-volume input")) {
      volume = event.target.valueAsNumber;
      document.querySelectorAll(".preview-volume input").forEach(showVolume);
      for (const video of document.querySelectorAll(".ez-player video")) {
        video.volume = volume / 100;
        video.muted = false;
      }
      try {
        localStorage.setItem(VOLUME_KEY, volume);
      } catch {
        // Keep the current adjustment even when storage is unavailable.
      }
    }
  });

  // Connect the creator timeline only to its own local preview. Other iframes/players are ignored.
  const creatorFrame = () => document.querySelector(".st-key-create-timeline-host iframe");
  const creatorPreview = () => document.querySelector(".st-key-create-video-preview video");
  window.addEventListener("message", event => {
    if (event.origin !== location.origin || event.source !== creatorFrame()?.contentWindow
        || event.data?.type !== "ezprop:creator-seek" || !Number.isFinite(event.data.seconds)) return;
    const video = creatorPreview();
    if (video && Number.isFinite(video.duration)) {
      video.currentTime = Math.max(0, Math.min(video.duration, event.data.seconds));
    }
  });
  function syncCreatorPlayhead(video) {
    if (video === creatorPreview()) {
      creatorFrame()?.contentWindow?.postMessage({type: "ezprop:creator-time", seconds: video.currentTime}, location.origin);
    }
  }

  // Media events do not bubble, so listen on the way down.
  const onMedia = (type, handle) => document.addEventListener(type, event => {
    if (event.target instanceof HTMLVideoElement) handle(event.target, playerOf(event.target));
  }, true);
  const label = (player, verb) => {
    const button = player.querySelector(".ez-player-toggle");
    button.setAttribute("aria-label", `${verb} ${button.dataset.name}`);
  };
  onMedia("loadeddata", video => video.classList.add("is-ready"));
  onMedia("loadedmetadata", (video, player) => player && showTime(player));
  onMedia("timeupdate", (video, player) => {
    if (player) showTime(player);
    syncCreatorPlayhead(video);
  });
  onMedia("seeked", syncCreatorPlayhead);
  onMedia("play", (video, player) => {
    if (!player) return;
    player.classList.add("is-playing");
    label(player, "Pause");
  });
  onMedia("pause", (video, player) => {
    if (!player) return;
    player.classList.remove("is-playing");
    label(player, "Play");
  });
  onMedia("volumechange", (video, player) => {
    if (!player) return;
    player.classList.toggle("is-muted", video.muted);
    player.querySelector(".ez-player-mute").setAttribute("aria-label", video.muted ? "Unmute" : "Mute");
  });
  document.addEventListener("load", event => {
    if (event.target instanceof HTMLImageElement) event.target.classList.add("is-ready");
  }, true);

  // Resting on a saved video plays its poster silently.
  const still = matchMedia("(prefers-reduced-motion: reduce)");
  const posterOf = target => target.closest?.('[class*="st-key-card-"]')?.querySelector(".source-poster video");
  document.addEventListener("pointerover", event => {
    const video = posterOf(event.target);
    if (video && event.pointerType === "mouse" && !still.matches && video.paused) video.play().catch(() => {});
  });
  document.addEventListener("pointerout", event => {
    const video = posterOf(event.target);
    if (video && posterOf(event.relatedTarget ?? document.body) !== video) video.pause();
  });

  let scheduled = false;
  new MutationObserver(() => {
    if (scheduled) return;
    scheduled = true;
    requestAnimationFrame(() => {
      scheduled = false;
      prepare(document);
    });
  }).observe(document.documentElement, {childList: true, subtree: true});
  prepare(document);
})();
