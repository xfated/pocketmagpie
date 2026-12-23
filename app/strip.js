import { clock, el, icon } from "./common.js";
import { frameAt, paintFrame } from "./film.js";

const MOVED_PIXELS = 4;
const NARROWEST_PICTURE = 30;
const GLANCE = { width: 112, height: 63 };

function svg(tag, values, ...children) {
  const made = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(values)) made.setAttribute(name, value);
  made.append(...children);
  return made;
}

function wave({ peaks, peaks_per_second: rate, beats, downbeats }, length) {
  const top = peaks.map((peak, n) => `L${n / rate} ${100 - 85 * peak}`).join("");
  const lines = (times, from) => times.map((at) => `M${at} ${from}V100`).join("");
  return svg(
    "svg",
    { class: "wave", viewBox: `0 0 ${length} 100`, preserveAspectRatio: "none", "aria-hidden": true },
    svg("path", { class: "peaks", d: `M0 100${top}V100Z` }),
    svg("path", { class: "beats", d: lines(beats, 70) }),
    svg("path", { class: "downbeats", d: lines(downbeats, 0) }),
  );
}

export function timeline({ onSeek, onDrag }) {
  const pictures = el("ol", { ariaHidden: "true" });
  const under = el("div", { className: "under" });
  const dots = el("div", { className: "dots" });
  const part = el("i", { className: "part", hidden: true });
  const bird = el("i", { className: "bird" }, icon("mark"));
  const glance = el("i", { className: "glance", hidden: true });
  const node = el("div", { className: "strip", tabIndex: 0 }, pictures, under, dots, part, bird, glance);
  node.setAttribute("role", "slider");
  node.ariaLabel = "Moment in the video";
  node.ariaValueMin = "0";
  let shown = null;
  let built = "";
  let pressed = null;

  const share = (seconds) => `${(100 * seconds) / shown.length}%`;

  function spread() {
    let free = 0;
    for (const item of pictures.children) {
      const image = item.firstChild;
      const end = item.offsetLeft + item.offsetWidth;
      const width = Math.max(end - Math.max(item.offsetLeft, free), NARROWEST_PICTURE);
      const left = Math.min(Math.max(item.offsetLeft, free), pictures.clientWidth - width);
      const room = left >= free - 1 && left < end - 1;
      image.hidden = !room;
      if (!room) continue;
      image.style.width = `${width}px`;
      image.style.left = `${left}px`;
      free = left + width;
    }
  }

  const momentAt = (x) => {
    const { left, width } = node.getBoundingClientRect();
    return Math.max(0, Math.min((x - left) / width, 1)) * shown.length;
  };

  function preview(at) {
    const frame = Math.min(frameAt(at, shown.fps), shown.frames - 1);
    const half = GLANCE.width / 2 + 3;
    glance.style.left = `clamp(${half}px, ${share(at)}, 100% - ${half}px)`;
    paintFrame(glance, shown, frame, GLANCE.width, GLANCE.height);
    glance.hidden = false;
  }

  function release() {
    pressed = null;
    glance.hidden = true;
  }

  node.addEventListener("pointerdown", (event) => {
    if (event.button || !shown) return;
    node.setPointerCapture(event.pointerId);
    pressed = { x: event.clientX, dragging: false };
  });
  node.addEventListener("pointermove", ({ clientX }) => {
    if (!pressed) return;
    if (!pressed.dragging && Math.abs(clientX - pressed.x) < MOVED_PIXELS) return;
    pressed.dragging = true;
    onDrag();
    const at = momentAt(clientX);
    onSeek(at);
    preview(at);
  });
  node.addEventListener("pointerup", ({ clientX }) => {
    if (pressed && !pressed.dragging) onSeek(momentAt(clientX));
    release();
  });
  node.addEventListener("pointercancel", release);
  node.addEventListener("contextmenu", (event) => event.preventDefault());
  new ResizeObserver(spread).observe(pictures);

  return {
    node,
    show(data, notes) {
      shown = data;
      const key = JSON.stringify([data.name, data.clips, data.song]);
      if (key !== built) {
        built = key;
        pictures.replaceChildren(
          ...data.clips.map((clip) => {
            const src = `/still/${clip.file}?at=${(clip.in + clip.out) / 2}`;
            const image = el("img", { src, alt: "", draggable: false });
            const item = el("li", {}, image);
            item.style.flexGrow = clip.length;
            return item;
          }),
        );
        under.replaceChildren(...(data.song ? [wave(data.song, data.length)] : []));
        spread();
      }
      node.ariaValueMax = data.length.toFixed(1);
      dots.replaceChildren(
        ...notes.map(({ start, liked }) => {
          const dot = el("i", { className: liked ? "dot kept" : "dot" });
          dot.style.left = share(Math.min(start, data.length));
          return dot;
        }),
      );
    },
    follow(at, marked) {
      if (!shown) return;
      bird.style.left = share(at);
      bird.style.setProperty("--at", at / shown.length);
      node.ariaValueNow = at.toFixed(1);
      node.ariaValueText = clock(at);
      part.hidden = !marked;
      if (!marked) return;
      part.style.left = share(marked[0]);
      part.style.width = share(marked[1] - marked[0]);
    },
  };
}
