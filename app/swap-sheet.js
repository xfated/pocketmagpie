import { button, el, icon, prefersStillness, stillAt } from "./common.js";
import { player } from "./player.js";
import { tilesOf } from "./scene-tiles.js";
import { closeSheet, openSheet } from "./sheet.js";
import { fileOf, isPhoto, showStill } from "./still.js";

const SLIDER_STEP_SECONDS = 0.1;
const ROUNDED_AWAY_SECONDS = 0.01;

const isSame = (one, other) => one.clip === other.clip && Math.abs(one.at - other.at) < ROUNDED_AWAY_SECONDS;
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
  const range = el("input", { type: "range", id: "swap-moment", min: 0, step: SLIDER_STEP_SECONDS });
  const mark = el("i", { className: "swap-mark", ariaHidden: "true" });
  const node = el(
    "div",
    { className: "swap-moment" },
    el("label", { htmlFor: "swap-moment" }, "Slide to another moment"),
    el("div", {}, mark, range),
  );
  range.addEventListener("input", () => onSlide(Number(range.value)));
  range.addEventListener("change", onRest);
  return {
    node,
    show(at, latest, before) {
      node.hidden = latest < SLIDER_STEP_SECONDS;
      range.max = latest;
      range.value = at;
      range.setAttribute("aria-valuetext", `From second ${at.toFixed(1)}`);
      mark.hidden = before === null;
      mark.style.setProperty("--at", (before ?? 0) / latest);
    },
  };
}

const secondsShown = (shot, { clip }) => (clip === shot.clip ? shot.footage_seconds : shot.seconds);

function startIn(scene, seconds) {
  if (isPhoto(scene)) return 0;
  const chosen = scene.parts[0]?.[0] ?? scene.start;
  return roundedDown(Math.max(scene.start, Math.min(chosen, scene.end - seconds)));
}

function scenesToSwapIn({ shot, clips, shots }) {
  const isUsed = (scene) =>
    shots.some((each) => each.clip === scene.clip && isOver(scene.start, scene.end)({ start: each.in, end: each.in + each.footage_seconds }));
  const holdsTheShot = ({ clip, start, end }) => clip === shot.clip && start <= shot.in && shot.in < end;
  const fits = (scene) => isPhoto(scene) || scene.end - scene.start >= secondsShown(shot, scene);
  return tilesOf(clips.filter(({ proxy, left_out }) => proxy && !left_out), new Set())
    .filter((scene) => !scene.dont_use && fits(scene) && !holdsTheShot(scene))
    .map((scene) => ({ ...scene, isUsed: isUsed(scene) }))
    .sort((one, other) => one.isUsed - other.isUsed);
}

function sceneTile({ picture, label, badge, onPick }) {
  const node = button("swap-scene", "", onPick, { ariaLabel: label, title: label });
  node.append(picture, badge ? el("b", {}, badge) : "");
  return node;
}

function sceneChoices({ shot, own, scenes, onPick }) {
  const asItWas = { clip: shot.clip, at: shot.in };
  const nowTile = sceneTile({
    picture: el("img", { alt: "", src: stillAt(own.id, shot.in) }),
    label: `${own.name}, as it is now`,
    badge: "Now",
    onPick: () => onPick(asItWas),
  });
  const tiles = scenes.map((scene) => {
    const picture = el("img", { alt: "", loading: "lazy" });
    showStill(picture, scene);
    const node = sceneTile({
      picture,
      label: scene.isUsed ? `${scene.name}, already in the video` : scene.name,
      badge: scene.isUsed && "Used",
      onPick: () => onPick({ clip: scene.clip, at: startIn(scene, secondsShown(shot, scene)) }),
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
      const isAsItWas = isSame(chosen, asItWas);
      nowTile.ariaPressed = String(isAsItWas);
      for (const { scene, node: tile } of tiles) {
        const isInside = scene.clip === chosen.clip && scene.start <= chosen.at && chosen.at < scene.end;
        tile.ariaPressed = String(!isAsItWas && (isPhoto(scene) ? scene.clip === chosen.clip : isInside));
      }
    },
  };
}

export function openSwap({ shot, now, clips, shots, onUse }) {
  const asItWas = { clip: shot.clip, at: shot.in };
  const clipOf = (name) => clips.find(({ clip }) => clip === name);
  const own = clipOf(shot.clip);
  let chosen = now;

  const scenes = scenesToSwapIn({ shot, clips, shots });
  const preview = loopingPreview(Math.min(own.shape, ...scenes.map(({ shape }) => shape)));
  const slider = momentSlider({
    onSlide(at) {
      preview.pause();
      const slid = { clip: chosen.clip, at };
      const isBack = slid.clip === shot.clip && Math.abs(at - shot.in) < SLIDER_STEP_SECONDS;
      choose(isBack ? asItWas : slid);
    },
    onRest: preview.playUnlessStillIsPreferred,
  });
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
    const latest = isPhoto(clip) ? 0 : clip.scenes.at(-1).end - seconds;
    const isUnwanted = clip.scenes.filter((scene) => scene.dont_use).some(isOver(chosen.at, chosen.at + seconds));
    preview.show(clip, chosen.at, seconds);
    slider.show(chosen.at, latest, isOwn ? shot.in : null);
    choices.showPicked(chosen);
    taken.textContent = isUnwanted ? "You marked this Don’t use. Using it takes that back." : "";
    use.disabled = isSame(chosen, now);
    use.textContent = use.disabled ? "Pick another moment or scene" : "Use this";
  }

  openSheet("swap", "Swap this shot", [shot, now], () => [
    el(
      "div",
      { className: "swap" },
      el("div", { className: "swap-look" }, preview.node, slider.node, taken),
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
    el("div", { className: "row" }, use, now.words && button("link", "Show no words", () => finish(""))),
  );
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    if (!use.disabled) finish(box.value.trim());
  });
  openSheet("words", "Change the words", [part, now], () => [form]);
  showState();
}
