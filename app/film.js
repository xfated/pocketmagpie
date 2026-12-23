import { el } from "./common.js";

const MARGIN_FRAMES = 30;
const CELL_HEIGHT = 54;
const UPRIGHT_CELL_HEIGHT = 80;

export const frameAt = (seconds, fps) => Math.floor(seconds * fps + 1e-6);
export const middleOfFrame = (frame, fps) => (frame + 0.5) / fps;
export const firstFrameFrom = (seconds, fps) => Math.ceil(seconds * fps - 0.5 - 1e-6);

const sheetOf = (film, frame) => Math.floor(frame / (film.across * film.down));

export function paintFrame(node, { film, name, inspo }, frame, width, height) {
  const boxWidth = (height * film.width) / film.height;
  const sheet = sheetOf(film, frame);
  const place = frame % (film.across * film.down);
  const source = `/film/${encodeURIComponent(name)}/${sheet}${inspo ? "?kind=inspo" : ""}`;
  Object.assign(node.style, {
    backgroundImage: `url("${source}")`,
    backgroundSize: `${film.across * boxWidth}px ${film.down * height}px`,
    backgroundPosition: `${-(place % film.across) * boxWidth - (boxWidth - width) / 2}px ${-Math.floor(place / film.across) * height}px`,
  });
}

const DRAGGED_PIXELS = 3;

function turnWheelSideways(scroller, onGrab) {
  scroller.addEventListener(
    "wheel",
    (event) => {
      onGrab();
      if (Math.abs(event.deltaY) <= Math.abs(event.deltaX)) return;
      event.preventDefault();
      scroller.scrollLeft += event.deltaY;
    },
    { passive: false },
  );
}

function dragWithMouse(scroller, onGrab, onPick) {
  let dragged = null;
  scroller.addEventListener("pointerdown", (event) => {
    if (event.pointerType !== "mouse" || event.button) return;
    onGrab();
    dragged = { from: event.clientX, scrolled: scroller.scrollLeft, moved: false };
    scroller.setPointerCapture(event.pointerId);
  });
  scroller.addEventListener("pointermove", (event) => {
    if (!dragged) return;
    dragged.moved ||= Math.abs(event.clientX - dragged.from) > DRAGGED_PIXELS;
    if (dragged.moved) scroller.scrollLeft = dragged.scrolled + dragged.from - event.clientX;
  });
  scroller.addEventListener("pointerup", (event) => {
    const clicked = dragged && !dragged.moved;
    dragged = null;
    if (clicked) onPick(document.elementFromPoint(event.clientX, event.clientY));
  });
  scroller.addEventListener("pointercancel", () => (dragged = null));
}

function tapWithFinger(scroller, onPick) {
  scroller.addEventListener("click", ({ target, pointerType }) => pointerType !== "mouse" && onPick(target));
}

export function filmStrip({ onFrame, onGrab }) {
  const rows = el("div", { className: "rows" });
  const scroller = el("div", { className: "film" }, rows);
  const tab = el("span", { className: "tab" }, "Your inspo");
  const node = el("div", { className: "film-box" }, scroller, tab);
  let shown = null;
  let built = "";
  let held = false;
  let middle = 0;

  const cellWidth = () => rows.querySelector("i")?.offsetWidth ?? 0;

  function load() {
    const width = cellWidth();
    if (!width) return;
    const reach = Math.ceil(scroller.clientWidth / width / 2) + MARGIN_FRAMES;
    for (const row of rows.children) {
      for (let n = Math.max(0, middle - reach); n <= middle + reach; n++) {
        const cell = row.children[n];
        if (!cell || cell.painted || cell.frame === null) continue;
        paintFrame(cell, row.source, cell.frame, width, cell.offsetHeight);
        cell.painted = true;
      }
    }
  }

  function row(source, frames, frameOfColumn, cuts) {
    const cells = Array.from({ length: frames }, (_, n) => {
      const frame = frameOfColumn(n);
      const cell = el("i", { className: [cuts.has(n) && "cut", frame === null && "gone"].filter(Boolean).join(" ") });
      cell.frame = frame;
      cell.column = n;
      return cell;
    });
    const made = el("div", { className: source.inspo ? "inspo-row" : "draft-row" }, ...cells);
    made.source = source;
    return made;
  }

  const grab = () => {
    onGrab();
    held = true;
  };
  const pick = (cell) => {
    if (cell?.column === undefined) return;
    held = false;
    onFrame(cell.column);
  };

  scroller.addEventListener("touchstart", grab, { passive: true });
  turnWheelSideways(scroller, grab);
  dragWithMouse(scroller, grab, pick);
  tapWithFinger(scroller, pick);
  scroller.addEventListener("scroll", () => {
    const width = cellWidth();
    if (!width) return;
    const under = Math.max(0, Math.min(Math.floor(scroller.scrollLeft / width), shown.frames - 1));
    if (held && under !== middle) {
      middle = under;
      onFrame(under);
    }
    load();
  });

  return {
    node,
    release: () => (held = false),
    show(draft, inspo, cuts, ratio) {
      const upright = ratio < 1;
      const height = upright ? UPRIGHT_CELL_HEIGHT : CELL_HEIGHT;
      node.style.setProperty("--cell-height", `${height}px`);
      node.style.setProperty("--cell-width", `${upright ? Math.round(height * ratio) : (height * 16) / 9}px`);
      const key = JSON.stringify([draft, inspo, cuts, upright]);
      if (key === built) return;
      built = key;
      held = false;
      shown = draft;
      const marks = new Set(cuts);
      const mine = row(draft, draft.frames, (n) => n, marks);
      const theirs =
        inspo &&
        row(
          inspo,
          draft.frames,
          (n) => {
            const frame = frameAt(middleOfFrame(n, draft.fps), inspo.fps);
            return frame < inspo.frames ? frame : null;
          },
          new Set(),
        );
      rows.replaceChildren(...[mine, theirs].filter(Boolean));
      tab.hidden = !theirs;
    },
    centre(frame) {
      const width = cellWidth();
      if (!width) return;
      if (!held) {
        middle = frame;
        const to = frame * width + width / 2;
        if (Math.abs(scroller.scrollLeft - to) >= 1) scroller.scrollLeft = to;
      }
      load();
    },
  };
}
