import { button, change, clock, draw, el, post, refreshNow } from "./common.js";

const QUICK = ["Take this out", "Shorter", "Longer", "Too loud", "Seen this already", "More like my inspo"];
const SHORTEST_PART = 0.2;
const hundredths = (seconds) => Math.round(seconds * 100) / 100;

export function noteBox({ now, onStart, onGo, onMark }) {
  const words = el("input", {
    ariaLabel: "Your note",
    autocomplete: "off",
    maxLength: 600,
  });
  const when = button("when", "0:00", () => mark(), { title: "Tap to mark from here to a later moment" });
  const add = el("button", { className: "go", hidden: true }, "Add");
  const form = el("form", { className: "say" }, when, words, add);
  const quick = el(
    "div",
    { className: "quick", hidden: true, ariaLabel: "Quick notes" },
    ...QUICK.map((text) => button("chip", text, () => say(text))),
    button("chip keep", "Keep this bit", () => keep()),
  );
  quick.setAttribute("role", "group");
  const list = el("ul", { className: "notes" });
  let spot = null;
  let from = null;
  let sending = false;

  const part = () => {
    if (from === null) return null;
    const { at } = now();
    return [Math.min(from, at), Math.max(from, at)];
  };

  const clear = () => {
    spot = null;
    from = null;
  };

  function mark() {
    from = from === null ? now().at : null;
    spot = null;
    onMark();
  }

  function moment(text) {
    const marked = part();
    if (marked) {
      const [start, end] = marked;
      return [start, end - start > SHORTEST_PART ? end : null];
    }
    const { at, shot } = now();
    if (text === "Take this out" && !spot) return [shot.start, shot.start + shot.length];
    return [spot?.at ?? at, null];
  }

  async function send(text, liked, start, end) {
    const { draft, length } = now();
    if (!draft || sending) return false;
    sending = true;
    const about = {
      text,
      liked,
      start: hundredths(start),
      end: end === null ? null : hundredths(Math.min(end, length)),
      alternative: draft.alternative,
      revision: draft.revision,
    };
    if (spot) about.spot = { x: spot.x, y: spot.y, format: draft.format };
    const saved = await post("/api/comment", about);
    sending = false;
    if (!saved) return false;
    clear();
    refreshNow();
    onMark();
    return true;
  }

  function say(text) {
    return send(text, false, ...moment(text));
  }

  async function keep() {
    const typed = words.value;
    if (await send(typed.trim() || "Keep this bit", true, ...moment())) emptyIfStill(typed);
  }

  function emptyIfStill(sent) {
    if (words.value !== sent) return;
    words.value = "";
    add.hidden = true;
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const typed = words.value;
    if (typed.trim() && (await send(typed.trim(), false, ...moment()))) emptyIfStill(typed);
  });
  words.addEventListener("input", () => (add.hidden = !words.value.trim()));
  words.addEventListener("focus", () => {
    quick.hidden = false;
    onStart();
  });
  // A press on a quick note must not take the focus from the box, which would hide the notes first.
  quick.addEventListener("mousedown", (event) => event.preventDefault());
  for (const place of [words, quick, form]) {
    place.addEventListener("focusout", ({ relatedTarget }) => {
      if (!form.contains(relatedTarget) && !quick.contains(relatedTarget) && !words.value.trim()) quick.hidden = true;
    });
  }

  function row(note) {
    const { id, start, end, text, x, done, liked, sort } = note;
    const moments = end === null ? clock(start) : `${clock(start)} to ${clock(end)}`;
    const words = done
      ? el("p", {}, el("span", { className: "soft" }, text), el("br"), el("b", {}, "Done. "), done.note)
      : el("p", {}, text);
    const staying = liked && sort?.keep && el("b", { className: "staying" }, "Staying");
    const reopen =
      done && button("link", "Open again", () => change("/api/reopen", { id }), { id: `watch-reopen-${id}` });
    return el(
      "li",
      {},
      button("moment", x === null ? moments : `${moments}, a spot`, () => onGo(note), { id: `watch-note-${id}` }),
      el("div", { className: "note-words" }, words, staying, reopen),
      button("x", "×", () => change("/api/comment/remove", { id }), {
        id: `watch-remove-${id}`,
        ariaLabel: `Remove the note: ${text}`,
      }),
    );
  }

  return {
    form,
    quick,
    list,
    clear,
    part,
    keep,
    takeOut: () => say("Take this out"),
    get spot() {
      return spot;
    },
    unpoint: () => (spot = null),
    point(pointed) {
      from = null;
      spot = pointed;
    },
    write: () => words.focus({ preventScroll: true }),
    leave() {
      clear();
      words.blur();
      quick.hidden = true;
    },
    show(notes) {
      draw(list, notes, () => notes.map(row));
    },
    follow(at) {
      const marked = part();
      const open = marked && marked[1] - marked[0] <= SHORTEST_PART;
      const label = marked
        ? `${clock(marked[0])} to ${open ? "…" : clock(marked[1])}`
        : spot
          ? `${clock(spot.at)}, this spot`
          : clock(at);
      if (when.textContent !== label) when.textContent = label;
      words.placeholder = marked ? "Slide to where it ends" : "What would you change here?";
    },
    get typing() {
      return document.activeElement === words;
    },
  };
}
