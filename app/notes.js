import { button, change, clock, draw, el, keepTyping, post, refreshNow, say, shapeName, span } from "./common.js";
import { draftTitle } from "./drafts.js";

const QUICK = ["Take this out", "Shorter", "Longer", "Too loud", "Seen this already", "More like my inspo"];
const SHORTEST_PART = 0.2;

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
    button("chip", "× Cancel", cancel, { ariaLabel: "Cancel this note" }),
    ...QUICK.map((text) => button("chip", text, () => sendNote(text))),
    button("chip keep", "Keep this bit", () => keep()),
  );
  quick.setAttribute("role", "group");
  const list = el("ul", { className: "notes" });
  let spot = null;
  let from = null;
  let sending = false;
  let writtenOn = null;
  const typing = keepTyping(words, "note");

  const part = () => {
    if (from === null) return null;
    const { at } = now();
    return [Math.min(from, at), Math.max(from, at)];
  };

  const clear = () => {
    spot = null;
    from = null;
  };

  function cancel() {
    emptyBox();
    leave();
    onMark();
  }

  const reveal = () => form.scrollIntoView({ block: "nearest" });

  function leave() {
    clear();
    words.blur();
    quick.hidden = true;
  }

  function cancelIfEmpty() {
    if (words.value.trim()) return;
    quick.hidden = true;
    spot = null;
    onMark();
  }

  function mark() {
    from = from === null ? now().at : null;
    spot = null;
    onMark();
  }

  function moment(text, on = now()) {
    const marked = part();
    if (marked) {
      const [start, end] = marked;
      return [start, end - start > SHORTEST_PART ? end : null];
    }
    const { at, shot } = on;
    if (text === "Take this out" && !spot) return [shot.start, shot.start + shot.length];
    return [spot?.at ?? at, null];
  }

  async function send(text, liked, start, end, on = now()) {
    if (sending) return false;
    sending = true;
    const { draft, length } = on;
    const about = {
      text,
      liked,
      start,
      end: end === null ? null : Math.min(end, length),
      alternative: draft.alternative,
      revision: draft.revision,
    };
    if (spot) about.spot = { x: spot.x, y: spot.y, format: draft.format };
    const saved = await post("/api/comment", about);
    sending = false;
    if (!saved) return false;
    if (draft.name !== now().draft.name) say(`Your note is saved on ${draftTitle(draft).toLowerCase()}.`);
    clear();
    refreshNow();
    onMark();
    return true;
  }

  function sendNote(text) {
    return send(text, false, ...moment(text));
  }

  const typedOnAnotherDraft = () => writtenOn && writtenOn.draft.name !== now().draft.name;
  const whereTyped = () => (!spot && !part() && typedOnAnotherDraft() ? writtenOn : now());

  async function keep() {
    const typed = words.value;
    const on = typed.trim() ? whereTyped() : now();
    if (await send(typed.trim() || "Keep this bit", true, ...moment("", on), on)) emptyIfStill(typed);
  }

  const emptyIfStill = (sent) => words.value === sent && emptyBox();

  function emptyBox() {
    words.value = "";
    writtenOn = null;
    add.hidden = true;
    typing.save();
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const typed = words.value;
    const text = typed.trim();
    if (!text) return;
    const on = whereTyped();
    if (await send(text, false, ...moment(text, on), on)) emptyIfStill(typed);
  });
  words.addEventListener("input", () => {
    const empty = !words.value.trim();
    add.hidden = empty;
    writtenOn = empty ? null : (writtenOn ?? now());
    typing.save(writtenOn);
  });
  words.addEventListener("focus", () => {
    quick.hidden = false;
    reveal();
    onStart();
  });
  // A press on a quick note must not take the focus from the box, which would hide the notes first.
  quick.addEventListener("mousedown", (event) => event.preventDefault());
  form.addEventListener("mousedown", (event) => event.target === form && event.preventDefault());
  for (const place of [words, quick, form]) {
    place.addEventListener("focusout", ({ relatedTarget }) => {
      const switchedWindow = !document.hasFocus();
      if (!switchedWindow && !form.contains(relatedTarget) && !quick.contains(relatedTarget)) cancelIfEmpty();
    });
  }

  const keepAgain = (id) =>
    button("link", "Keep again", () => change("/api/comment/keep", { id, keep: true }), { id: `watch-keep-${id}` });

  function row(note, shownFormat) {
    const { id, start, end, text, x, format, done, liked, sort } = note;
    const moments = end === null ? clock(start) : span(start, end);
    const words = done
      ? el("p", {}, el("span", { className: "soft" }, text), el("br"), el("b", {}, "Done. "), done.note)
      : el("p", {}, text);
    const kept = liked && (sort?.keep ? el("b", { className: "keeping" }, "Keeping") : keepAgain(id));
    const elsewhere = format && format !== shownFormat && el("small", { className: "soft" }, `On the ${shapeName(format)} draft`);
    const reopen =
      done && button("link", "Open again", () => change("/api/reopen", { id }), { id: `watch-reopen-${id}` });
    return el(
      "li",
      {},
      button("moment", x === null ? moments : `${moments}, a spot`, () => onGo(note), { id: `watch-note-${id}` }),
      el("div", { className: "note-words" }, words, elsewhere, kept, reopen),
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
    takeOut: () => sendNote("Take this out"),
    get spot() {
      return spot;
    },
    unpoint: () => (spot = null),
    point(pointed) {
      from = null;
      spot = pointed;
    },
    write: () => words.focus({ preventScroll: true }),
    leaveDraft() {
      if (!writtenOn || typedOnAnotherDraft()) return;
      writtenOn = now();
      typing.save(writtenOn);
    },
    restore() {
      const [value, on] = typing.kept();
      if (words.value || !value) return;
      words.value = value;
      writtenOn = on;
      add.hidden = false;
    },
    leave,
    reveal,
    cancelIfEmpty,
    show(notes, format) {
      draw(list, [notes, format], () => notes.map((note) => row(note, format)));
    },
    follow(at, length) {
      const marked = part();
      const open = marked && marked[1] - marked[0] <= SHORTEST_PART;
      const label = marked
        ? open
          ? `${clock(marked[0])} to …`
          : span(...marked)
        : spot
          ? `${clock(spot.at)}, this spot`
          : `${clock(at)} of ${clock(length)}`;
      if (when.textContent !== label) when.textContent = label;
      words.placeholder = marked ? "Slide to where it ends" : "Leave a note";
    },
    get typing() {
      return document.activeElement === words;
    },
    get busy() {
      return document.activeElement === words || Boolean(words.value.trim() || spot || part());
    },
  };
}
