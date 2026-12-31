import { answerOf, button, draw, el, inShownPlace, keepTyping, prefersStillness, refreshNow, sayUnder, write } from "./common.js";
import { openTalk, talkIsWorking, terminalListens } from "./talk.js";

const LONGEST_STORY = 2000;
const LIMIT_SAID_FROM = 1900;
const NOW = "Your story now";

function lineAfter({ claude, why }, words) {
  if (claude === "later") return why;
  if (claude === "saved") return "";
  return words ? "Claude has your words." : "Claude has your story and carries on.";
}

function waitsFor({ step, read, problem }) {
  if (step !== "sent" || talkIsWorking() || terminalListens()) return "claude";
  if (read) return "chat";
  return problem ? "retry" : "claude";
}

function wordsOfPick({ proposals, own_words: theirs }, has_cut) {
  const one = proposals.length === 1;
  const wrote = `Claude ${one && theirs ? "changed it" : `wrote ${one ? "this" : "these"} for your clips`}.`;
  const then = has_cut
    ? `${one ? "Use it" : "Pick one"} for your next draft, or change it. Your draft stays.`
    : `${one ? "" : "Pick one, or change it. "}Your video is only made once you agree.`;
  return [one ? "Is this your story?" : "Pick your story", `${wrote} ${then}`];
}

function wordsOfNone({ begun, has_cut, next_draft }, asked) {
  const writing = talkIsWorking() || terminalListens();
  if (asked && !writing) return ["Claude answered in the chat", ""];
  if (asked) return ["Claude writes your version", terminalListens() ? "Claude has your words and is writing." : ""];
  if (writing && (begun || has_cut))
    return ["Claude is looking for stories in your clips", "You choose one before your video is made."];
  if (has_cut) return ["Your story", `Press Make draft ${next_draft}, and Claude suggests a few stories first. Your draft stays.`];
  return ["Your story", "Press Make my video, and Claude suggests a few stories from your clips. You choose before it is made."];
}

function wordsOfStep(wishes, choosing, asked) {
  const { story, has_cut } = wishes;
  if (story.step === "agreed") return ["Your story", ""];
  if (story.step === "pick") return wordsOfPick(story, has_cut);
  if (story.step === "none") return wordsOfNone(wishes, asked);
  if (choosing)
    return story.proposals.length === 1 ? ["Is this your story?", ""] : ["Pick your story", "Pick one, or change it."];
  const waits = waitsFor(story);
  if (waits === "chat") return ["Claude answered in the chat", ""];
  if (waits === "retry") return ["Claude hasn’t read your words yet", ""];
  const writes = terminalListens() ? "Claude has your words and is writing. " : "";
  return ["Claude writes your version", `${writes}You see it before your video is made.`];
}

const twinOf = ({ agreed, proposals }) =>
  proposals.find(({ title, text }) => title === agreed?.title && text === agreed.text)?.number;

export function storyPart({ changed }) {
  let shown = null;
  let seen;
  let picked = { key: null, number: 0 };
  let choosingFor;
  let prefill = null;
  let prefilledFor = null;
  let newestKey;
  let said = null;
  let problem = "";
  let offline = false;
  let sending = false;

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
  const hint = el("p", { id: "story-hint", className: "soft small" }, "Pick one, or write what you would like.");
  const sendRow = el("div", { className: "row story-send" }, send, hint);
  const answered = el("p", { className: "story-told", role: "status" });
  const change = button("link", "Change it", () => choose(), { id: "story-change" });
  const keep = button("link", "Keep the story I have", () => stopChoosing(change), { id: "story-keep" });
  const instead = button("link", "Pick one of the stories instead", () => choose(), { id: "story-instead" });
  const leave = button("link", "Leave it with Claude", () => stopChoosing(instead), { id: "story-leave" });
  const node = el(
    "div",
    { className: "story" },
    ...[title, news, intro, openChat, detail, theirs, agreed, anchor, choices, boxed, failed, untold, sendRow],
    ...[answered, change, keep, instead, leave],
  );

  const typing = keepTyping(box, "story");
  [box.value = ""] = typing.kept();
  const askedFor = { value: "" };
  const keptAsked = keepTyping(askedFor, "story-asked");
  let storyBeforeAsking;
  [askedFor.value = "", storyBeforeAsking] = keptAsked.kept();

  const choiceOf = (story) => {
    if (story.proposals.length === 1) return 1;
    if (picked.key === story.key) return picked.number;
    return twinOf(story) ?? story.picked ?? 0;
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
      askedFor.value = words;
      storyBeforeAsking = story.agreed.text;
      keptAsked.save(storyBeforeAsking);
      Object.assign(story, { step: "none", agreed: null });
    } else if (words) {
      Object.assign(story, { step: "sent", agreed: null, own_words: words, picked: number || null, read: false, problem: null });
    }
  }

  async function sendIt() {
    const { story } = shown;
    const { id, key } = story;
    const words = box.value.trim();
    const number = choiceOf(story);
    const again = !choosingFrom(story) && waitsFor(story) === "retry";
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

  function announce({ key, step, proposals }) {
    if (key) {
      if (newestKey && key !== newestKey)
        write(news, proposals.length === 1 ? "Claude changed your story." : "Claude has new stories.");
      newestKey = key;
    }
    if (step !== "pick") write(news, "");
  }

  function forgetAskedOnceAnswered({ id, agreed: now }) {
    if (!askedFor.value || !(id || (now && now.text !== storyBeforeAsking))) return;
    askedFor.value = "";
    keptAsked.save();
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

  function render() {
    const { story } = shown;
    node.hidden = !story;
    if (!story) return;
    const focused = node.contains(document.activeElement) && document.activeElement;
    const { key, step, proposals } = story;
    forgetAskedOnceAnswered(story);
    const choosing = choosingFrom(story);
    const waits = choosing ? "claude" : waitsFor(story);
    const retry = waits === "retry";
    const asked = step === "none" ? askedFor.value : "";
    const unwritten = asked && !talkIsWorking() && !terminalListens();
    const choosable = (step === "pick" || choosing) && proposals.length > 0;
    const writable = step === "pick" || choosing || retry;
    prefillWords(retry, story);
    const words = box.value.trim();
    const choice = choiceOf(story);
    const twin = twinOf(story);

    const [heading, below] = wordsOfStep(shown, choosing, asked);
    sayUnder(title, heading);
    sayUnder(intro, below);
    announce(story);
    openChat.hidden = !(waits === "chat" || unwritten);
    sayUnder(detail, step === "pick" ? (story.detail ?? "") : "");
    const wrote = step === "pick" || (step === "sent" && !retry) ? story.own_words : asked;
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
    write(label, retry ? "You wrote" : "Want something different?");
    box.readOnly = sending;
    const wish = choosable && proposals.length > 1 ? "the second one, but about the food" : "more about the food";
    box.placeholder = `Such as: ${wish}. Or: show me other stories.`;
    write(limit, box.value.length >= LIMIT_SAID_FROM ? "2,000 characters at most" : "");

    sendRow.hidden = !writable;
    const action = retry ? "Tell Claude again" : words || !choosable ? "Send to Claude" : "Use this story";
    write(send, sending ? "One moment…" : action);
    send.disabled = sending || !(words || (choosable && choice));
    hint.hidden = !send.disabled || sending || !choosable || proposals.length === 1;
    if (hint.hidden) send.removeAttribute("aria-describedby");
    else send.setAttribute("aria-describedby", hint.id);

    sayUnder(failed, problem);
    const later = said?.key === key && said.later ? said.text : "";
    let notGot = "";
    if (retry) notGot = later || "Your words are saved, but Claude stopped before reading them.";
    else if (step === "agreed" && story.problem && !later) notGot = `Your story is saved, but Claude didn’t get it: ${story.problem}`;
    sayUnder(untold, notGot);
    const repeated = (step === "sent" || asked) && terminalListens();
    write(answered, said?.key === key && !notGot && openChat.hidden && !repeated ? said.text : "");
    change.hidden = step !== "agreed" || choosing;
    keep.hidden = step !== "agreed" || !choosing;
    instead.hidden = step !== "sent" || choosing || !proposals.length;
    leave.hidden = step !== "sent" || !choosing;
    keepFocusInside(focused);
  }

  function keepFocusInside(before) {
    if (!before) return;
    const now = document.activeElement;
    if (now === document.body || (now === before && before.closest("[hidden]"))) title.focus({ preventScroll: true });
  }

  function whyStoryHolds({ story }) {
    if (!story) return "";
    if (story.step === "pick") return story.proposals.length === 1 ? "Agree on your story first" : "Pick a story first";
    if (story.step === "sent") {
      const holds = { retry: "Tell Claude again first", chat: "Answer Claude in the chat first" };
      return holds[waitsFor(story)] ?? "Claude writes your story first";
    }
    const unsent = choosingFrom(story) && (box.value.trim() || (twinOf(story) && choiceOf(story) !== twinOf(story)));
    return unsent ? "Send or keep your story first" : "";
  }

  function bringIntoView() {
    title.focus({ preventScroll: true });
    const { top, bottom } = title.getBoundingClientRect();
    if (top < 0 || bottom > innerHeight)
      node.scrollIntoView({ block: "start", behavior: prefersStillness() ? "auto" : "smooth" });
  }

  return {
    control: change,
    noteAfter: anchor,
    node,
    quiet: ({ story }) => story?.step !== "agreed",
    whyStoryHolds,
    bringIntoView,
    show(wishes) {
      shown = wishes;
      if (offline && wishes.story !== seen) {
        problem = "";
        offline = false;
      }
      seen = wishes.story;
      render();
    },
  };
}
