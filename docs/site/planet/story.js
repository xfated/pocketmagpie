import { THREE, clamp, mix, span } from './models.js';
import { createPlanet } from './scene.js';

const PHONE_WIDTH = 820;
const WIDE_ASPECT = 0.95;
const UNITS_ABOVE_LOOK_AT = 3.1;

const root = document.documentElement;
const story = document.getElementById('story');
const pin = story.querySelector('.pin');
const canvas = document.getElementById('stage');
const header = document.querySelector('header');
const blocks = [...story.querySelectorAll('.say')];
const [hero, ...steps] = blocks;
const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)');
const view = { px: 0, py: 0, tall: false, distance: 12, still: false };
const aim = { x: 0, y: 0 };

let renderer, planet, placements, progress = 0, clock = 3, before = 0;

function createRenderer() {
  const created = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true, powerPreference: 'high-performance' });
  created.shadowMap.enabled = true;
  created.shadowMap.type = THREE.PCFSoftShadowMap;
  return created;
}

const scrolledProgress = () => clamp(-story.getBoundingClientRect().top / pin.clientHeight, 0, blocks.length - 1);
const storyOnScreen = () => story.getBoundingClientRect().bottom > 0;

function beside(w, h, shownBlocks) {
  const free = Math.max(...shownBlocks.map((b) => b.offsetLeft + b.offsetWidth)) + 24;
  const ppu = Math.max(1, Math.min(0.143 * h, (w - free) / 7));
  return { ppu, cx: Math.max(0.71 * w, free + 3.8 * ppu), cy: Math.max(h / 2, header.offsetHeight + UNITS_ABOVE_LOOK_AT * ppu) };
}

function below(w, h, shownBlocks) {
  const free = Math.max(...shownBlocks.map((b) => b.offsetTop + b.offsetHeight)) + 8;
  const ppu = Math.max(1, Math.min(w / 5, (h - free) / 5));
  return { ppu, cx: w / 2, cy: free + 3.3 * ppu };
}

const textFits = (h) => blocks.every((b) => b.offsetHeight + header.offsetHeight <= h);
const usePlainPage = () => root.classList.remove('js');
const planetShown = () => root.classList.contains('js');

function layout() {
  root.classList.add('js');
  const w = pin.clientWidth, h = pin.clientHeight;
  if (!textFits(h) || renderer.getContext().isContextLost()) return usePlainPage();
  view.tall = w / h < WIDE_ASPECT;
  renderer.setPixelRatio(Math.min(devicePixelRatio, w <= PHONE_WIDTH ? 1.75 : 2));
  renderer.setSize(w, h, false);
  const place = view.tall ? below : beside;
  placements = { hero: place(w, h, [hero]), steps: place(w, h, steps) };
}

function placePlanet() {
  const w = pin.clientWidth, h = pin.clientHeight, { hero: from, steps: to } = placements, { camera } = planet;
  const afterHeroText = span(progress, 0.46, 0.95);
  const ppu = mix(from.ppu, to.ppu, afterHeroText);
  view.distance = h / (2 * Math.tan(THREE.MathUtils.degToRad(camera.fov / 2)) * ppu);
  camera.aspect = w / h;
  camera.setViewOffset(w, h, w / 2 - mix(from.cx, to.cx, afterHeroText), h / 2 - mix(from.cy, to.cy, afterHeroText), w, h);
}

function showBlocks() {
  blocks.forEach((block, i) => {
    const opacity = 1 - span(Math.abs(progress - i), 0.3, 0.46);
    block.style.opacity = opacity;
  });
  hero.style.visibility = hero.style.opacity > 0 ? 'visible' : 'hidden';
}

function draw() {
  view.still = reducedMotion.matches;
  view.px += ((view.still ? 0 : aim.x) - view.px) * 0.06;
  view.py += ((view.still ? 0 : aim.y) - view.py) * 0.06;
  placePlanet();
  planet.update(clock, progress, view);
  renderer.render(planet.scene, planet.camera);
}

function frame(ms) {
  requestAnimationFrame(frame);
  const seconds = Math.min(0.05, (ms - before) / 1000);
  before = ms;
  if (!reducedMotion.matches) clock += seconds;
  progress += (scrolledProgress() - progress) * (reducedMotion.matches ? 1 : 0.12);
  showBlocks();
  if (planetShown() && storyOnScreen()) draw();
}

function pointerOnCanvas(event) {
  const box = canvas.getBoundingClientRect();
  return { x: ((event.clientX - box.left) / box.width) * 2 - 1, y: 1 - ((event.clientY - box.top) / box.height) * 2 };
}

function followPointer() {
  let held = null;
  canvas.addEventListener('pointerdown', (event) => {
    if (!event.isPrimary) return;
    planet.grab();
    held = { x: event.clientX, y: event.clientY };
    canvas.setPointerCapture(event.pointerId);
    canvas.classList.add('held');
  });
  canvas.addEventListener('pointermove', (event) => {
    if (event.pointerType === 'mouse') Object.assign(aim, pointerOnCanvas(event));
    if (!held || !event.isPrimary) return;
    planet.drag(event.clientX - held.x, event.clientY - held.y);
    held = { x: event.clientX, y: event.clientY };
  });
  for (const name of ['pointerup', 'pointercancel']) {
    canvas.addEventListener(name, () => {
      held = null;
      planet.drop();
      canvas.classList.remove('held');
    });
  }
}

function start() {
  planet = createPlanet({ shadowMapSize: innerWidth <= PHONE_WIDTH ? 1024 : 2048 });
  layout();
  progress = scrolledProgress();
  showBlocks();
  followPointer();
  addEventListener('resize', layout);
  canvas.addEventListener('webglcontextlost', usePlainPage);
  canvas.addEventListener('webglcontextrestored', layout);
  document.fonts.ready.then(layout);
  requestAnimationFrame(frame);
}

try {
  renderer = createRenderer();
  start();
} catch (error) {
  usePlainPage();
  console.warn(error);
}
