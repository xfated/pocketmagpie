/* Chrome holds graphics memory for each 3D layer, for the frame on screen and the next one at
   once, and past its limit drew frames with sides missing or with nothing. With
   --force-gpu-mem-available-mb=1024, which HyperFrames sets higher on a Mac with over 8 GB,
   2160 by 3840 videos stayed whole with 80 layers of this many pixels in all, and 1080 by
   1920 ones with 160. The number of layers told more than their pixels. */
const MOST_LAYERS = Math.min(160, Math.round(160 * Math.sqrt(1080 * 1920 / (W * H))));
const MOST_LAYER_PIXELS = 30e6;
const MOST_PIECE_PIXELS = 2 * W * H;
const SMALLEST_SHARE = 0.1;
const SIDE_SHADE = 0.7;
const DARK_LEVEL = 64;
const DARK_LIFT = 0.35;
const viewer = S.perspective * H;
const thickness = S.depth * fontSize;
const LAYER_STEP = Math.max(W, H) / 1920;

const stage = where.parentNode.appendChild(document.createElement("div"));

/* A filter or an opacity below 1 flattens what is inside it, so the shadow, the fade and the
   blur go on a box that holds a whole 3D scene, and never inside one. */
const shadowFilter = S.shadow > 0
  ? `drop-shadow(${S.shadow_x * H}px ${S.shadow_y * H}px ${S.shadow_blur * H / 2}px ${withAlpha(S.shadow_colour, S.shadow)})`
  : "";
where.style.filter = "none";
text.style.textShadow = "none";

function sceneIn(frameBeingDrawn, filters, opacity) {
  const scene = frameBeingDrawn.appendChild(document.createElement("div"));
  Object.assign(scene.style, {
    position: "absolute", left: 0, top: 0, width: W + "px", height: H + "px",
    perspective: viewer + "px", opacity, filter: filters.filter(Boolean).join(" ") || "none",
  });
  return scene;
}

function tiltedLikeTheText(frame) {
  const tiltX = perFrame(S.tilt_x, frame);
  const tiltY = perFrame(S.tilt_y, frame);
  return `${where.style.transform} rotateX(${tiltX}deg) rotateY(${tiltY}deg)`;
}

function sideColour(frame) {
  if (S.depth_colour) { return S.depth_colour; }
  const face = S.fill ? perFrame(S.colour, frame) : S.outline_colour;
  const levels = withAlpha(face, 1).match(/\d+/g).slice(0, 3).map(Number);
  const dark = Math.max(...levels) < DARK_LEVEL;
  const shaded = levels.map((level) =>
    Math.round(dark ? level + (255 - level) * DARK_LIFT : level * SIDE_SHADE));
  return `rgb(${shaded.join(", ")})`;
}

function paintAsSide(words, colour) {
  words.style.color = colour;
  words.style.webkitTextStrokeColor = colour;
  if (S.fill) { words.style.webkitTextFillColor = colour; }
  if (gradient) {
    for (const box of [words, ...words.querySelectorAll("*")]) { box.style.backgroundImage = "none"; }
  }
}

function pieceTilt({ followed, gone }) {
  const coming = 1 - followed;
  return {
    x: coming * S.from_tilt_x + gone * S.to_tilt_x,
    y: coming * S.from_tilt_y + gone * S.to_tilt_y,
    scale: Math.max(0, 1 + coming * (S.from_scale - 1) + gone * (S.to_scale - 1)),
  };
}

/* Chrome flattens 3D at an inline box, such as a run of words of one direction, so each
   piece leaves its line and is placed where the flat layout put it. */
function measureAtRest() {
  const holders = pieces.map((piece) => piece.classList.contains("inner") ? piece.parentElement : piece);
  const moved = [where, ...pieces, ...holders];
  const transforms = moved.map((box) => box.style.transform);
  moved.forEach((box) => { box.style.transform = "none"; });
  const whole = where.getBoundingClientRect();
  const boxes = holders.map((holder) => holder.getBoundingClientRect());
  const insets = pieces.map((piece, n) => {
    const own = piece.getBoundingClientRect();
    return { insetLeft: own.left - boxes[n].left, insetTop: own.top - boxes[n].top };
  });
  moved.forEach((box, at) => { box.style.transform = transforms[at]; });
  return {
    width: whole.width,
    height: whole.height,
    pieces: boxes.map((box, n) => ({
      holder: holders[n], ...insets[n], left: box.left - whole.left, top: box.top - whole.top,
      width: box.width, height: box.height, direction: getComputedStyle(pieces[n]).direction,
    })),
  };
}

function lifted(n, at) {
  const piece = pieces[n].cloneNode(true);
  let box = piece;
  if (at.holder !== pieces[n]) {
    box = at.holder.cloneNode(false);
    box.appendChild(piece);
    box.style.transformStyle = "preserve-3d";
  }
  Object.assign(box.style, {
    position: "absolute", margin: 0, left: at.left + "px", top: at.top + "px",
    width: at.width + "px", height: at.height + "px",
  });
  piece.style.direction = at.direction;
  const place = at.holder === pieces[n] ? { ...at, insetLeft: at.left, insetTop: at.top } : at;
  return { box, piece, place };
}

function textHolding(copy) {
  if (S.piece === "all") { return copy; }
  const holder = copy.appendChild(text.cloneNode(false));
  Object.assign(holder.style, {
    position: "absolute", left: 0, top: 0, width: "100%", height: "100%",
    transformStyle: "preserve-3d",
  });
  return holder;
}

/* A side shows as wide as the thickness times this slant, so only as many layers are drawn as
   keep neighbours one pixel of a 1080 by 1920 video apart on the screen. */
function layersFor(frame, states, members, layout) {
  if (!thickness) { return 0; }
  const sine = (degrees) => Math.abs(Math.sin(toRadians(degrees)));
  const pieceSlant = Math.max(...[...members].map((n) => {
    const { x, y } = pieceTilt(states[n]);
    return sine(x) + sine(y);
  }));
  const fromMiddle = Math.hypot(perFrame(S.x, frame) * W - W / 2, perFrame(S.y, frame) * H - H / 2);
  const offAxis = (fromMiddle + Math.hypot(layout.width, layout.height) / 2) / viewer;
  const slant = sine(perFrame(S.tilt_x, frame)) + sine(perFrame(S.tilt_y, frame)) + pieceSlant + offAxis;
  const largest = Math.max(...[...members].map((n) => pieceTilt(states[n]).scale));
  const needed = Math.ceil(thickness * largest * Math.min(slant, 1) / LAYER_STEP);
  return Math.min(Math.max(needed, 1), MOST_LAYERS);
}

/* Under perspective Chrome rasterises a layer at its own size, whatever its transforms do to
   it, and holds memory for all of that size. So the layer's box itself is made smaller or
   larger, with the words scaled inside it, and the box is scaled back. A background clipped to
   the text goes along, as it may miss text in a transformed child. */
function drawAtResolution(piece, at, transform, resolution) {
  const inside = document.createElement("div");
  inside.append(...piece.childNodes);
  Object.assign(inside.style, {
    position: "absolute", left: 0, top: 0, width: at.width + "px", height: at.height + "px",
    transformOrigin: "0 0", transform: `scale(${resolution})`,
  });
  for (const name of ["clipPath", "backgroundImage", "backgroundClip"]) {
    inside.style[name] = piece.style[name];
    piece.style[name] = "";
  }
  piece.appendChild(inside);
  const middle = `${at.width / 2}px, ${at.height / 2}px`;
  Object.assign(piece.style, {
    position: "absolute", left: at.insetLeft + "px", top: at.insetTop + "px",
    width: at.width * resolution + "px", height: at.height * resolution + "px",
    transformOrigin: "0 0",
    transform: `translate(${middle}) ${transform} translate(-${at.width / 2}px, -${at.height / 2}px) scale3d(${1 / resolution}, ${1 / resolution}, 1)`,
  });
}

function addLayer(scene, frame, states, members, layout, behind, side, resolutionOf) {
  const copy = scene.appendChild(document.createElement("div"));
  Object.assign(copy.style, {
    position: "absolute", left: where.style.left, top: where.style.top,
    width: layout.width + "px", height: layout.height + "px",
    transform: tiltedLikeTheText(frame), transformStyle: "preserve-3d",
  });
  const words = textHolding(copy);
  const drawn = [];
  for (const n of members) {
    const { box, piece, place } = lifted(n, layout.pieces[n]);
    words.appendChild(box);
    const { x, y, scale } = pieceTilt(states[n]);
    piece.style.opacity = 1;
    piece.style.filter = "none";
    const flat = pieces[n].style.transform.replace(/scale\([^)]*\)/, `scale3d(${scale}, ${scale}, ${scale})`);
    piece.style.transform = `${flat} rotateX(${x}deg) rotateY(${y}deg) translateZ(${-behind}px)`;
    drawn.push({ n, piece, place, transform: piece.style.transform });
  }
  if (side) { paintAsSide(copy.querySelector("#text"), sideColour(frame)); }
  for (const { n, piece, place, transform } of drawn) {
    const resolution = resolutionOf(n);
    if (resolution !== 1) { drawAtResolution(piece, place, transform, resolution); }
  }
}

function resolutions(looks, states, layout) {
  const enlarged = (n) => Math.max(1, pieceTilt(states[n]).scale);
  const held = (n, resolution) => {
    const { width, height } = layout.pieces[n];
    return Math.min(width * height * resolution ** 2, MOST_PIECE_PIXELS);
  };
  const drawn = looks.flatMap(({ members, count }) => [...members].map((n) => ({ n, count })));
  const forEnds = (share) => drawn.reduce((sum, { n, count }) =>
    sum + held(n, Math.max(1, enlarged(n) * share)) * (count ? 2 : 1), 0);
  const end = (share) => (n) => Math.max(1, enlarged(n) * share);
  const endShare = largestShare((share) => forEnds(share) <= MOST_LAYER_PIXELS / 2);
  const sideBudget = MOST_LAYER_PIXELS - forEnds(endShare);
  const sideShare = largestShare((share) => drawn.reduce((sum, { n, count }) =>
    sum + held(n, end(endShare)(n) * share) * Math.max(count - 1, 0), 0) <= sideBudget);
  return { end: end(endShare), side: (n) => end(endShare)(n) * sideShare };
}

function largestShare(fits) {
  let share = 1;
  while (share > SMALLEST_SHARE && !fits(share)) { share *= 0.9; }
  return share;
}

/* A scene is blurred whole, in the axes of the screen, and pieces that move alike share one. */
function sweptScene(movement) {
  if (!movement) { return ""; }
  const moved = onScreen(movement);
  if (Math.hypot(...moved) < LEAST_BLURRED_MOVEMENT) { return ""; }
  const deviations = moved.map((way) => Math.round(deviationOf(way) * 4) / 4);
  const wholeFrame = { left: 0, right: W, height: H };
  return blurFilter(`scene-motion-${deviations.join("-").replaceAll(".", "_")}`, deviations, wholeFrame);
}

function piecesByLook() {
  const looks = new Map();
  pieces.forEach((piece, n) => {
    const opacity = +piece.style.opacity;
    if (opacity === 0 || piece.classList.contains("gone")) { return; }
    const blur = [softs[n], sweptScene(movements[n])].filter(Boolean).join(" ");
    const key = `${opacity} ${blur}`;
    if (!looks.has(key)) { looks.set(key, { opacity, blur, members: new Set() }); }
    looks.get(key).members.add(n);
  });
  return [...looks.values()];
}

function addPlates(drawing, frame) {
  if (!plateLayer) { return; }
  const copy = sceneIn(drawing, [], 1).appendChild(plateLayer.cloneNode(true));
  copy.style.visibility = "visible";
  copy.style.transform = `${tiltedLikeTheText(frame)} translateZ(${-thickness}px)`;
}

/* Chrome holds the tiles of a layer it replaces until the new one is drawn, but keeps them
   for a layer that only moves, so what is on screen is changed in place. */
function changeInPlace(shown, wanted) {
  if (shown.nodeName !== wanted.nodeName) {
    shown.replaceWith(wanted);
  } else if (shown.nodeType === Node.TEXT_NODE) {
    if (shown.data !== wanted.data) { shown.data = wanted.data; }
  } else {
    for (const name of new Set([...shown.getAttributeNames(), ...wanted.getAttributeNames()])) {
      const value = wanted.getAttribute(name);
      if (value === null) { shown.removeAttribute(name); }
      else if (value !== shown.getAttribute(name)) { shown.setAttribute(name, value); }
    }
    changeChildrenInPlace(shown, wanted);
  }
}

/* Matched from the end, where the face of a solid is, so that it stays as layers come and go. */
function changeChildrenInPlace(shown, wanted) {
  const old = [...shown.childNodes];
  const next = [...wanted.childNodes];
  old.splice(0, Math.max(old.length - next.length, 0)).forEach((child) => child.remove());
  shown.prepend(...next.splice(0, next.length - old.length));
  old.forEach((child, n) => changeInPlace(child, next[n]));
}

function drawTilted(seconds) {
  const time = heldTime(seconds);
  const frame = frameOf(time);
  const states = pieces.map((_, n) => stateOf(n, time));
  where.style.visibility = "hidden";
  if (plateLayer) { plateLayer.style.visibility = "hidden"; }
  const drawing = document.createElement("div");
  addPlates(drawing, frame);
  const layout = measureAtRest();
  const looks = piecesByLook().map((look) =>
    ({ ...look, count: layersFor(frame, states, look.members, layout) }));
  const resolution = resolutions(looks, states, layout);
  for (const { opacity, blur, members, count } of looks) {
    const scene = sceneIn(drawing, [blur, shadowFilter], opacity);
    for (let layer = count; layer >= 0; layer--) {
      const behind = layer ? thickness * layer / count : 0;
      const resolutionOf = layer > 0 && layer < count ? resolution.side : resolution.end;
      addLayer(scene, frame, states, members, layout, behind, layer > 0, resolutionOf);
    }
  }
  changeChildrenInPlace(stage, drawing);
}

const drawFlat = drawAt;
drawAt = (seconds) => {
  drawFlat(seconds);
  drawTilted(seconds);
};
draw();
