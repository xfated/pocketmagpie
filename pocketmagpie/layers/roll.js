const rolled = S.roll;
const takesFirst = rolled.start === "first";
const movingSeconds = rolled.each * (1 - rolled.rest);
const firstWaits = takesFirst ? rolled.rest * rolled.each : 0;
const downwards = rolled.way === "down" ? 1 : -1;
const RISE_PART = 0.4;
/* In steps from the line: by then a value that leaves is above or below the letters of the
   words beside it, and one that arrives is within its own line. Chosen on rendered stills. */
const CLEAR_OF_THE_LINE = 0.65;
const WITHIN_THE_LINE = 0.2;
const WIDTH_CHANGE_STEPS = 1 - CLEAR_OF_THE_LINE;

const clamped = (value) => Math.min(Math.max(value, 0), 1);
const cubicInOut = (p) => p < 0.5 ? 4 * p * p * p : 1 - Math.pow(2 - 2 * p, 3) / 2;
const smoothstep = (p) => p * p * (3 - 2 * p);

const canRoll = {
  digits: (words) => /^[0-9]$/.test(words),
  letters: (words) => /^[A-Za-z]/.test(words.normalize("NFD")),
}[rolled.through];

/* Chrome splits some Devanagari clusters where Python does not, which shifts the numbers
   of the pieces after them. */
function piecesThatRoll() {
  if (canRoll && !rolled.pieces) {
    const found = [...pieces.keys()].filter((n) => canRoll(pieces[n].textContent));
    if (found.length === S.rolling.length) { return found; }
  }
  return S.rolling;
}

const rolling = piecesThatRoll();
const standing = [...pieces.keys()].filter((n) => !rolling.includes(n));
standing.forEach((n, rank) => {
  arrivals[rank] = 0;
  rankOf[n] = rank;
});
arrivalOrder(rolling.length, S.order, S.seed).forEach((at, rank) => {
  arrivals[standing.length + rank] = timeOf(rank);
  rankOf[rolling[at]] = standing.length + rank;
});

function landingPlace(p, cameRolling) {
  const rise = (q, seconds, way) => cameRolling
    ? 1 - Math.pow(1 - q, seconds / (movingSeconds * way))
    : cubicInOut(q);
  const past = rolled.bounce;
  if (past === 0) { return -1 + rise(p, rolled.land, 1); }
  if (p < RISE_PART) { return -1 + (1 + past) * rise(p / RISE_PART, RISE_PART * rolled.land, 1 + past); }
  return past * (1 - smoothstep((p - RISE_PART) / (1 - RISE_PART)));
}

const landingShare = (since, steps) => clamped((since - steps * rolled.each) / rolled.land);
const comesRolling = (steps) => rolled.rest === 0 && steps > 0;

function stepsMovedAt(seconds, steps) {
  const since = Math.max(seconds, 0);
  if (since >= steps * rolled.each) {
    return steps + 1 + landingPlace(landingShare(since, steps), comesRolling(steps));
  }
  const done = Math.floor(since / rolled.each);
  const into = since - done * rolled.each;
  return done + (rolled.rest > 0 ? cubicInOut(clamped(into / movingSeconds)) : into / rolled.each);
}

function closingUp(since, steps) {
  let clear = 0;
  while (clear < 0.99 && 1 + landingPlace(clear, comesRolling(steps)) < CLEAR_OF_THE_LINE) { clear += 0.01; }
  return smoothstep(clamped((landingShare(since, steps) - clear) / (1 - clear)));
}

function copyOf(piece) {
  const copy = piece.cloneNode(true);
  copy.removeAttribute("id");
  Object.assign(copy.style, { position: "absolute", display: "block", margin: 0, opacity: "", filter: "none", clipPath: "none" });
  return copy;
}

function valueLike(piece, words) {
  const value = copyOf(piece);
  value.textContent = words;
  value.dir = "auto";
  Object.assign(value.style, { width: "max-content", whiteSpace: "pre" });
  return value;
}

const slots = where.appendChild(document.createElement("div"));

function styleSlotsAsTheText() {
  slots.style.cssText = text.style.cssText;
  Object.assign(slots.style, {
    position: "absolute", left: 0, top: 0, lineHeight: 1.2, paintOrder: "stroke fill",
    opacity: "", transform: "none", filter: "none",
  });
}

const lineOf = (piece) => piece.closest(".line");
function onOneRow(word, other) {
  return Math.abs(boxInPlace(word).top - boxInPlace(other).top) < word.offsetHeight / 2;
}

const wordsOnItsRow = (piece) => [...lineOf(piece).querySelectorAll(".word")].filter((word) => onOneRow(word, piece));
const sharesItsRow = (piece) => S.piece === "word" && wordsOnItsRow(piece).length > 1;
const startsItsRow = (piece) => wordsOnItsRow(piece)[0] === piece;
const roomIsOnTheRight = (piece) => (lineOf(piece).dir === "rtl") === startsItsRow(piece);
const roomBesideTheWord = S.piece === "word"
  && rolling.some((n) => lineOf(pieces[n]).querySelectorAll(".word").length > 1);

function wordsThatStartAWrappedRow(line) {
  const words = [...line.querySelectorAll(".word")];
  return words.filter((word, n) => n > 0 && !onOneRow(word, words[n - 1]));
}

const heldBreaks = [];
const aWordOverflowsTheWrap = () => [...text.querySelectorAll(".word")]
  .some((word) => word.offsetWidth > S.wrap * W);

function holdTheLineBreaks() {
  heldBreaks.splice(0).forEach((held) => held.remove());
  rolling.forEach((n) => { pieces[n].style.margin = ""; });
  text.style.whiteSpace = "";
  where.style.maxWidth = S.wrap * W + "px";
  where.style.minWidth = "";
  where.style.width = "";
  const starts = lines.flatMap(wordsThatStartAWrappedRow);
  if (starts.length > 0) { where.style.minWidth = where.getBoundingClientRect().width + "px"; }
  for (const word of starts) {
    heldBreaks.push(word.parentElement.insertBefore(document.createElement("br"), word));
  }
  if (aWordOverflowsTheWrap()) { where.style.width = where.getBoundingClientRect().width + "px"; }
  text.style.whiteSpace = "nowrap";
  where.style.maxWidth = "none";
}

function shareOfRoomOnTheLeft(piece) {
  if (S.piece === "letter") { return 0.5; }
  if (sharesItsRow(piece)) { return roomIsOnTheRight(piece) ? 0 : 1; }
  return { left: 0, middle: 0.5, right: 1 }[S.align];
}

function boxAtRest(element) {
  const own = element.getBoundingClientRect();
  const whole = where.getBoundingClientRect();
  return {
    left: own.left - whole.left, right: own.right - whole.left,
    top: own.top - whole.top, bottom: own.bottom - whole.top,
    width: own.width, height: own.height,
  };
}

function rollOf(n, at, time) {
  const piece = pieces[n];
  const values = S.values[at].map((words) => valueLike(piece, words));
  slots.append(...values);
  const widths = values.map((value) => value.getBoundingClientRect().width);
  values.forEach((value) => value.remove());
  const steps = values.length - (takesFirst ? 1 : 0);
  const since = time - startOf(n) - firstWaits;
  const landed = since >= steps * rolled.each + rolled.land - 1e-6;
  return { n, piece, values, widths, steps, since, landed, widest: Math.max(...widths) };
}

function widthThatFollows({ widths, since, steps }, own) {
  const stops = [...(takesFirst ? [] : [widths[0]]), ...widths, own];
  const strip = stepsMovedAt(since, steps);
  const leaving = Math.min(Math.floor(strip), stops.length - 2);
  const [from, to] = [stops[leaving], stops[leaving + 1]];
  const startsAt = to > from ? 0 : CLEAR_OF_THE_LINE;
  const share = clamped((strip - leaving - startsAt) / WIDTH_CHANGE_STEPS);
  return from + (to - from) * smoothstep(share);
}

function widthUntilItLands({ widest, since, steps }, own) {
  return own + Math.max(0, widest - own) * (1 - closingUp(since, steps));
}

function makeRoom(roll) {
  if (!sharesItsRow(roll.piece)) { return; }
  const own = roll.piece.getBoundingClientRect().width;
  const room = rolled.rest > 0 ? widthThatFollows(roll, own) : widthUntilItLands(roll, own);
  const side = roomIsOnTheRight(roll.piece) ? "marginRight" : "marginLeft";
  roll.piece.style[side] = room - own + "px";
}

function otherRows(box) {
  const middles = [...text.querySelectorAll(".word")]
    .filter((word) => word.offsetParent !== null)
    .map((word) => boxAtRest(word))
    .map((word) => (word.top + word.bottom) / 2);
  return { above: middles.some((middle) => middle < box.top), below: middles.some((middle) => middle > box.bottom) };
}

function windowOf(box, step, rows, past) {
  const middle = (box.top + box.bottom) / 2;
  const top = middle - step / 2 - (downwards < 0 ? past * step : 0);
  const bottom = middle + step / 2 + (downwards > 0 ? past * step : 0);
  return { top: rows.above ? Math.max(top, box.top) : top, bottom: rows.below ? Math.min(bottom, box.bottom) : bottom };
}

function openedWindow({ top, bottom }, rows, share, place, step) {
  const reach = rolled.soft * fontSize + inkRoom + shadowReach;
  const openingClearOfOtherLines = (otherLine, side) => {
    if (!otherLine) { return reach * cubicOut(share); }
    const beyond = Math.max(0, side * downwards * place * step);
    return Math.max(0, reach * clamped(1 - Math.abs(place) / WITHIN_THE_LINE) - beyond);
  };
  return {
    top: top - openingClearOfOtherLines(rows.above, -1),
    bottom: bottom + openingClearOfOtherLines(rows.below, 1),
  };
}

function slotFor(edges, box, halfWidth) {
  const slot = slots.appendChild(document.createElement("div"));
  const soft = rolled.soft * fontSize;
  const left = (box.left + box.right) / 2 - halfWidth;
  Object.assign(slot.style, {
    position: "absolute", left: left + "px", top: edges.top + "px",
    width: 2 * halfWidth + "px", height: edges.bottom - edges.top + "px",
    maskImage: `linear-gradient(to bottom, transparent 0, black ${soft}px, black calc(100% - ${soft}px), transparent 100%)`,
  });
  return { slot, left, top: edges.top, width: 2 * halfWidth, height: edges.bottom - edges.top };
}

const spacingAfterALetter = S.spacing * fontSize;

function narrowingToTheSlot(valueWidth, slotWidth) {
  return canRoll && valueWidth > slotWidth
    ? ` scaleX(${(slotWidth - spacingAfterALetter) / (valueWidth - spacingAfterALetter)})`
    : "";
}

function putInSlot({ slot, left, top }, value, box, share, down) {
  slot.appendChild(value);
  const own = value.getBoundingClientRect();
  value.style.left = box.left + (box.width - own.width) * share - left + "px";
  value.style.top = box.top + (box.height - own.height) / 2 - top + "px";
  value.style.transformOrigin = `calc(50% - ${spacingAfterALetter / 2}px)`;
  value.style.transform = `translate(0px, ${down}px)` + narrowingToTheSlot(own.width, box.width);
}

function blurTheStrip(name, { slot, width, height }, movement) {
  if (Math.hypot(...movement) < LEAST_BLURRED_MOVEMENT) { return; }
  slot.style.filter = blurFilter(name, movement.map(deviationOf), { left: 0, right: width, height });
}

function movementOfTheStrip(n, since, steps, step) {
  const open = S.motion_blur / FPS;
  const rolledBy = (stepsMovedAt(since + open / 2, steps) - stepsMovedAt(since - open / 2, steps)) * step;
  const [across, down] = movements[n] ? turned(...movements[n].keyed, -S.angle) : [0, 0];
  return [across, downwards * rolledBy + down];
}

function drawRoll({ n, piece, values, steps, since, widest }, time) {
  if (frameOf(time) < frameOf(S.delay) || (since < 0 && !takesFirst)) { return; }
  const box = boxAtRest(piece);
  const step = box.height + rolled.space * fontSize;
  const rows = otherRows(box);
  const strip = stepsMovedAt(since, steps);
  const lead = takesFirst ? 0 : -1;
  const share = landingShare(since, steps);
  const lastPlace = strip - values.length + lead;
  const halfWidth = Math.max(widest, box.width) + 2 * fontSize + shadowReach;
  const movement = movementOfTheStrip(n, since, steps, step);
  const passing = slotFor(windowOf(box, step, rows, 0), box, halfWidth);
  const landing = slotFor(openedWindow(windowOf(box, step, rows, rolled.bounce), rows, share, lastPlace, step), box, halfWidth);
  const show = (into, value, place) => {
    if (Math.abs(place) * step >= step * (1 + rolled.bounce) + box.height) { return; }
    putInSlot(into, value, box, shareOfRoomOnTheLeft(piece), downwards * place * step);
  };
  values.forEach((value, at) => show(passing, value, strip - at + lead));
  const last = copyOf(piece);
  last.style.width = box.width + "px";
  show(landing, last, lastPlace);
  blurTheStrip(`roll-${n}`, passing, movement);
  blurTheStrip(`roll-landing-${n}`, landing, movement);
}

function atRest(boxes, measure) {
  const transforms = boxes.map((box) => box.style.transform);
  boxes.forEach((box) => { box.style.transform = "none"; });
  measure();
  boxes.forEach((box, at) => { box.style.transform = transforms[at]; });
}

const drawStill = drawAt;
drawAt = (seconds) => {
  drawStill(seconds);
  const time = heldTime(seconds);
  styleSlotsAsTheText();
  slots.replaceChildren();
  atRest([where, ...pieces], () => {
    if (roomBesideTheWord) { holdTheLineBreaks(); }
    const rolls = rolling.map((n, at) => rollOf(n, at, time));
    rolls.forEach(makeRoom);
    for (const roll of rolls.filter((one) => !one.landed)) {
      drawRoll(roll, time);
      roll.piece.style.opacity = 0;
    }
  });
};
draw();
