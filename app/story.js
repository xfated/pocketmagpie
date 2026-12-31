import { answerOf, button, draw, el, inShownPlace, keepTyping, refreshNow } from "./common.js";
import { openTalk, talkIsWorking } from "./talk.js";

const LONGEST_STORY = 2000;
const LIMIT_SAID_FROM = 1900;
const ONLY_ONCE_YOU_AGREE = "Your video is only made once you agree.";
const DRAFT_STAYS = "Your draft stays. Pick a story for a new one.";
const HOLDS = { pick: "Pick a story first", sent: "Claude writes your story first" };

export const storyHolds = ({ story }) => HOLDS[story?.step] ?? "";

function fill(node, text) {
  node.hidden = !text;
  if (node.textContent !== text) node.textContent = text;
}

function lineAfter({ claude, why }, words) {
  if (claude === "later") return why;
  if (claude === "saved") return "";
  return words ? "Claude has your words." : "Claude has your story and carries on.";
}

function wordsOfStep({ step, proposals, own_words: theirs }, { begun, has_cut, next_draft }) {
  const tail = has_cut ? DRAFT_STAYS : ONLY_ONCE_YOU_AGREE;
  const one = proposals.length === 1;
  if (step === "agreed") return ["Your story", ""];
  if (step === "sent") return ["Claude writes your version", "You see it before your video is made."];
  if (step === "pick" && one)
    return ["Is this your story?", `Claude ${theirs ? "changed it" : "wrote this for your clips"}. ${tail}`];
  if (step === "pick") return ["Pick your story", `Claude wrote these for your clips. Pick one, or change it. ${tail}`];
  if (talkIsWorking() && (begun || has_cut))
    return ["Claude is looking for stories in your clips", "You choose one before your video is made."];
  if (has_cut) return ["Your story", `Press Make draft ${next_draft}, and Claude suggests some first. Your draft stays.`];
  return ["Your story", "Press Make my video, and Claude suggests some from your clips. You choose before it is made."];
}

export function storyPart() {
  let shown = null;
  let picked = { key: null, number: 0 };
  let choosingFor;
  let prefill = null;
  let prefilledFor = null;
  let newestKey;
  let said = null;
  let problem = "";
  let sending = false;

  const title = el("h2", { id: "story-title", className: "wish-title", tabIndex: -1 });
  const intro = el("p", { className: "soft" });
  const news = el("p", { role: "status" });
  const detail = el("p", { className: "story-detail", dir: "auto" });
  const theirWords = el("blockquote", { dir: "auto" });
  const theirs = el("figure", { className: "you-wrote" }, el("figcaption", { className: "soft" }, "You wrote"), theirWords);
  const agreedTitle = el("b");
  const agreedText = el("p");
  const agreed = el("div", { className: "story-agreed", dir: "auto" }, agreedTitle, agreedText);
  const anchor = el("span", { hidden: true });
  const cards = el("div", { className: "director-cards" });
  const choices = el("fieldset", { className: "story-choices" }, cards);
  choices.setAttribute("aria-labelledby", title.id);
  const box = el("textarea", { id: "story-words", rows: 2, maxLength: LONGEST_STORY, dir: "auto" });
  box.setAttribute("aria-describedby", "story-limit");
  const limit = el("p", { id: "story-limit", className: "soft small", role: "status" });
  const boxed = el("div", { className: "story-box" }, el("label", { htmlFor: box.id }, "Want something different?"), box, limit);
  const failed = el("p", { className: "warning small", role: "alert" });
  const untold = el("p", { className: "warning small" });
  const send = button("go", "", () => sendIt(), { id: "story-send" });
  const hint = el("p", { id: "story-hint", className: "soft small" }, "Pick one, or write what you would like.");
  const sendRow = el("div", { className: "row" }, send, hint);
  const answered = el("p", { className: "story-told", role: "status" });
  const change = button("link", "Change it", () => choose(), { id: "story-change" });
  const keep = button("link", "Keep this story", () => stopChoosing(), { id: "story-keep" });
  const instead = button("link", "Pick one of the stories instead", () => choose(), { id: "story-instead" });
  const inChat = el("p", { className: "soft" }, "Claude answered in the chat.");
  const openChat = button("link", "Open the chat", () => openTalk(), { id: "story-chat" });
  const node = el(
    "div",
    { className: "story" },
    ...[title, intro, news, detail, theirs, agreed, anchor, choices, boxed, failed, untold, sendRow, answered],
    ...[change, keep, instead, inChat, openChat],
  );

  const typing = keepTyping(box, "story");
  [box.value = ""] = typing.kept();

  const choiceOf = ({ key, proposals }) => (proposals.length === 1 ? 1 : picked.key === key ? picked.number : 0);
  const choosingFrom = ({ key, step }) => choosingFor === key && (step === "agreed" || step === "sent");

  function choose() {
    choosingFor = shown.story.key;
    said = null;
    render();
    (cards.querySelector("input:checked") ?? cards.querySelector("input") ?? box).focus();
  }

  function stopChoosing() {
    choosingFor = undefined;
    problem = "";
    render();
    change.focus();
  }

  async function sendIt() {
    const { id, key } = shown.story;
    const words = box.value.trim();
    const number = choiceOf(shown.story);
    const again = !untold.hidden;
    sending = true;
    problem = "";
    said = null;
    render();
    const answer = { id, key, picked: number ? [number] : [], words: words || null, again };
    const { result, error } = id
      ? await answerOf("/api/question/answer", inShownPlace(answer))
      : await answerOf("/api/story/change", inShownPlace({ words }));
    sending = false;
    if (error) problem = error;
    else {
      box.value = "";
      prefill = null;
      typing.save();
      choosingFor = undefined;
      said = { key, text: lineAfter(result, words) };
    }
    render();
    if (!error) title.focus({ preventScroll: true });
    refreshNow();
  }

  box.oninput = () => {
    prefill = null;
    typing.save();
    problem = "";
    render();
  };
  box.onkeydown = (event) => {
    if (event.key === "Enter" && (event.metaKey || event.ctrlKey) && !send.disabled) sendIt();
  };

  function card(key, { number, title: name, text }) {
    const radio = el("input", {
      type: "radio",
      name: "story",
      id: `story-pick-${number}`,
      value: number,
      onchange: () => {
        picked = { key, number };
        problem = "";
        render();
      },
    });
    const words = [el("b", {}, name), el("span", { className: "soft" }, text)];
    return el("label", { className: "director", dir: "auto" }, radio, ...words);
  }

  function announce({ key, step }) {
    if (newestKey !== undefined && key && key !== newestKey) news.textContent = "Claude has new stories.";
    if (step !== "pick") news.textContent = "";
    newestKey = key;
    news.hidden = !news.textContent;
  }

  function render() {
    const story = shown.story;
    node.hidden = !story;
    if (!story) return;
    const { key, step, proposals } = story;
    const choosing = choosingFrom(story);
    const stuck = step === "sent" && !choosing && !talkIsWorking();
    const retry = stuck && Boolean(story.problem);
    const choosable = (step === "pick" || choosing) && proposals.length > 0;
    const writable = step === "pick" || choosing || retry;
    if (retry && prefilledFor !== key && !box.value) {
      box.value = prefill = story.own_words;
      prefilledFor = key;
    } else if (!retry && prefill !== null) {
      if (box.value === prefill) box.value = "";
      prefill = prefilledFor = null;
    }
    const words = box.value.trim();
    const choice = choiceOf(story);

    node.dataset.step = step;
    const [heading, below] = wordsOfStep(story, shown);
    fill(title, heading);
    fill(intro, below);
    announce(story);
    fill(detail, step === "pick" ? (story.detail ?? "") : "");
    theirs.hidden = step !== "sent" || retry;
    fill(theirWords, story.own_words ?? "");
    agreed.hidden = step !== "agreed";
    fill(agreedTitle, story.agreed?.title ?? "");
    fill(agreedText, story.agreed?.text ?? "");

    choices.hidden = !choosable;
    choices.disabled = sending;
    draw(cards, [key, proposals], () => proposals.map((proposal) => card(key, proposal)));
    for (const radio of cards.querySelectorAll("input")) radio.checked = Number(radio.value) === choice;

    boxed.hidden = !writable;
    box.readOnly = sending;
    const wish = proposals.length === 1 ? "more about the food" : "the second one, but about the food";
    box.placeholder = `Such as: ${wish}. Or: show me other stories.`;
    fill(limit, box.value.length >= LIMIT_SAID_FROM ? "2,000 characters at most" : "");

    sendRow.hidden = !writable;
    const label = retry ? "Tell Claude again" : words || !choosable ? "Send to Claude" : "Use this story";
    send.textContent = sending ? "One moment…" : label;
    send.disabled = sending || !(words || (choosable && !retry && choice));
    hint.hidden = !send.disabled || sending || !choosable || proposals.length === 1;
    if (hint.hidden) send.removeAttribute("aria-describedby");
    else send.setAttribute("aria-describedby", hint.id);

    fill(failed, problem);
    const fromChat = stuck && !story.problem && story.read;
    fill(untold, retry ? `Your words are saved, but Claude didn’t get them: ${story.problem}` : "");
    fill(answered, said?.key === key && !retry && !fromChat ? said.text : "");
    change.hidden = step !== "agreed" || choosing;
    keep.hidden = step !== "agreed" || !choosing;
    instead.hidden = step !== "sent" || choosing || !proposals.length;
    inChat.hidden = openChat.hidden = !fromChat;
  }

  return {
    control: change,
    noteAfter: anchor,
    node,
    quiet: ({ story }) => story?.step !== "agreed",
    show(wishes) {
      shown = wishes;
      render();
    },
  };
}
