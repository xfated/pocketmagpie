import {
  answerOf,
  button,
  change,
  clock,
  draw,
  el,
  icon,
  inShownPlace,
  keepTyping,
  refreshNow,
  shapeName,
  span,
} from "./common.js";
import { draftTitle } from "./drafts.js";
import {
  isLoveOf,
  isSameMoment,
  isTooShort,
  isWhole,
  momentOn,
  movedTo,
  noteOn,
  spanOf,
  timesOf,
  titleOf,
  toSave,
  wholeOf,
} from "./subject.js";
import { talkIsWorking } from "./talk.js";

const TAKE_OUT = "Take this out";
const QUICK = [TAKE_OUT, "Shorter", "Longer", "Seen this already", "More like my inspo", "Too loud"];
const ABOUT_ONE_MOMENT = [TAKE_OUT, "Seen this already"];
const LOVED = "Love this";
const KEPT = "Keep this bit";

const saidIn = ({ text }) => ([LOVED, KEPT].includes(text) ? "" : text);
const isDoubleClick = ({ detail }) => detail > 1;

export function noteBox({ layers, now, onStart, onGo, onReturn, onMark }) {
  const words = el("input", {
    ariaLabel: "Your note",
    autocomplete: "off",
    maxLength: 600,
  });
  const title = el("h3", { tabIndex: -1 });
  const cancelButton = button("arrow", "×", cancel, { ariaLabel: "Cancel this note" });
  const answer = (id, name, below, more) =>
    el("button", { id, type: "button", className: "answer", ...more }, name, el("small", {}, below));
  const changeName = el("b", {});
  const loveName = el("span", {});
  const changeButton = answer("watch-change", changeName, "in this video", { type: "submit" });
  const loveButton = answer("watch-love", el("b", {}, icon("heart"), loveName), "more in future videos", {
    onclick: (event) => isDoubleClick(event) || love(),
  });
  const takeBackButton = button("x", "×", (event) => isDoubleClick(event) || takeLoveBack(), {
    id: "watch-take-love-back",
    ariaLabel: "Take your heart back",
  });
  const alreadyLoved = el(
    "p",
    { className: "already-loved" },
    icon("heart"),
    el("span", {}, "You love this"),
    takeBackButton,
  );
  const saveButton = el("button", { type: "submit", className: "go" }, "Save");
  const answers = el("div", { className: "answers" }, changeButton, loveButton, alreadyLoved, saveButton);
  const box = el("div", { className: "say" }, words);
  const form = el("form", {}, box, answers);
  const guide = el("p", { className: "guide", role: "status" });
  const markButton = button("chip", "From here to…", mark, { title: "Tap to mark from here to a later moment" });
  const quickNotes = QUICK.map((text) => button("chip", text, () => sendQuick(text)));
  const keepButton = button("chip", KEPT, keep);
  const quick = el("div", { className: "quick", ariaLabel: "Quick notes" }, ...quickNotes, keepButton, markButton);
  quick.setAttribute("role", "group");
  const wholeLink = button("link", "Write a note on the whole video", writeOnTheWhole, { id: "watch-whole" });
  const panel = el(
    "section",
    { className: "comment", ariaLabel: "Your comment" },
    el("div", { className: "about" }, title, cancelButton),
    form,
    guide,
    layers.node,
    wholeLink,
    quick,
  );
  const list = el("ul", { className: "notes" });
  const typing = keepTyping(words, "note");
  let subject = momentOn({ draft: {}, at: 0 });
  let listed = [];
  let justSaved = null;
  let told = null;
  let inUse = false;
  let comesAlong = true;
  const takenBack = new Set();

  const isEmpty = () => !words.value.trim();
  const hasWordsToLose = () => !isEmpty() && words.value !== (subject.editing && saidIn(subject.editing));
  const isOnShownDraft = () => subject.draft.name === now().draft.name;
  const isWholeHere = () => isWhole(subject) && isOnShownDraft();
  const isHere = () => isOnShownDraft() && (isWhole(subject) || isSameMoment(subject.at, now().at));
  const subjectHere = () => (isHere() && !isWhole(subject) ? subject : momentOn(now()));
  const isMadeOnShownDraft = ({ alternative, revision }) =>
    alternative === now().draft.alternative && revision === now().draft.revision;
  const isMarking = () => subject.from !== null && !subject.editing;

  function setSubject(made) {
    subject = made;
    typing.save(subject);
  }

  function emptyBox() {
    words.value = "";
    setSubject(momentOn(now()));
  }

  function leave() {
    words.blur();
    inUse = false;
    if (isEmpty() && !subject.editing) setSubject({ ...subject, spot: null, from: null });
  }

  function cancel() {
    emptyBox();
    leave();
    title.focus({ preventScroll: true });
    told = null;
    onMark();
  }

  const reveal = () => form.scrollIntoView({ block: "nearest" });

  function cancelIfEmpty() {
    if (!isEmpty()) return;
    inUse = false;
    if (!subject.editing) setSubject({ ...subject, spot: null });
    onMark();
  }

  function mark() {
    const here = subjectHere();
    setSubject({ ...here, spot: null, from: here.from === null ? here.at : null });
    told = null;
    onMark();
  }

  function writeOnTheWhole() {
    onStart();
    setSubject(wholeOf(now()));
    told = null;
    words.focus({ preventScroll: true });
    onMark();
  }

  function edit(note) {
    if (hasWordsToLose()) {
      words.focus({ preventScroll: true });
      return tell({ failed: "Save or cancel the note in the box first." });
    }
    emptyBox();
    onGo(note);
    words.value = saidIn(note);
    setSubject(noteOn(now(), note, (isMadeOnShownDraft(note) && layers.called(note.part)) || note.about || null));
    told = null;
    words.focus({ preventScroll: true });
    onMark();
  }

  function tell(line) {
    told = line;
    onMark();
    guide.scrollIntoView({ block: "nearest" });
  }

  function whatIsNext(saved, draft) {
    const lead = saved.liked ? "Saved." : "Noted.";
    if (draft.name !== now().draft.name) return { lead, then: `It’s on ${draftTitle(draft).toLowerCase()}.` };
    if (saved.loved) {
      const then = "Claude learns from it the next time you make a draft or write to it.";
      return { lead, then, toExplain: saidIn(saved) ? null : saved };
    }
    if (saved.liked) return { lead, then: "Claude leaves this as it is." };
    if (talkIsWorking()) return { lead: "Noted", then: "for the draft after this one." };
    return { lead, then: `Press “Make draft ${now().nextDraft}” to see it, or keep watching and add more.` };
  }

  async function save(text, feeling, about, where = toSave(about)) {
    const note = { text, ...feeling, ...where };
    const { result, error } = await answerOf("/api/comment", inShownPlace(note));
    if (error) {
      tell({ failed: error });
      return false;
    }
    justSaved = { ...note, ...note.spot, id: result.id };
    tell(whatIsNext(justSaved, about.draft));
    refreshNow();
    return true;
  }

  async function saveBox(text, feeling) {
    if (words.readOnly) return false;
    words.readOnly = true;
    const isSaved = await save(text, feeling, subject);
    words.readOnly = false;
    return isSaved;
  }

  async function sendBox(feeling, wordless) {
    const text = words.value.trim() || wordless;
    if (!text) return words.focus({ preventScroll: true });
    if (!(await saveBox(text, feeling))) return;
    emptyBox();
    leave();
    onMark();
  }

  const love = () => sendBox({ liked: true, loved: true }, LOVED);

  function takeOut() {
    const { shot, length } = now();
    const about = momentOn(now());
    const end = Math.min(shot.start + shot.length, length);
    return save(TAKE_OUT, {}, about, { ...toSave(about), start: shot.start, end });
  }

  async function keep() {
    const isStarted = isEmpty() && !subject.editing && !isWhole(subject);
    const about = isStarted ? { ...subject, part: null, called: null } : momentOn(now());
    if ((await save(KEPT, { liked: true }, about)) && isStarted) setSubject({ ...subject, spot: null, from: null });
    onMark();
  }

  async function sendQuick(text) {
    const isAboutTheShot = !subject.spot && subject.from === null;
    if (text === TAKE_OUT && isAboutTheShot) return takeOut();
    if (await saveBox(text, {})) setSubject(momentOn(now()));
    onMark();
  }

  const lovesHere = () => (isOnShownDraft() ? [...listed, justSaved].filter(Boolean).filter(isLoveOf(subject)) : []);
  const isWordless = (note) => !saidIn(note);

  async function takeLoveBack() {
    const { id } = lovesHere().find(isWordless);
    if (!(await change("/api/comment/remove", { id }))) return;
    takenBack.add(id);
    listed = listed.filter((note) => note.id !== id);
    justSaved = told = null;
    onMark();
    loveButton.focus({ preventScroll: true });
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const { liked, loved } = subject.editing ?? {};
    sendBox({ liked, loved });
  });
  words.addEventListener("input", () => {
    const isGivenUpElsewhere = isEmpty() && !subject.editing && !isHere();
    setSubject(isGivenUpElsewhere ? momentOn(now()) : subject);
    told = null;
    onMark();
  });
  words.addEventListener("focus", () => {
    inUse = true;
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
    const isOnItsControls = panel.contains(relatedTarget) && relatedTarget.tabIndex >= 0;
    if (inUse && !switchedWindow && !isOnItsControls) cancelIfEmpty();
  });

  const keepAgain = (id) =>
    button("link", "Keep again", () => change("/api/comment/keep", { id, keep: true }), { id: `watch-keep-${id}` });

  function row(note, shownFormat) {
    const { id, text, part, about, x, format, done, liked, loved, sort } = note;
    const moment = isWhole(note) ? "Whole video" : x === null ? timesOf(note) : `${timesOf(note)}, a spot`;
    const heart = loved && el("span", { className: "loved" }, icon("heart"));
    const said = done
      ? el("p", {}, el("span", { className: "soft" }, text), el("br"), el("b", {}, "Done. "), done.note)
      : el("p", {}, heart, text);
    const partName = !isWhole(note) && ((isMadeOnShownDraft(note) && layers.nameOf(part)) || about);
    if (partName) said.prepend(el("small", {}, partName));
    const kept = liked && (sort?.keep ? !loved && el("b", { className: "keeping" }, "Keeping") : keepAgain(id));
    const elsewhere = format && format !== shownFormat && el("small", { className: "soft" }, `On the ${shapeName(format)} draft`);
    const place = [partName, moment].filter(Boolean).join(", ");
    const actions = done
      ? button("link", "Open again", () => change("/api/reopen", { id }), { id: `watch-reopen-${id}` })
      : button("link", "Edit", () => edit(note), { id: `watch-edit-${id}`, ariaLabel: `Edit the note: ${place}: ${text}` });
    return el(
      "li",
      {},
      button("moment", moment, () => onGo(note), { id: `watch-note-${id}` }),
      el("div", { className: "note-words" }, said, elsewhere, kept, actions),
      button("x", "×", () => change("/api/comment/remove", { id }), {
        id: `watch-remove-${id}`,
        ariaLabel: `Remove the note: ${place}: ${text}`,
      }),
    );
  }

  function titleNow(at, length, playing) {
    if (!isOnShownDraft()) return `${titleOf(subject)}, on ${draftTitle(subject.draft).toLowerCase()}`;
    if (subject.editing || !isHere()) return titleOf(subject);
    if (isWhole(subject)) return "The whole video";
    const marked = spanOf(subject);
    if (marked) return isTooShort(marked) ? `${clock(marked[0])} to …` : span(...marked);
    if (subject.spot) return `${clock(at)}, this spot`;
    return `${playing ? "" : "Paused at "}${clock(at)} of ${clock(length)}`;
  }

  function question() {
    const { editing, called } = subject;
    if (editing) return editing.liked ? "What do you like about it?" : "What would you change?";
    if (isMarking()) return "Slide to where it ends";
    const own = isHere() && layers.question();
    if (own) return own;
    return called ? `What do you think of ${called}?` : "What would you change or love?";
  }

  function toldLine({ failed, lead, then, toExplain }) {
    if (failed) return [failed];
    return [lead && el("b", {}, lead), ` ${then} `, toExplain && button("link", "Say why", () => edit(toExplain), { id: "watch-say-why" })];
  }

  function drawGuide() {
    guide.classList.toggle("answered", Boolean(told));
    guide.classList.toggle("failed", Boolean(told?.failed));
    draw(guide, told ?? layers.hint(), () => (told ? toldLine(told) : [layers.hint()]));
  }

  function withoutTakenBack(notes) {
    const isAnswered = (wanted) => notes.some(({ id }) => id === wanted);
    for (const id of takenBack) if (!isAnswered(id)) takenBack.delete(id);
    return notes.filter(({ id }) => !takenBack.has(id));
  }

  function drawAnswers(playing) {
    const isEditing = Boolean(subject.editing);
    const it = isWhole(subject) ? "it" : "this";
    const loves = isEmpty() ? lovesHere() : [];
    const isLoved = loves.length > 0;
    changeName.textContent = `Change ${it}`;
    loveName.textContent = `Love ${it}`;
    changeButton.classList.toggle("ready", !isEmpty());
    changeButton.hidden = isEditing;
    loveButton.hidden = isEditing || isLoved;
    alreadyLoved.hidden = isEditing || !isLoved;
    takeBackButton.hidden = !loves.some(isWordless);
    saveButton.hidden = !isEditing;
    answers.classList.toggle("waiting", playing);
  }

  function drawWaysToStart(playing) {
    const isEditing = Boolean(subject.editing);
    const whole = isWhole(subject);
    wholeLink.hidden = playing || isEditing || isWholeHere();
    quick.hidden = !inUse || !isEmpty() || isEditing || (Boolean(subject.part) && !whole);
    quickNotes.forEach((each, n) => (each.hidden = whole && ABOUT_ONE_MOMENT.includes(QUICK[n])));
    markButton.hidden = keepButton.hidden = whole;
    markButton.ariaPressed = String(isMarking());
  }

  function keepTheFocusInThePanel(focused) {
    const isGone = panel.contains(focused) && !focused.checkVisibility({ visibilityProperty: true });
    if (isGone) title.focus({ preventScroll: true });
  }

  const isBusy = () =>
    document.activeElement === words ||
    !isEmpty() ||
    Boolean(subject.spot || subject.from !== null || subject.editing || isWhole(subject));

  function followThePlaying(at) {
    if (isEmpty()) setSubject({ ...momentOn(now()), from: isMarking() ? subject.from : null });
    else if (isMarking() && comesAlong) setSubject({ ...subject, at });
  }

  function returnToTheWords() {
    if (!isOnShownDraft() || isWhole(subject)) return;
    onReturn(subject.at);
  }

  return {
    panel,
    box,
    form,
    list,
    keep,
    takeOut,
    leave,
    reveal,
    tell,
    cancelIfEmpty,
    focusTitle: () => title.focus({ preventScroll: true }),
    write: () => words.focus({ preventScroll: true }),
    get spot() {
      return isOnShownDraft() && subject.spot && { ...subject.spot, start: subject.at };
    },
    get span() {
      return isOnShownDraft() ? spanOf(subject) : null;
    },
    get typing() {
      return document.activeElement === words;
    },
    get writing() {
      return !isEmpty() || Boolean(subject.editing);
    },
    get busy() {
      return isBusy() || Boolean(subject.part);
    },
    draftOpened() {
      told = null;
      if (isEmpty()) {
        const [value = "", kept] = typing.kept();
        words.value = value;
        const moment = momentOn(now());
        setSubject(kept ? { ...moment, ...kept } : moment);
      }
      if (!isEmpty()) returnToTheWords();
    },
    leaving() {
      comesAlong = isHere();
    },
    moved() {
      told = null;
      const isFixed = Boolean(subject.editing) || isWhole(subject);
      if (isEmpty() && (isFixed || !isOnShownDraft())) setSubject(momentOn(now()));
      else if (comesAlong && !isFixed) setSubject(movedTo(subject, now().at, layers.isOn));
    },
    played() {
      told = null;
      comesAlong = isHere();
    },
    wentTo(note) {
      told = null;
      if (!isEmpty()) return;
      const part = isWhole(note) || !isMadeOnShownDraft(note) ? null : (note.part ?? null);
      setSubject({ ...momentOn(now()), part, called: layers.called(part) });
    },
    pick(part) {
      told = null;
      setSubject({ ...subjectHere(), part, called: layers.called(part) });
    },
    point({ x, y }) {
      told = null;
      const screen = now();
      const { editing } = subject;
      const moved = isOnShownDraft() && !isWhole(subject) ? movedTo(subject, screen.at, layers.isOn) : momentOn(screen);
      setSubject({ ...moved, editing, from: null, spot: { x, y, format: screen.draft.format } });
    },
    back() {
      if (subject.editing) {
        if (hasWordsToLose()) return false;
        emptyBox();
        return true;
      }
      if (!isHere()) return false;
      if (subject.spot || subject.from !== null) setSubject({ ...subject, spot: null, from: null });
      else if (isWhole(subject)) setSubject(momentOn(now()));
      else if (subject.part) layers.goBack();
      else return false;
      return true;
    },
    show(answered, format) {
      const notes = withoutTakenBack(answered);
      const isListed = (among) => among.some(({ id }) => id === subject.editing?.id);
      if (isListed(listed) && isOnShownDraft() && !isListed(notes)) setSubject({ ...subject, editing: null });
      listed = notes;
      if (notes.some(({ id }) => id === justSaved?.id)) justSaved = null;
      const names = notes.map(({ part }) => layers.nameOf(part));
      draw(list, [notes, format, names], () => notes.map((note) => row(note, format)));
    },
    follow(at, length, playing) {
      const focused = document.activeElement;
      if (playing) followThePlaying(at);
      if (playing || subject.editing || isWholeHere()) layers.hide();
      else layers.show(at, listed.filter(isMadeOnShownDraft), isHere() ? subject.part : null);
      const label = titleNow(at, length, playing);
      if (title.textContent !== label) title.textContent = label;
      words.placeholder = question();
      cancelButton.hidden = !isBusy();
      drawAnswers(playing);
      drawWaysToStart(playing);
      drawGuide();
      keepTheFocusInThePanel(focused);
    },
  };
}
