const MOST_LAYERS = 160;
const SIDE_SHADE = 0.45;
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

function sceneIn(filters, opacity) {
  const scene = stage.appendChild(document.createElement("div"));
  Object.assign(scene.style, {
    position: "absolute", left: 0, top: 0, width: W + "px", height: H + "px",
    perspective: viewer + "px", opacity, filter: filters.filter(Boolean).join(" ") || "none",
  });
  return scene;
}

function tiltedLikeTheText(frame) {
  const tiltX = perFrame(S.tilt_x, frame);
  const tiltY = perFrame(S.tilt_y, frame);
  return `translate(-50%, -50%) rotate(${S.angle}deg) rotateX(${tiltX}deg) rotateY(${tiltY}deg)`;
}

function sideColour(frame) {
  if (S.depth_colour) { return S.depth_colour; }
  const shaded = withAlpha(perFrame(S.colour, frame), 1).match(/\d+/g).slice(0, 3)
    .map((level) => Math.round(level * SIDE_SHADE));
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

function pieceTilt({ arrived, gone }) {
  const coming = 1 - arrived;
  return {
    x: coming * S.from_tilt_x + gone * S.to_tilt_x,
    y: coming * S.from_tilt_y + gone * S.to_tilt_y,
    scale: 1 + coming * (S.from_scale - 1) + gone * (S.to_scale - 1),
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
  moved.forEach((box, at) => { box.style.transform = transforms[at]; });
  return {
    width: whole.width,
    height: whole.height,
    pieces: boxes.map((box, n) => ({
      holder: holders[n], left: box.left - whole.left, top: box.top - whole.top,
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
  return { box, piece };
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
  const needed = Math.ceil(thickness * Math.min(slant, 1) / LAYER_STEP);
  return Math.min(Math.max(needed, 1), MOST_LAYERS);
}

function addLayer(scene, frame, states, members, layout, behind, side) {
  const copy = scene.appendChild(document.createElement("div"));
  Object.assign(copy.style, {
    position: "absolute", left: where.style.left, top: where.style.top,
    width: layout.width + "px", height: layout.height + "px",
    transform: tiltedLikeTheText(frame), transformStyle: "preserve-3d",
  });
  const words = textHolding(copy);
  for (const n of members) {
    const { box, piece } = lifted(n, layout.pieces[n]);
    words.appendChild(box);
    const { x, y, scale } = pieceTilt(states[n]);
    piece.style.opacity = 1;
    piece.style.filter = "none";
    piece.style.transform = `${pieces[n].style.transform} rotateX(${x}deg) rotateY(${y}deg) translateZ(${-behind * scale}px)`;
  }
  if (side) { paintAsSide(copy.querySelector("#text"), sideColour(frame)); }
}

function piecesByLook() {
  const looks = new Map();
  pieces.forEach((piece, n) => {
    const opacity = +piece.style.opacity;
    if (opacity === 0 || piece.classList.contains("gone")) { return; }
    const blur = piece.style.filter === "none" ? "" : piece.style.filter;
    const key = `${opacity} ${blur}`;
    if (!looks.has(key)) { looks.set(key, { opacity, blur, members: new Set() }); }
    looks.get(key).members.add(n);
  });
  return [...looks.values()];
}

function addPlates(frame) {
  if (!plateLayer) { return; }
  const copy = sceneIn([], 1).appendChild(plateLayer.cloneNode(true));
  copy.style.visibility = "visible";
  copy.style.transform = `${tiltedLikeTheText(frame)} translateZ(${-thickness}px)`;
}

function drawTilted(seconds) {
  const time = heldTime(seconds);
  const frame = frameOf(time);
  const states = pieces.map((_, n) => stateOf(n, time));
  where.style.visibility = "hidden";
  if (plateLayer) { plateLayer.style.visibility = "hidden"; }
  stage.replaceChildren();
  addPlates(frame);
  const layout = measureAtRest();
  for (const { opacity, blur, members } of piecesByLook()) {
    const scene = sceneIn([blur, shadowFilter], opacity);
    const count = layersFor(frame, states, members, layout);
    for (let layer = count; layer >= 0; layer--) {
      const behind = layer ? thickness * layer / count : 0;
      addLayer(scene, frame, states, members, layout, behind, layer > 0);
    }
  }
}

const drawFlat = drawAt;
drawAt = (seconds) => {
  drawFlat(seconds);
  drawTilted(seconds);
};
draw();
