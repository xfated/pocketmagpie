import { clock, el, span } from "./common.js";

const SHORTEST_PART_SECONDS = 0.3;
const PART_STEP_SECONDS = 0.5;
// The engine refuses a part past the clip's end, and `length` is rounded to 2 places.
const ROUNDING_SECONDS = 0.01;

const partOf = (scene, end) => scene.part ?? [0, end];

const ARROWS = { ArrowLeft: -1, ArrowDown: -1, ArrowRight: 1, ArrowUp: 1 };

export function partPicker(made, length, { sceneOf, choose }) {
  const end = Math.max(0, length - ROUNDING_SECONDS);
  const fill = el("i", {});
  const handles = ["Where the part starts", "Where the part ends"].map((name) =>
    el("button", { type: "button", role: "slider", ariaLabel: name, ariaValueMin: "0", ariaValueMax: String(length) }),
  );
  const bar = el("div", { className: "trim" }, fill, ...handles);
  const hint = el("p", { className: "soft small" });
  const at = (event) => {
    const { left, width } = bar.getBoundingClientRect();
    return Math.min(end, Math.max(0, ((event.clientX - left) / width) * length));
  };
  const show = ([start, stop]) => {
    fill.style.left = `${(start / length) * 100}%`;
    fill.style.width = `${((stop - start) / length) * 100}%`;
    [start, stop].forEach((value, which) => {
      handles[which].style.left = `${(value / length) * 100}%`;
      handles[which].ariaValueNow = value.toFixed(1);
      handles[which].ariaValueText = clock(value);
    });
  };
  const keep = (part) => {
    made.dragging = null;
    choose([sceneOf(made.id)], true, part.map((value) => Number(value.toFixed(3))));
    made.player?.seek(part[0]);
    made.video?.play().catch(() => {});
  };
  const preview = (part, seen) => {
    made.dragging = part;
    show(part);
    hint.textContent = `Using ${span(...part)}`;
    made.player?.seek(seen);
  };
  const move = (from, to) => preview([Math.min(from, to), Math.max(from, to)], to);
  const forget = () => {
    made.dragging = null;
    made.showPart(sceneOf(made.id));
  };
  let from = null;
  bar.onpointerdown = (event) => {
    if (event.button !== 0) return;
    event.preventDefault();
    bar.setPointerCapture(event.pointerId);
    const [start, stop] = partOf(sceneOf(made.id), end);
    const grabbed = handles.indexOf(event.target);
    from = grabbed < 0 ? at(event) : grabbed ? start : stop;
    made.video?.pause();
    move(from, at(event));
  };
  bar.onpointermove = (event) => from !== null && move(from, at(event));
  bar.onpointerup = () => {
    if (from === null) return;
    from = null;
    const [start, stop] = made.dragging;
    if (stop - start >= SHORTEST_PART_SECONDS) keep(made.dragging);
    else forget();
  };
  bar.onpointercancel = () => {
    from = null;
    forget();
  };
  const nudge = (which, way) => {
    const part = [...(made.dragging ?? partOf(sceneOf(made.id), end))];
    const low = which ? part[0] + SHORTEST_PART_SECONDS : 0;
    const high = which ? end : part[1] - SHORTEST_PART_SECONDS;
    part[which] = Math.min(high, Math.max(low, part[which] + way * PART_STEP_SECONDS));
    made.video?.pause();
    preview(part, part[which]);
  };
  const settle = () => made.dragging && from === null && keep(made.dragging);
  handles.forEach((handle, which) => {
    handle.onkeydown = (event) => {
      if (!ARROWS[event.key]) return;
      event.preventDefault();
      nudge(which, ARROWS[event.key]);
    };
    handle.onkeyup = settle;
    handle.onblur = settle;
  });
  made.showPart = (scene) => {
    if (made.dragging) return;
    const part = partOf(scene, end);
    show(part);
    bar.classList.toggle("off", !scene.ticked);
    hint.textContent = scene.part
      ? `Using ${span(...part)} of ${clock(length)}. Slide along the bar to pick another part.`
      : "Slide along the bar to pick the part to use.";
  };
  return el("div", { className: "part" }, bar, hint);
}
