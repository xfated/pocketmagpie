import { button, el, icon, picture, prefersStillness, stillAt } from "./common.js";
import { player } from "./player.js";
import { tilesOf } from "./scene-tiles.js";
import { closeSheet, openSheet } from "./sheet.js";
import { fileOf, isPhoto, showStill } from "./still.js";

const SLIDER_STEP_SECONDS = 0.1;
const SAME_FOOTAGE_SECONDS = 0.4 * SLIDER_STEP_SECONDS;
const ROUNDED_AWAY_SECONDS = 0.01;
const HARDLY_CUT_OFF = 0.95;

export const isSameFootage = (one, other) => one.clip === other.clip && Math.abs(one.at - other.at) < SAME_FOOTAGE_SECONDS;
const isOver = (start, end) => (moment) => moment.start < end - ROUNDED_AWAY_SECONDS && moment.end > start + ROUNDED_AWAY_SECONDS;
const roundedDown = (seconds) => Math.floor(seconds * 1000) / 1000;

function loopingPreview(tallestShape) {
  const video = el("video", { hidden: true });
  const still = el("img", { alt: "", hidden: true });
  const node = button("swap-preview", "", () => (video.paused ? play() : video.pause()));
  node.append(video, still, icon("play"));
  node.style.setProperty("--ratio", tallestShape);
  const playing = player(video, { silent: true });
  let shown = null;
  let frame = 0;

  const play = () => video.play().catch(() => {});
  const showState = () => {
    node.classList.toggle("still", video.paused && !video.hidden);
    node.ariaLabel = video.paused ? "Play these seconds" : "Pause";
  };

  function stayInside() {
    if (video.paused || !node.isConnected) return;
    const { at, seconds } = shown;
    const isOutside = video.currentTime >= at + seconds || video.currentTime < at - SLIDER_STEP_SECONDS;
    if (isOutside && !video.seeking) video.currentTime = at;
    frame = requestAnimationFrame(stayInside);
  }

  video.addEventListener("play", () => {
    cancelAnimationFrame(frame);
    frame = requestAnimationFrame(stayInside);
    showState();
  });
  video.addEventListener("pause", showState);
  video.addEventListener("ended", () => {
    video.currentTime = shown.at;
    play();
  });

  return {
    node,
    pause: () => video.pause(),
    playUnlessStillIsPreferred: () => prefersStillness() || video.hidden || play(),
    show(clip, at, seconds) {
      const isOtherClip = shown?.clip !== clip;
      shown = { clip, at, seconds };
      const plays = !isPhoto(clip) && clip.proxy;
      video.hidden = !plays;
      still.hidden = plays;
      node.disabled = !plays;
      if (!plays) showStill(still, { ...clip, start: at, end: at + seconds, parts: [[at, at + seconds]] });
      else {
        if (isOtherClip) playing.load(`/video/${clip.id}`);
        playing.seek(at);
      }
      showState();
    },
  };
}

function momentSlider({ onSlide, onRest }) {
  const range = el("input", { type: "range", id: "swap-moment", step: SLIDER_STEP_SECONDS });
  const mark = el("i", { className: "swap-mark", ariaHidden: "true" });
  const node = el(
    "div",
    { className: "swap-moment" },
    el("label", { htmlFor: "swap-moment" }, "Slide to another moment"),
    el("div", {}, mark, range),
  );
  let before = null;
  let valueBefore = null;
  const roundedByTheSlider = (seconds) => {
    range.value = seconds;
    return range.value;
  };
  range.addEventListener("input", () => onSlide(range.value === valueBefore ? before : Number(range.value)));
  range.addEventListener("change", onRest);
  return {
    node,
    show(at, [earliest, latest], startBefore) {
      node.hidden = latest - earliest < SLIDER_STEP_SECONDS;
      range.min = earliest;
      range.max = latest;
      before = startBefore;
      valueBefore = before === null ? null : roundedByTheSlider(before);
      range.value = at;
      range.setAttribute("aria-valuetext", `From second ${at.toFixed(1)}`);
      mark.hidden = before === null;
      mark.style.setProperty("--at", ((before ?? earliest) - earliest) / (latest - earliest));
    },
  };
}

const secondsShown = (shot, { clip }) => (clip === shot.clip ? shot.footage_seconds : shot.seconds);

function firstAndLastStart(scene, shot) {
  if (isPhoto(scene)) return [0, 0];
  const isOwn = scene.clip === shot.clip;
  const latest = scene.end - secondsShown(shot, scene);
  return isOwn ? [Math.max(scene.start, shot.earliest), Math.min(latest, shot.latest)] : [scene.start, latest];
}

function startOfTheChosenPart(scene, shot) {
  const [first, last] = firstAndLastStart(scene, shot);
  return roundedDown(Math.max(first, Math.min(scene.parts[0]?.[0] ?? first, last)));
}

function sidesCutOff({ ratio, fillsWithThisClip, fillsWithOthers }, { shape }, isOwn) {
  const fills = isOwn ? fillsWithThisClip : fillsWithOthers;
  if (!fills || !ratio || Math.min(ratio / shape, shape / ratio) > HARDLY_CUT_OFF) return "";
  const video = ratio === 1 ? "square" : ratio < 1 ? "upright" : "wide";
  return `Your video is ${video}, so the ${ratio < shape ? "sides are" : "top and bottom are"} cut off.`;
}

function scenesToSwapIn({ shot, clips, shots }) {
  const isUsed = (scene) =>
    shots.some((each) => each.clip === scene.clip && isOver(scene.start, scene.end)({ start: each.in, end: each.in + each.footage_seconds }));
  const holdsTheShot = ({ clip, start, end }) => clip === shot.clip && start <= shot.in && shot.in < end;
  const fits = (scene) => {
    const [first, last] = firstAndLastStart(scene, shot);
    return first <= last;
  };
  return tilesOf(clips.filter(({ proxy, left_out }) => proxy && !left_out), new Set())
    .filter((scene) => !scene.dont_use && fits(scene) && !holdsTheShot(scene))
    .map((scene) => ({ ...scene, isUsed: isUsed(scene) }))
    .sort((one, other) => one.isUsed - other.isUsed);
}

function sceneTile({ still, label, badge, onPick }) {
  const node = button("swap-scene", "", onPick, { ariaLabel: label, title: label });
  node.append(still, badge ? el("b", {}, badge) : "");
  return node;
}

function sceneChoices({ shot, own, scenes, onPick }) {
  const asItWas = { clip: shot.clip, at: shot.in };
  const nowTile = sceneTile({
    still: picture(stillAt(own.id, shot.in)),
    label: `${own.name}, as it is now`,
    badge: "Now",
    onPick: () => onPick(asItWas),
  });
  const tiles = scenes.map((scene) => {
    const still = el("img", { alt: "", loading: "lazy" });
    showStill(still, scene);
    const node = sceneTile({
      still,
      label: scene.isUsed ? `${scene.name}, already in the video` : scene.name,
      badge: scene.isUsed && "Used",
      onPick: () => onPick({ clip: scene.clip, at: startOfTheChosenPart(scene, shot) }),
    });
    return { scene, node };
  });
  const nodesOf = (ticked) => tiles.filter(({ scene }) => scene.ticked === ticked).map(({ node }) => node);
  const group = (nodes) => el("div", { className: "swap-scenes" }, ...nodes);
  const unticked = nodesOf(false);
  const isUpright = scenes.filter(({ shape }) => shape < 1).length * 2 > scenes.length;
  const node = el(
    "section",
    { className: `swap-choices${isUpright ? " upright" : ""}` },
    el("h3", { id: "swap-choices" }, "Or use another scene"),
    group([nowTile, ...nodesOf(true)]),
    unticked.length > 0 &&
      el("details", { open: unticked.length === tiles.length }, el("summary", {}, "Scenes you didn’t tick"), group(unticked)),
  );
  node.setAttribute("aria-labelledby", "swap-choices");
  return {
    node,
    showPicked(chosen) {
      const isAsItWas = isSameFootage(chosen, asItWas);
      nowTile.ariaPressed = String(isAsItWas);
      for (const { scene, node: tile } of tiles) {
        const isInside = scene.clip === chosen.clip && scene.start <= chosen.at && chosen.at < scene.end;
        tile.ariaPressed = String(!isAsItWas && (isPhoto(scene) ? scene.clip === chosen.clip : isInside));
      }
    },
  };
}

export function openSwap({ shot, now, clips, shots, frame, onUse }) {
  const clipOf = (name) => clips.find(({ clip }) => clip === name);
  const own = clipOf(shot.clip);
  let chosen = now;

  const scenes = scenesToSwapIn({ shot, clips, shots });
  const preview = loopingPreview(Math.min(own.shape, ...scenes.map(({ shape }) => shape)));
  const slider = momentSlider({
    onSlide(at) {
      preview.pause();
      choose({ clip: chosen.clip, at });
    },
    onRest: preview.playUnlessStillIsPreferred,
  });
  const cutOff = el("p", { className: "soft small" });
  const taken = el("p", { className: "soft", role: "status" });
  const use = button("go", "", () => {
    onUse(chosen);
    closeSheet();
  });
  const choices = sceneChoices({
    shot,
    own,
    scenes,
    onPick(moment) {
      choose(moment);
      preview.playUnlessStillIsPreferred();
    },
  });

  function choose(moment) {
    chosen = moment;
    const clip = clipOf(chosen.clip);
    const isOwn = chosen.clip === shot.clip;
    const seconds = secondsShown(shot, chosen);
    const ends = isOwn ? [shot.earliest, shot.latest] : [0, isPhoto(clip) ? 0 : clip.scenes.at(-1).end - seconds];
    const isUnwanted = clip.scenes.filter((scene) => scene.dont_use).some(isOver(chosen.at, chosen.at + seconds));
    preview.show(clip, chosen.at, seconds);
    slider.show(chosen.at, ends, isOwn ? shot.in : null);
    choices.showPicked(chosen);
    cutOff.textContent = sidesCutOff(frame, clip, isOwn);
    taken.textContent = isUnwanted ? "You marked this Don’t use. Using it takes that back." : "";
    use.disabled = isSameFootage(chosen, now);
    use.textContent = use.disabled ? "Pick another moment or scene" : "Use this";
  }

  openSheet("swap", "Swap this clip", [shot, now], () => [
    el(
      "div",
      { className: "swap" },
      el("div", { className: "swap-look" }, preview.node, cutOff, slider.node, taken),
      choices.node,
      el("div", { className: "swap-use" }, use),
    ),
  ]);
  choose(now);
  preview.playUnlessStillIsPreferred();
}

export function openWords({ part, now, onUse }) {
  const box = el("textarea", { rows: 3, value: now.words, ariaLabel: "The words", autofocus: true });
  const use = el("button", { type: "submit", className: "go" }, "Use these words");
  const finish = (words) => {
    onUse({ words });
    closeSheet();
  };
  const showState = () => (use.disabled = !box.value.trim() || box.value.trim() === now.words.trim());
  box.addEventListener("input", showState);
  const form = el(
    "form",
    { className: "new-words" },
    box,
    part.parts.length > 1 && el("p", { className: "soft" }, "They change everywhere they stand in this video."),
    el("div", { className: "row" }, use, now.words && button("link", "Take the words out", () => finish(""))),
  );
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    if (!use.disabled) finish(box.value.trim());
  });
  openSheet("words", "Change the words", [part, now], () => [form]);
  showState();
}
