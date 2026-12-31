import { beforeAfter } from "./before-after.js";
import { answerOf, button, draw, el, icon } from "./common.js";

const LOOK = "look";
const ORDER = ["words", "overlays", "clips", "effects", LOOK, "sounds"];
const MIDDLE_OF_A_FRAME_IS_PAST_ITS_START = 0.001;
const LOADING = "loading";
const FAILED = "failed";

const placeOf = ({ part, group }) => ORDER.indexOf(part === LOOK ? LOOK : group);
const isGrade = ({ part }) => part.endsWith("/grade");
const isOn = ({ start, end }, at) => start <= at + MIDDLE_OF_A_FRAME_IS_PAST_ITS_START && at < end;
const partsOfTheLook = (layers, at) =>
  layers.filter((layer) => layer.in_look && isOn(layer, at)).sort((one, other) => isGrade(other) - isGrade(one));

function rowsAt(layers, at) {
  const isLookOneRow = partsOfTheLook(layers, at).length > 1;
  return layers
    .filter((layer) => (layer.part === LOOK ? isLookOneRow : isOn(layer, at) && !(isLookOneRow && layer.in_look)))
    .sort((one, other) => placeOf(one) - placeOf(other));
}

const shortLookName = ({ short: { name } }) => (/colour/i.test(name) ? "colours" : name.toLowerCase());
const wordsOfTheLook = (parts) => [...new Set(parts.map(shortLookName))].join(", ");

function inASentence(layer) {
  const { name } = layer.short;
  if (name.startsWith("“")) return name;
  const inside = name[0].toLowerCase() + name.slice(1);
  return inside.startsWith("this ") ? inside : `the ${inside}`;
}

export function layersPanel({ byHand, compared, sentenceOf, onLoad, onPick }) {
  const layersOf = new Map();
  const comparison = beforeAfter();
  const top = el("div", {});
  const list = el("div", {});
  const node = el("div", { className: "layers", hidden: true, tabIndex: -1 }, top, byHand.node, comparison.node, list);
  node.setAttribute("role", "group");
  node.setAttribute("aria-label", "What is in the video at this moment");
  let draft = "";
  let shown = null;

  const layers = () => {
    const found = layersOf.get(draft);
    return Array.isArray(found) ? found : [];
  };
  const layerOf = (wanted) => layers().find(({ part }) => part === wanted);
  const pickedLayer = () => layerOf(shown?.picked);

  async function load(name) {
    draft = name;
    if (layersOf.has(name) && layersOf.get(name) !== FAILED) return;
    layersOf.set(name, LOADING);
    const { result } = await answerOf(`/api/layers?${new URLSearchParams({ video: name })}`);
    layersOf.set(name, result?.layers ?? FAILED);
    if (name === draft) onLoad();
  }

  function retry() {
    node.focus({ preventScroll: true });
    load(draft);
    onLoad();
  }

  function choose(part) {
    onPick(part);
    document.getElementById(idOf(part))?.scrollIntoView({ block: "nearest" });
  }

  const idOf = (part) => `watch-part-${part}`;

  function partToGoBackTo() {
    const isPartOfTheLook = pickedLayer()?.in_look && partsOfTheLook(layers(), shown.at).length > 1;
    return isPartOfTheLook ? LOOK : null;
  }

  function goBack() {
    const left = shown.picked;
    const to = partToGoBackTo();
    choose(to);
    document.getElementById(idOf(to ?? left))?.focus({ preventScroll: true });
  }

  function marks(layer, inTheLook) {
    const parts = layer.part === LOOK ? [LOOK, ...inTheLook.map(({ part }) => part)] : [layer.part];
    const about = shown.notes.filter(({ part }) => parts.includes(part));
    return [
      about.some(({ loved }) => !loved) && el("small", {}, "noted"),
      about.some(({ loved }) => loved) && el("small", { className: "loved" }, icon("heart"), el("span", { className: "unseen" }, "you love this")),
    ];
  }

  function row(layer, inTheLook) {
    const words = layer.part === LOOK ? wordsOfTheLook(inTheLook) : (byHand.invitationTo(layer) ?? layer.short.words);
    const made = button("layer", "", () => choose(layer.part), { id: idOf(layer.part), ariaPressed: "false" });
    made.append(el("b", {}, layer.short.name), el("span", {}, words ?? ""), ...marks(layer, inTheLook).filter(Boolean));
    return made;
  }

  function pickedRow(layer) {
    const back = partToGoBackTo()
      ? el("span", { className: "back", ariaHidden: "true" }, "‹ Look")
      : el("span", { className: "back out", ariaHidden: "true" }, "×");
    const made = button("layer", "", goBack, { id: idOf(layer.part), ariaPressed: "true" });
    made.append(el("b", {}, layer.short.name), back);
    return made;
  }

  function drawProblem(failed) {
    comparison.hide();
    byHand.show(null);
    draw(top, failed, () => [
      el("p", { className: "soft", role: "status" }, failed ? "We can’t show what’s in this moment." : "Looking at what’s here…"),
      failed && button("link", "Try again", retry, { id: "watch-layers-again" }),
    ]);
    draw(list, [], () => []);
  }

  function drawLayers() {
    const inTheLook = partsOfTheLook(layers(), shown.at);
    const rows = rowsAt(layers(), shown.at);
    const layer = pickedLayer();
    const others = !layer ? rows : layer.part === LOOK ? inTheLook : [];
    const did = layer && layer.part !== LOOK && (layer.did ?? sentenceOf(layer) ?? layer.short.words);
    const focused = node.contains(document.activeElement) && document.activeElement.id;
    draw(top, [layer, did, inTheLook.length], () => (layer ? [pickedRow(layer), did && el("p", {}, did)] : []));
    draw(list, [others, others.map(byHand.invitationTo), inTheLook, shown.notes], () => others.map((each) => row(each, inTheLook)));
    byHand.show(layer ?? null);
    if (focused && !node.contains(document.activeElement)) document.getElementById(focused)?.focus({ preventScroll: true });
    if (layer?.part === LOOK || layer?.in_look) comparison.show(compared());
    else comparison.hide();
  }

  return {
    node,
    load,
    show(at, notes, picked) {
      shown = { at, notes, picked };
      node.hidden = false;
      const found = layersOf.get(draft);
      if (Array.isArray(found)) drawLayers();
      else drawProblem(found === FAILED);
    },
    hide() {
      node.hidden = true;
      comparison.hide();
    },
    goBack,
    isOn: (part, at) => [...rowsAt(layers(), at), ...partsOfTheLook(layers(), at)].some((layer) => layer.part === part),
    nameOf: (part) => layerOf(part)?.short.name,
    question: () => byHand.questionAbout(pickedLayer()),
    called(part) {
      const layer = layerOf(part);
      return layer ? inASentence(layer) : null;
    },
    hint() {
      const layer = pickedLayer();
      if (node.hidden || !layers().length) return "";
      if (!layer) return "Tap what you mean, or just write.";
      return layer.part === LOOK ? "Tap one part, or write about all of it." : "";
    },
  };
}
