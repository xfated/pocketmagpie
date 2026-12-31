import { answerOf, button, draw, el, inShownPlace, keepTyping, prefersStillness, refreshNow, sayUnder, write } from "./common.js";
import { CLAUDE_WRITES, SEEN_BEFORE_MADE, pickFirst, storyWaits } from "./questions.js";
import { openTalk, talkIsWorking, terminalListens } from "./talk.js";

const LONGEST_STORY = 2000;
const LIMIT_SAID_FROM = 1900;
const NOW = "Your story now";

function lineAfter({ claude, why }, words) {
  if (claude === "later") return why;
  if (claude === "saved") return "";
  return words ? "Claude has your words." : "Claude has your story and carries on.";
}

function wordsOfPick({ proposals, own_words: theirs }, has_cut) {
  const one = proposals.length === 1;
  const wrote = `Claude ${one && theirs ? "changed it" : `wrote ${one ? "this" : "these"} for your clips`}.`;
  const then = has_cut
    ? `${one ? "Use it" : "Pick one"} for your next draft, or change it. Your draft stays.`
    : `${one ? "" : "Pick one, or change it. "}Your video is only made once you agree.`;
  return [one ? "Is this your story?" : "Pick your story", `${wrote} ${then}`];
}

function wordsOfNone({ story, has_cut, next_draft }, sent) {
  if (sent)
    return talkIsWorking()
      ? [CLAUDE_WRITES, SEEN_BEFORE_MADE]
      : ["You asked for another story", "See in the chat what Claude said. You can also write again here."];
  const make = has_cut ? `Make draft ${next_draft}` : "Make my video";
  if (talkIsWorking()) {
    if (story.wanted)
      return ["Claude is looking for stories in your clips", "You choose one before your video is made."];
    return ["Your story", `When Claude is done, press ${make}. It suggests a few stories first.`];
  }
  if (has_cut) return ["Your story", `Press ${make}, and Claude suggests a few stories first. Your draft stays.`];
  return ["Your story", `Press ${make}, and Claude suggests a few stories from your clips. You choose before it is made.`];
}

function wordsOfStep(wishes, choosing, waits, sent) {
  const { story, has_cut } = wishes;
  if (story.step === "agreed") return ["Your story", ""];
  if (story.step === "pick") return wordsOfPick(story, has_cut);
  if (story.step === "none") return wordsOfNone(wishes, sent);
  if (choosing)
    return story.proposals.length === 1 ? ["Is this your story?", ""] : ["Pick your story", "Pick one, or change it."];
  if (waits === "chat") return ["Claude answered in the chat", ""];
  if (waits === "retry") return ["Claude hasn’t read your words yet", ""];
  const writes = terminalListens() ? "Claude has your words and is writing. " : "";
  return [CLAUDE_WRITES, `${writes}${SEEN_BEFORE_MADE}`];
}

const twinOf = ({ agreed, proposals }) =>
  proposals.find(({ title, text }) => title === agreed?.title && text === agreed.text)?.number;

export function storyPart({ changed }) {
  let shown = null;
  let seen;
  let picked = { key: null, number: 0 };
  let choosingFor;
  let sent = null;
  let prefill = null;
  let prefilledFor = null;
  let newestKey;
  let said = null;
  let problem = "";
  let offline = false;
  let sending = false;
  let pressable = "";

  const title = el("h2", { id: "story-title", className: "wish-title", tabIndex: -1 });
  const news = el("p", { className: "unseen", role: "status" });
  const intro = el("p", { className: "soft" });
  const openChat = button("go", "Open the chat", () => openTalk(), { id: "story-chat" });
  const detail = el("p", { dir: "auto" });
  const theirWords = el("blockquote", { dir: "auto" });
  const theirs = el("figure", { className: "you-wrote" }, el("figcaption", { className: "soft" }, "You wrote"), theirWords);
  const agreedNow = el("span", { className: "soft small" }, NOW);
  const agreedTitle = el("b");
  const agreedText = el("p");
  const agreed = el("div", { className: "story-agreed", dir: "auto" }, agreedNow, agreedTitle, agreedText);
  const anchor = el("span", { hidden: true });
  const cards = el("div", { className: "director-cards" });
  const choices = el("fieldset", { className: "story-choices" }, cards);
  choices.setAttribute("aria-labelledby", title.id);
  const box = el("textarea", { id: "story-words", rows: 2, maxLength: LONGEST_STORY, dir: "auto" });
  box.setAttribute("aria-describedby", "story-limit");
  const label = el("label", { htmlFor: box.id });
  const limit = el("p", { id: "story-limit", className: "soft small", role: "status" });
  const boxed = el("div", { className: "story-box" }, label, box, limit);
  const failed = el("p", { className: "warning small", role: "alert" });
  const untold = el("p", { className: "warning small" });
  const send = button("go", "", () => sendIt(), { id: "story-send" });
  const hint = el("p", { id: "story-hint", className: "soft small" });
  const sendRow = el("div", { className: "row story-send" }, send, hint);
  const answered = el("p", { className: "story-told", role: "status" });
  const change = button("link", "Change it", () => choose(), { id: "story-change" });
  const keep = button("link", "Keep the story I have", () => stopChoosing(change), { id: "story-keep" });
  const instead = button("link", "", () => choose(), { id: "story-instead" });
  const leave = button("link", "Leave it with Claude", () => stopChoosing(instead), { id: "story-leave" });
  const node = el(
    "div",
    { className: "story" },
    ...[title, news, intro, detail, theirs, openChat, agreed, anchor, choices, boxed, failed, untold, sendRow],
    ...[answered, change, keep, instead, leave],
  );

  const typing = keepTyping(box, "story");
  [box.value = ""] = typing.kept();
  const choiceOf = (story) => {
    if (story.proposals.length === 1) return 1;
    if (picked.key === story.key) return picked.number;
    return story.picked ?? 0;
  };
  const choosingFrom = ({ key, step }) => choosingFor === key && (step === "agreed" || step === "sent");
  const forgetPick = () => (picked = { key: null, number: 0 });

  function choose() {
    choosingFor = shown.story.key;
    said = null;
    changed();
    (cards.querySelector("input:checked") ?? cards.querySelector("input") ?? box).focus();
  }

  function stopChoosing(back) {
    choosingFor = undefined;
    forgetPick();
    problem = "";
    changed();
    back.focus();
  }

  function expectAnswer(story, words, number) {
    if (!story.id) {
      sent = { words, before: story.agreed?.text };
      Object.assign(story, { step: "none", agreed: null });
    } else if (words) {
      Object.assign(story, { step: "sent", agreed: null, own_words: words, picked: number || null, read: false, problem: null });
    }
  }

  async function sendIt() {
    const { story } = shown;
    const { id, key } = story;
    const number = choiceOf(story);
    const again = !choosingFrom(story) && storyWaits(story) === "retry";
    const words = box.value.trim() || (again ? story.own_words : "");
    const opened = choosingFor;
    sending = true;
    problem = "";
    said = null;
    changed();
    const answer = { id, key, picked: number ? [number] : [], words: words || null, again };
    const { result, error, unreachable } = id
      ? await answerOf("/api/question/answer", inShownPlace(answer))
      : await answerOf("/api/story/change", inShownPlace({ words }));
    sending = false;
    if (error) {
      problem = error;
      offline = unreachable;
    } else {
      box.value = "";
      prefill = prefilledFor = null;
      typing.save();
      if (choosingFor === opened) {
        choosingFor = undefined;
        forgetPick();
      }
      said = { key, later: result.claude === "later", text: lineAfter(result, words) };
      expectAnswer(story, words, number);
    }
    changed();
    const focused = document.activeElement;
    if (error && focused === document.body) send.focus();
    if (!error && [document.body, send, box].includes(focused)) title.focus({ preventScroll: true });
    refreshNow();
  }

  box.oninput = () => {
    prefill = null;
    typing.save();
    problem = "";
    changed();
  };
  box.onkeydown = (event) => {
    if (event.key === "Enter" && (event.metaKey || event.ctrlKey) && !send.disabled) sendIt();
  };

  function card(key, { number, title: name, text }, isNow) {
    const radio = el("input", {
      type: "radio",
      name: "story",
      id: `story-pick-${key}-${number}`,
      value: number,
      onchange: () => {
        picked = { key, number };
        problem = "";
        changed();
      },
    });
    const words = [isNow && el("span", { className: "soft small" }, NOW), el("b", {}, name), el("span", { className: "soft" }, text)];
    return el("label", { className: "director", dir: "auto" }, radio, ...words);
  }

  function dropWordsOfAnEarlierStory(story) {
    if (!sent) return;
    if (story?.step === "none") {
      sent.before = undefined;
      return;
    }
    const answerBeforeSending = story?.step === "agreed" && !story.id && story.agreed.text === sent.before;
    if (answerBeforeSending) return;
    sent = null;
    said = null;
  }

  function announce({ key, step, proposals }) {
    if (key) {
      if (newestKey && key !== newestKey)
        write(news, proposals.length === 1 ? "Claude changed your story." : "Claude has new stories.");
      newestKey = key;
    }
    if (step !== "pick") write(news, "");
  }

  function prefillWords(retry, { key, own_words: theirs }) {
    if (retry && prefilledFor !== key && !box.value) {
      box.value = prefill = theirs;
      prefilledFor = key;
    } else if (!retry && prefill !== null) {
      if (box.value === prefill) box.value = "";
      prefill = prefilledFor = null;
    }
  }

  function offerOfTheMainButton() {
    if (!pressable || !sent || shown.story.step !== "none" || talkIsWorking()) return;
    const [, below] = wordsOfNone(shown, sent);
    sayUnder(intro, `${below} Or press ${pressable}, and Claude suggests a few stories first.`);
  }

  function forgetWordsOnceADraftIsAsked() {
    sent = null;
    said = null;
  }
  window.addEventListener("pmag:draft-asked", forgetWordsOnceADraftIsAsked);

  function render() {
    const { story } = shown;
    node.hidden = !story;
    if (!story) return;
    const focused = node.contains(document.activeElement) && document.activeElement;
    const { key, step, proposals } = story;
    const choosing = choosingFrom(story);
    const waits = choosing ? "" : storyWaits(story);
    const retry = waits === "retry";
    const unanswered = step === "none" && Boolean(sent) && !talkIsWorking();
    const choosable = (step === "pick" || choosing) && proposals.length > 0;
    const writable = step === "pick" || choosing || retry || unanswered;
    prefillWords(retry, story);
    const words = box.value.trim();
    const choice = choiceOf(story);
    const twin = twinOf(story);
    const otherWords = retry && words.split(/\s+/).join(" ") !== story.own_words;
    const unchanged = choosing && choice === twin;

    const [heading, below] = wordsOfStep(shown, choosing, waits, sent);
    sayUnder(title, heading);
    sayUnder(intro, below);
    announce(story);
    openChat.hidden = waits !== "chat" && !unanswered;
    openChat.className = unanswered ? "plain" : "go";
    sayUnder(detail, step === "pick" && story.detail ? `Claude: ${story.detail}` : "");
    const showsKeptWords = step === "pick" || (step === "sent" && (!retry || otherWords));
    const wrote = showsKeptWords ? story.own_words : step === "none" ? sent?.words : "";
    theirs.hidden = !wrote;
    write(theirWords, wrote ?? "");
    agreed.hidden = step !== "agreed" || (choosing && Boolean(twin));
    agreedNow.hidden = !choosing;
    sayUnder(agreedTitle, story.agreed?.title ?? "");
    write(agreedText, story.agreed?.text ?? "");

    choices.hidden = !choosable;
    choices.disabled = sending;
    const now = choosing ? twin : undefined;
    draw(cards, [key, proposals, now], () => proposals.map((each) => card(key, each, each.number === now)));
    for (const radio of cards.querySelectorAll("input")) radio.checked = Number(radio.value) === choice;

    boxed.hidden = !writable;
    write(label, retry && !otherWords ? "You wrote" : "Want something different?");
    box.readOnly = sending;
    const wish = choosable && proposals.length > 1 ? "the second one, but about the food" : "more about the food";
    box.placeholder = `Such as: ${wish}. Or: show me other stories.`;
    write(limit, box.value.length >= LIMIT_SAID_FROM ? "2,000 characters at most" : "");

    sendRow.hidden = !writable;
    const tellsAgain = retry && (!words || !otherWords);
    const action = tellsAgain ? "Tell Claude again" : words || !choosable ? "Send to Claude" : "Use this story";
    write(send, sending ? "One moment…" : action);
    send.disabled = sending || !(words || tellsAgain || (choosable && choice && !unchanged));
    hint.hidden = !send.disabled || sending || !choosable || proposals.length === 1;
    write(hint, `Pick ${unchanged ? "another" : "one"}, or write what you would like.`);
    if (hint.hidden) send.removeAttribute("aria-describedby");
    else send.setAttribute("aria-describedby", hint.id);

    sayUnder(failed, problem);
    const lost = notGot();
    sayUnder(untold, lost);
    const repeated = (step === "sent" && terminalListens()) || (step === "none" && sent);
    write(answered, said?.key === key && !lost && openChat.hidden && !repeated ? said.text : "");
    change.hidden = step !== "agreed" || choosing;
    keep.hidden = step !== "agreed" || !choosing;
    write(instead, proposals.length === 1 ? "Use Claude’s story instead" : "Pick one of the stories instead");
    instead.hidden = step !== "sent" || choosing || !proposals.length;
    leave.hidden = step !== "sent" || !choosing;
    keepFocusInside(focused);
  }

  function notGot() {
    const { story } = shown;
    const later = said?.key === story.key && said.later ? said.text : "";
    if (!choosingFrom(story) && storyWaits(story) === "retry")
      return later || "Your words are saved, but Claude stopped before reading them.";
    if (story.step !== "agreed" || !story.problem || later) return "";
    return pressable
      ? `Your story is saved, but Claude stopped before reading it. Press ${pressable} to carry on.`
      : `Your story is saved, but Claude didn’t get it: ${story.problem}`;
  }

  function keepFocusInside(before) {
    if (!before) return;
    const now = document.activeElement;
    if (now === document.body || (now === before && before.closest("[hidden]"))) title.focus({ preventScroll: true });
  }

  function whyStoryHolds({ story }) {
    if (!story) return "";
    const toPick = pickFirst(story.proposals.length);
    if (choosingFrom(story) && story.step === "sent") return toPick;
    if (choosingFrom(story) && box.value.trim()) return "Send or keep your story first";
    if (choosingFrom(story) && twinOf(story) && choiceOf(story) !== twinOf(story)) return "Use this story or keep yours first";
    const holds = {
      pick: toPick,
      claude: "Claude writes your story first",
      retry: "Tell Claude again first",
      chat: "Answer Claude in the chat first",
    };
    return holds[storyWaits(story)] ?? "";
  }

  function arrive({ story }) {
    if (!storyWaits(story)) return;
    title.focus({ preventScroll: true });
    node.scrollIntoView({ block: "start", behavior: prefersStillness() ? "auto" : "smooth" });
  }

  return {
    control: change,
    noteAfter: anchor,
    node,
    quiet: ({ story }) => story?.step !== "agreed" || choosingFrom(story),
    choosing: ({ story }) => Boolean(story) && choosingFrom(story),
    underway: ({ story }) => Boolean(sent) || Boolean(story?.wanted && talkIsWorking()),
    saysWhenToPress: ({ story }) => story?.step === "none" && !sent && !story.wanted && talkIsWorking(),
    whyStoryHolds,
    arrive,
    canPress(label) {
      pressable = label;
      if (!shown.story) return;
      sayUnder(untold, notGot());
      offerOfTheMainButton();
    },
    show(wishes) {
      shown = wishes;
      if (offline && wishes.story !== seen) {
        problem = "";
        offline = false;
      }
      if (wishes.story !== seen) dropWordsOfAnEarlierStory(wishes.story);
      seen = wishes.story;
      render();
    },
  };
}
