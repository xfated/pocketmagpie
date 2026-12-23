const SAME_TIME = 0.001;
const BEFORE_THE_END = 0.02;

export function player(video, { silent }) {
  let wanted = null;
  let woken = false;
  let waking = false;
  Object.assign(video, { muted: silent, playsInline: true, preload: "auto" });

  function go() {
    if (wanted === null || video.seeking || !video.readyState) return;
    const to = Math.max(0, Math.min(wanted, video.duration - BEFORE_THE_END));
    wanted = null;
    if (Math.abs(video.currentTime - to) > SAME_TIME) video.currentTime = to;
  }

  function stopWaking({ pause = false } = {}) {
    if (pause) video.pause();
    waking = false;
    video.muted = silent;
  }

  video.addEventListener("seeked", go);
  video.addEventListener("loadedmetadata", go);

  return {
    video,
    stopWaking,
    get waking() {
      return waking;
    },
    get playing() {
      return !video.paused && !waking;
    },
    seek(at) {
      wanted = at;
      go();
    },
    load(source) {
      woken = false;
      stopWaking();
      if (source) video.src = source;
      else video.removeAttribute("src");
      video.load();
    },
    // Phones draw no picture for a video that has never played, even when it is sought.
    wake(after) {
      if (woken || !video.paused || !video.getAttribute("src")) return;
      woken = true;
      waking = true;
      video.muted = true;
      video.play().then(
        () => {
          if (!waking) return;
          video.pause();
          stopWaking();
          after();
        },
        () => {
          woken = false;
          stopWaking();
        },
      );
    },
  };
}
