import { clock, el, span } from "./common.js";

const SHORTEST_PART_SECONDS = 0.3;
const PART_STEP_SECONDS = 0.5;

export const usedSpan = ({ start, end, parts }) => (parts.length ? [parts[0][0], parts.at(-1)[1]] : [start, end]);

export const spans = (parts) => parts.map((part) => span(...part)).join(" and ");

const ARROWS = { ArrowLeft: -1, ArrowDown: -1, ArrowRight: 1, ArrowUp: 1 };

export function partPicker(made, length, { sceneOf, choose }) {
  const scene = () => sceneOf(made.id);
  const fill = el("i", {});
  const handles = ["Where the part starts", "Where the part ends"].map((name) =>
    el("button", { type: "button", role: "slider", ariaLabel: name }),
  );
  const bar = el("div", { className: "trim" }, fill, ...handles);
  const hint = el("p", { className: "soft small" });
  const at = (event) => {
    const { left, width } = bar.getBoundingClientRect();
    const { start, end } = scene();
    return Math.min(end, Math.max(start, start + ((event.clientX - left) / width) * (end - start)));
  };
  const show = ([from, to]) => {
    const { start, end } = scene();
    const across = (value) => `${((value - start) / (end - start)) * 100}%`;
    fill.style.left = across(from);
    fill.style.width = `${((to - from) / (end - start)) * 100}%`;
    [from, to].forEach((value, which) => {
      handles[which].style.left = across(value);
      handles[which].ariaValueMin = String(start);
      handles[which].ariaValueMax = String(end);
      handles[which].ariaValueNow = value.toFixed(1);
      handles[which].ariaValueText = clock(value);
    });
  };
  const keep = (part) => {
    made.dragging = null;
    choose([scene()], true, part.map((value) => Number(value.toFixed(3))));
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
    made.showPart(scene());
  };
  let from = null;
  bar.onpointerdown = (event) => {
    if (event.button !== 0) return;
    event.preventDefault();
    bar.setPointerCapture(event.pointerId);
    const [start, stop] = usedSpan(scene());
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
    const part = [...(made.dragging ?? usedSpan(scene()))];
    const low = which ? part[0] + SHORTEST_PART_SECONDS : scene().start;
    const high = which ? scene().end : part[1] - SHORTEST_PART_SECONDS;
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
  made.showPart = (shown) => {
    if (made.dragging) return;
    show(usedSpan(shown));
    bar.classList.toggle("off", !shown.ticked);
    const using = spans(shown.parts);
    const of = shown.several ? "" : ` of ${clock(length)}`;
    hint.textContent = using
      ? `Using ${using}${of}. Slide along the bar to pick another part.`
      : "Slide along the bar to pick the part to use.";
  };
  return el("div", { className: "part" }, bar, hint);
}
