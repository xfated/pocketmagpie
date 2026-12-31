import { button, change, clock, draw, el, icon, keepTyping, post, refreshNow, say, shapeName, span } from "./common.js";
import { draftTitle } from "./drafts.js";
import { talkIsWorking } from "./talk.js";

const QUICK = ["Take this out", "Shorter", "Longer", "Seen this already", "More like my inspo", "Too loud"];
const ABOUT_ONE_MOMENT = ["Take this out", "Seen this already"];
const LOVED = "Love this";
const KEPT = "Keep this bit";
const WHOLE_VIDEO = "whole_video";
const WHOLE_CLIP = /^clips\/\d+$/;
const SHORTEST_PART = 0.2;

export const isWhole = ({ part }) => part === WHOLE_VIDEO;
const momentOf = ({ start, end }) => (end === null ? clock(start) : span(start, end));
const saidIn = ({ text }) => ([LOVED, KEPT].includes(text) ? "" : text);
const spotOf = ({ x, y, format }) => (typeof x === "number" ? { x, y, format } : undefined);

export function noteBox({ layers, now, onStart, onGo, onReturn, onMark }) {
  const words = el("input", {
    ariaLabel: "Your note",
    autocomplete: "off",
    maxLength: 600,
  });
  const title = el("h3", {});
  const cancelButton = button("arrow", "×", cancel, { ariaLabel: "Cancel this note" });
  const box = el("div", { className: "say" }, words);
  const answer = (id, name, below, more) =>
    el("button", { id, type: "button", className: "answer", ...more }, el("b", {}, name), el("small", {}, below));
  const changeButton = answer("watch-change", "", "in this video", { type: "submit" });
  const loveButton = answer("watch-love", "", "more in future videos", { onclick: () => love() });
  loveButton.firstChild.prepend(icon("heart"), el("span", {}));
  const saveButton = el("button", { type: "submit", className: "go" }, "Save");
  const answers = el("div", { className: "answers" }, changeButton, loveButton, saveButton);
  const form = el("form", {}, box, answers);
  const guide = el("p", { className: "guide", role: "status" });
  const markButton = button("chip", "From here to…", mark, { title: "Tap to mark from here to a later moment" });
  const quickNotes = QUICK.map((text) => button("chip", text, () => sendNote(text)));
  const keepButton = button("chip", KEPT, () => keep());
  const quick = el(
    "div",
    { className: "quick", hidden: true, ariaLabel: "Quick notes" },
    ...quickNotes,
    keepButton,
    markButton,
  );
  quick.setAttribute("role", "group");
  const wholeLink = button("link", "Write a note on the whole video", writeOnTheWhole, { id: "watch-whole" });
  const panel = el(
    "section",
    { className: "comment", ariaLabel: "Your comment" },
    el("div", { className: "about" }, title, cancelButton),
    form,
    guide,
    quick,
    layers.node,
    wholeLink,
  );
  const list = el("ul", { className: "notes" });
  let listed = [];
  let spot = null;
  let from = null;
  let whole = false;
  let editing = null;
  let next = null;
  let sending = false;
  let writtenOn = null;
  const typing = keepTyping(words, "note");

  const isEmpty = () => !words.value.trim();
  const place = () => ({ ...now(), part: layers.picked, whole, editing });

  const marked = () => {
    if (from === null) return null;
    const { at } = now();
    return [Math.min(from, at), Math.max(from, at)];
  };

  function unmark() {
    spot = null;
    from = null;
  }

  function clear() {
    unmark();
    whole = false;
    editing = null;
    next = null;
    layers.pick(null);
  }

  function cancel() {
    emptyBox();
    clear();
    leave();
    onMark();
  }

  const reveal = () => box.scrollIntoView({ block: "nearest" });

  function leave() {
    unmark();
    words.blur();
    quick.hidden = true;
  }

  function cancelIfEmpty() {
    if (!isEmpty()) return;
    quick.hidden = true;
    spot = null;
    onMark();
  }

  function mark() {
    from = from === null ? now().at : null;
    spot = null;
    next = null;
    onMark();
  }

  function writeOnTheWhole() {
    onStart();
    clear();
    whole = true;
    keepWords();
    words.focus({ preventScroll: true });
    onMark();
  }

  function edit(note) {
    if (!isEmpty()) {
      say("Save or cancel the note in the box first.", true);
      return words.focus();
    }
    onGo(note);
    clear();
    editing = note;
    words.value = saidIn(note);
    keepWords();
    words.focus({ preventScroll: true });
    onMark();
  }

  function momentFor(text, on) {
    const part = marked();
    if (part) {
      const [start, end] = part;
      return { start, end: end - start > SHORTEST_PART ? end : null };
    }
    const { at, shot } = on;
    const isAboutTheShot = !spot && (!on.part || WHOLE_CLIP.test(on.part));
    if (text === "Take this out" && isAboutTheShot) return { start: shot.start, end: shot.start + shot.length };
    return { start: spot?.at ?? at, end: null };
  }

  function subjectOf(text, on) {
    if (on.editing) {
      const { start, end, part, alternative, revision } = on.editing;
      return { start, end, part, alternative, revision, spot: spotOf(on.editing) };
    }
    const { alternative, revision, format } = on.draft;
    if (on.whole) return { start: 0, end: null, part: WHOLE_VIDEO, alternative, revision };
    const { start, end } = momentFor(text, on);
    return {
      start,
      end: end === null ? null : Math.min(end, on.length),
      part: on.part,
      alternative,
      revision,
      spot: spot ? { x: spot.x, y: spot.y, format } : undefined,
    };
  }

  function whatIsNext({ liked, loved }, id, note) {
    if (loved) {
      const learns = "Saved. Claude learns from it the next time you make a draft or write to it.";
      return { id, words: learns, wordless: saidIn(note) ? null : { ...note, ...note.spot, id } };
    }
    if (liked) return { id, words: "Saved. Claude leaves this as it is." };
    const seeIt = `Noted. Press “Make draft ${now().nextDraft}” to see it, or keep watching and add more.`;
    return { id, words: talkIsWorking() ? "Noted for the draft after this one." : seeIt };
  }

  async function send(text, feeling, on = place()) {
    if (sending) return false;
    sending = true;
    const note = { text, ...feeling, ...subjectOf(text, on) };
    const saved = await post("/api/comment", note);
    if (saved && on.editing) await post("/api/comment/remove", { id: on.editing.id });
    sending = false;
    if (!saved) return false;
    clear();
    if (on.draft.name === now().draft.name) next = whatIsNext(feeling, saved.id, note);
    else say(`Your note is saved on ${draftTitle(on.draft).toLowerCase()}.`);
    refreshNow();
    onMark();
    return true;
  }

  const sendNote = (text) => send(text, {});

  const typedOnAnotherDraft = () => writtenOn && writtenOn.draft.name !== now().draft.name;
  const whereTyped = () => (!spot && !marked() && typedOnAnotherDraft() ? writtenOn : place());

  async function sendTyped(feeling, wordless) {
    const typed = words.value;
    const text = typed.trim() || wordless;
    if (!text) return words.focus({ preventScroll: true });
    const on = isEmpty() ? place() : whereTyped();
    if (await send(text, feeling, on)) emptyIfStill(typed);
  }

  const keep = () => sendTyped({ liked: true }, KEPT);
  const love = () => sendTyped({ liked: true, loved: true }, LOVED);

  function emptyIfStill(sent) {
    if (words.value !== sent) return;
    emptyBox();
    leave();
    onMark();
  }

  function emptyBox() {
    words.value = "";
    writtenOn = null;
    typing.save();
  }

  function keepWords() {
    if (!typedOnAnotherDraft()) writtenOn = isEmpty() ? null : place();
    typing.save(writtenOn);
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const { liked, loved } = whereTyped().editing ?? {};
    sendTyped({ liked, loved });
  });
  words.addEventListener("input", () => {
    if (isEmpty()) writtenOn = null;
    next = null;
    keepWords();
    onMark();
  });
  words.addEventListener("focus", () => {
    quick.hidden = false;
    reveal();
    onStart();
    onMark();
  });
  // A press on a button must not take the focus from the box, which would move the button before the click lands.
  panel.addEventListener("mousedown", (event) => {
    if (document.activeElement === words && event.target.closest("button")) event.preventDefault();
  });
  panel.addEventListener("focusout", ({ relatedTarget }) => {
    const switchedWindow = !document.hasFocus();
    if (!quick.hidden && !switchedWindow && !panel.contains(relatedTarget)) cancelIfEmpty();
  });

  const keepAgain = (id) =>
    button("link", "Keep again", () => change("/api/comment/keep", { id, keep: true }), { id: `watch-keep-${id}` });

  function row(note, shownFormat) {
    const { id, text, about, x, format, done, liked, loved, sort } = note;
    const moment = isWhole(note) ? "Whole video" : x === null ? momentOf(note) : `${momentOf(note)}, a spot`;
    const heart = loved && el("span", { className: "loved" }, icon("heart"));
    const words = done
      ? el("p", {}, el("span", { className: "soft" }, text), el("br"), el("b", {}, "Done. "), done.note)
      : el("p", {}, heart, text);
    if (about && !isWhole(note)) words.prepend(el("small", {}, about));
    const kept = liked && (sort?.keep ? !loved && el("b", { className: "keeping" }, "Keeping") : keepAgain(id));
    const elsewhere = format && format !== shownFormat && el("small", { className: "soft" }, `On the ${shapeName(format)} draft`);
    const actions = done
      ? button("link", "Open again", () => change("/api/reopen", { id }), { id: `watch-reopen-${id}` })
      : button("link", "Edit", () => edit(note), { id: `watch-edit-${id}`, ariaLabel: `Edit the note: ${text}` });
    return el(
      "li",
      {},
      button("moment", moment, () => onGo(note), { id: `watch-note-${id}` }),
      el("div", { className: "note-words" }, words, elsewhere, kept, actions),
      button("x", "×", () => change("/api/comment/remove", { id }), {
        id: `watch-remove-${id}`,
        ariaLabel: `Remove the note: ${text}`,
      }),
    );
  }

  function titleAt(at, length, playing) {
    if (editing) return isWhole(editing) ? "Your note on the whole video" : `Your note at ${momentOf(editing)}`;
    if (whole) return "The whole video";
    const part = marked();
    if (part) return part[1] - part[0] <= SHORTEST_PART ? `${clock(part[0])} to …` : span(...part);
    if (spot) return `${clock(spot.at)}, this spot`;
    return `${playing ? "" : "Paused at "}${clock(at)} of ${clock(length)}`;
  }

  function question() {
    if (editing?.liked) return "What do you like about it?";
    if (editing) return "What would you change?";
    if (from !== null) return "Slide to where it ends";
    return layers.question();
  }

  function drawGuide() {
    const sayWhy = next?.wordless;
    draw(guide, next ?? layers.hint(), () =>
      next
        ? [next.words, sayWhy && " ", sayWhy && button("link", "Say why", () => edit(sayWhy), { id: "watch-say-why" })]
        : [layers.hint()],
    );
  }

  function showAnswers(playing) {
    const it = whole ? "it" : "this";
    changeButton.firstChild.textContent = `Change ${it}`;
    loveButton.querySelector("span").textContent = `Love ${it}`;
    changeButton.classList.toggle("ready", !isEmpty());
    changeButton.hidden = loveButton.hidden = Boolean(editing);
    saveButton.hidden = !editing;
    answers.hidden = playing;
    wholeLink.hidden = playing || whole || Boolean(editing);
    quickNotes.forEach((each, n) => (each.hidden = !isEmpty() || Boolean(editing) || (whole && ABOUT_ONE_MOMENT.includes(QUICK[n]))));
    markButton.hidden = keepButton.hidden = whole || Boolean(editing);
    markButton.ariaPressed = String(from !== null);
  }

  const isBusy = () => document.activeElement === words || Boolean(!isEmpty() || spot || marked() || whole || editing);

  function leaveIfEmpty() {
    if (!isEmpty()) return false;
    whole = false;
    editing = null;
    return true;
  }

  return {
    panel,
    box,
    list,
    clear,
    part: marked,
    keep,
    takeOut: () => sendNote("Take this out"),
    get spot() {
      return spot;
    },
    moved() {
      next = null;
      spot = null;
      leaveIfEmpty();
    },
    played() {
      next = null;
      spot = null;
      if (leaveIfEmpty()) layers.pick(null);
    },
    picked() {
      next = null;
      keepWords();
    },
    point(pointed) {
      from = null;
      next = null;
      spot = pointed;
    },
    write: () => words.focus({ preventScroll: true }),
    leaveDraft() {
      if (!writtenOn || typedOnAnotherDraft()) return;
      writtenOn = place();
      typing.save(writtenOn);
    },
    restore() {
      const [value, on] = typing.kept();
      if (words.value || !value) return;
      words.value = value;
      writtenOn = on;
      if (!on || typedOnAnotherDraft()) return;
      ({ whole = false, editing = null } = on);
      onReturn(on);
    },
    leave,
    back() {
      if (editing) emptyBox();
      if (!whole && !editing) return false;
      whole = false;
      editing = null;
      keepWords();
      return true;
    },
    reveal,
    cancelIfEmpty,
    show(notes, format) {
      listed = notes;
      draw(list, [notes, format], () => notes.map((note) => row(note, format)));
    },
    follow(at, length, playing) {
      if (playing || whole || editing) layers.hide();
      else layers.show(at, listed);
      const label = titleAt(at, length, playing);
      if (title.textContent !== label) title.textContent = label;
      words.placeholder = question();
      cancelButton.hidden = !isBusy();
      showAnswers(playing);
      drawGuide();
    },
    get typing() {
      return document.activeElement === words;
    },
    get busy() {
      return isBusy() || Boolean(layers.picked);
    },
  };
}
