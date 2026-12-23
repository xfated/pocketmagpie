import * as THREE from './three.module.min.js';
export { THREE };

export const clamp = (v, a = 0, b = 1) => Math.min(b, Math.max(a, v));
export const ease = (v) => { const k = clamp(v); return k * k * (3 - 2 * k); };
export const span = (v, a, b) => ease((v - a) / (b - a));
export const mix = (a, b, k) => a + (b - a) * k;

export const PHOTOS = ['balloon', 'roo', 'sea', 'falls', 'ridge', 'birds', 'creek', 'sunset', 'cliff'];
const UPRIGHT_ASPECTS = { roo: 0.865, falls: 0.79, creek: 0.79 };

export const PLANET_RADIUS = 2.4;
export const UP = new THREE.Vector3(0, 1, 0);
export const ROAD_AXIS = new THREE.Vector3(0.28, 0.93, -0.24).normalize();
export const directionAt = (lat, lon) => new THREE.Vector3().setFromSphericalCoords(1, THREE.MathUtils.degToRad(90 - lat), THREE.MathUtils.degToRad(lon));

export function seeded(seed) {
  let state = seed;
  return () => { state = (state * 16807) % 2147483647; return state / 2147483647; };
}

const mat = (color, more = {}) => new THREE.MeshStandardMaterial({ color, roughness: 0.85, ...more });

function mesh(geometry, material, x = 0, y = 0, z = 0) {
  const m = new THREE.Mesh(geometry, material);
  m.position.set(x, y, z);
  return m;
}

export function shadowed(object) {
  object.traverse((m) => { if (m.isMesh) { m.castShadow = true; m.receiveShadow = true; } });
  return object;
}

const flatShape = (points) => new THREE.Shape(points.map(([x, y]) => new THREE.Vector2(x, y)));

function smoothShape(points, tension) {
  const curve = new THREE.CatmullRomCurve3(points.map(([x, y]) => new THREE.Vector3(x, y, 0)), true, 'catmullrom', tension);
  return new THREE.Shape(curve.getPoints(points.length * 6).map((p) => new THREE.Vector2(p.x, p.y)));
}

function roundRect(w, h, r) {
  const s = new THREE.Shape(), x = -w / 2, y = -h / 2;
  s.moveTo(x + r, y);
  s.lineTo(x + w - r, y); s.absarc(x + w - r, y + r, r, -Math.PI / 2, 0);
  s.lineTo(x + w, y + h - r); s.absarc(x + w - r, y + h - r, r, 0, Math.PI / 2);
  s.lineTo(x + r, y + h); s.absarc(x + r, y + h - r, r, Math.PI / 2, Math.PI);
  s.lineTo(x, y + r); s.absarc(x + r, y + r, r, Math.PI, Math.PI * 1.5);
  return s;
}

function box(w, h, d, r, material) {
  const bevel = Math.min(r, d / 2.01);
  const depth = Math.max(0.001, d - 2 * bevel);
  const geometry = new THREE.ExtrudeGeometry(roundRect(w - 2 * bevel, h - 2 * bevel, Math.max(0.001, r - bevel * 0.5)), {
    depth, bevelSize: bevel, bevelThickness: bevel, bevelSegments: 4, curveSegments: 8,
  });
  geometry.translate(0, 0, -depth / 2);
  return new THREE.Mesh(geometry, material);
}

const loader = new THREE.TextureLoader();
const textures = {};

function photoTexture(name) {
  if (!textures[name]) {
    const texture = loader.load(new URL(`../photos/${name}.jpg`, import.meta.url).href);
    texture.colorSpace = THREE.SRGBColorSpace;
    texture.anisotropy = 8;
    textures[name] = texture;
  }
  return textures[name];
}

function canvasTexture(width, height, draw) {
  const canvas = document.createElement('canvas');
  canvas.width = width; canvas.height = height;
  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  texture.anisotropy = 8;
  const redraw = () => {
    const context = canvas.getContext('2d');
    context.clearRect(0, 0, width, height);
    draw(context, width, height);
    texture.needsUpdate = true;
  };
  redraw();
  document.fonts.ready.then(redraw);
  document.fonts.addEventListener('loadingdone', redraw);
  return texture;
}

export function paperPhoto(name, height) {
  const border = 0.07;
  const aspect = UPRIGHT_ASPECTS[name] || 16 / 9;
  const w = aspect > 1 ? height * 1.35 : height * aspect, h = aspect > 1 ? w / aspect : height;
  const card = mesh(new THREE.BoxGeometry(w + border * 2, h + border * 3.2, 0.02), mat('#fffdf7'), 0, -border * 0.6, 0);
  const face = mesh(new THREE.PlaneGeometry(w, h), mat('#ffffff', { map: photoTexture(name), roughness: 0.55 }), 0, 0, 0.0125);
  const back = face.clone();
  back.rotation.y = Math.PI;
  back.position.z = -0.0125;
  const group = new THREE.Group();
  group.add(card, face, back);
  return shadowed(group);
}

export function speechBubble(text, { width, fill, ink, tail, fontSize }) {
  const height = 0.92, pixelsPerUnit = 300;
  const tip = flatShape([[tail * width * 0.3, -height / 2 + 0.05], [tail * width * 0.12, -height / 2 + 0.05], [tail * width * 0.34, -height / 2 - 0.24]]);
  const paper = mat(fill, { side: THREE.DoubleSide });
  const group = new THREE.Group();
  group.add(new THREE.Mesh(new THREE.ExtrudeGeometry([roundRect(width, height, height * 0.36), tip], { depth: 0.06, bevelSize: 0.02, bevelThickness: 0.02, bevelSegments: 3 }), paper));
  const words = canvasTexture(width * pixelsPerUnit, height * pixelsPerUnit, (context, w, h) => {
    context.fillStyle = ink; context.textAlign = 'center'; context.textBaseline = 'middle';
    context.font = `600 ${fontSize}px "Fredoka", sans-serif`;
    const lines = text.split('\n');
    lines.forEach((line, i) => context.fillText(line, w / 2, h / 2 + (i - (lines.length - 1) / 2) * fontSize * 1.18));
  });
  shadowed(group);
  group.add(mesh(new THREE.PlaneGeometry(width, height), new THREE.MeshBasicMaterial({ map: words, transparent: true }), 0, 0, 0.085));
  return group;
}

export function lights(scene, shadowMapSize) {
  scene.add(new THREE.HemisphereLight('#fffaf0', '#f6c9a4', 1.7));
  const sun = new THREE.DirectionalLight('#fff0d8', 2.2);
  sun.position.set(5, 7, 7);
  sun.castShadow = true;
  sun.shadow.mapSize.set(shadowMapSize, shadowMapSize);
  Object.assign(sun.shadow.camera, { left: -5.5, right: 5.5, top: 5.5, bottom: -5.5, near: 0.5, far: 40 });
  sun.shadow.radius = 6;
  sun.shadow.normalBias = 0.03;
  scene.add(sun);
}

const distanceFromRoad = (direction) => Math.abs(direction.dot(ROAD_AXIS));

function landNoise(d, places) {
  let n = Math.sin(d.x * 3.1 + 1.2) * Math.cos(d.y * 2.7 - 0.4) + Math.sin(d.z * 3.7 + d.x * 2) * 0.7 + Math.sin(d.y * 6 + d.z * 4) * 0.22 + 0.12;
  for (const [center, amount, width] of places) n += amount * Math.exp(-((1 - d.dot(center)) / width));
  return distanceFromRoad(d) < 0.1 ? Math.max(n, 0.5) : n;
}

export function landHeight(direction, places) {
  const onRoad = clamp(1 - (distanceFromRoad(direction) - 0.05) / 0.06);
  const natural = mix(-0.05, 0.07, clamp((landNoise(direction, places) + 0.02) / 0.16));
  return mix(natural, 0.02, onRoad);
}

function landColour(noise) {
  if (noise > 1.15) return '#8fb56d';
  if (noise > 0.34) return '#a9c77f';
  return noise > 0.05 ? '#f4d9a0' : '#7cc7c9';
}

export function ground(places) {
  const geometry = new THREE.IcosahedronGeometry(PLANET_RADIUS, 56);
  const position = geometry.attributes.position, v = new THREE.Vector3(), corner = new THREE.Vector3(), colour = new THREE.Color(), colours = [];
  for (let i = 0; i < position.count; i++) {
    v.fromBufferAttribute(position, i).normalize();
    v.multiplyScalar(PLANET_RADIUS + landHeight(v, places));
    position.setXYZ(i, v.x, v.y, v.z);
  }
  geometry.computeVertexNormals();
  for (let i = 0; i < position.count; i += 3) {
    v.set(0, 0, 0);
    for (let k = 0; k < 3; k++) v.add(corner.fromBufferAttribute(position, i + k));
    colour.set(landColour(landNoise(v.normalize(), places)));
    for (let k = 0; k < 3; k++) colours.push(colour.r, colour.g, colour.b);
  }
  geometry.setAttribute('color', new THREE.Float32BufferAttribute(colours, 3));
  return new THREE.Mesh(geometry, new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 0.9 }));
}

export function road() {
  const ribbon = new THREE.Mesh(new THREE.CylinderGeometry(PLANET_RADIUS + 0.055, PLANET_RADIUS + 0.055, 0.32, 120, 1, true), mat('#fff3dc', { side: THREE.DoubleSide }));
  ribbon.quaternion.setFromUnitVectors(UP, ROAD_AXIS);
  ribbon.receiveShadow = true;
  const dashRadius = PLANET_RADIUS + 0.05;
  for (let i = 0; i < 44; i++) {
    const a = (i / 44) * Math.PI * 2;
    const dash = mesh(new THREE.BoxGeometry(0.02, 0.03, 0.17), mat('#e9b98a'), Math.sin(a) * dashRadius, 0, Math.cos(a) * dashRadius);
    dash.rotation.set(0, a + Math.PI / 2, 0);
    ribbon.add(dash);
  }
  return ribbon;
}

export function gumTree(scale) {
  const tree = new THREE.Group();
  tree.add(mesh(new THREE.CylinderGeometry(0.03, 0.05, 0.4, 8), mat('#e9d8c0'), 0, 0.2, 0));
  [[0, 0.52, 0, 0.21], [0.14, 0.42, 0.04, 0.14], [-0.13, 0.45, -0.03, 0.15]].forEach(([x, y, z, r], i) =>
    tree.add(mesh(new THREE.IcosahedronGeometry(r, 2), mat(i ? '#6f9f63' : '#84b06d'), x, y, z)));
  tree.scale.setScalar(scale);
  return tree;
}

export function palm() {
  const tree = new THREE.Group();
  for (let i = 0; i < 6; i++) tree.add(mesh(new THREE.CylinderGeometry(0.035, 0.045, 0.14, 8), mat('#c99a66'), Math.sin(i * 0.28) * 0.12, 0.06 + i * 0.12, 0));
  for (let i = 0; i < 7; i++) {
    const leaf = mesh(new THREE.SphereGeometry(1, 12, 8), mat('#5fa36a'), 0.2, 0, 0);
    leaf.scale.set(0.24, 0.022, 0.07);
    const arm = new THREE.Group();
    arm.position.set(0.12, 0.78, 0);
    arm.rotation.set(0, i * 0.9, -0.38);
    arm.add(leaf);
    tree.add(arm);
  }
  return tree;
}

export function mountain(height, radius, colour) {
  const peak = new THREE.Group();
  const cone = (r, h, tone, y) => mesh(new THREE.ConeGeometry(r, h, 7), mat(tone, { flatShading: true }), 0, y, 0);
  peak.add(cone(radius, height, colour, height / 2 - 0.05), cone(radius * 0.36, height * 0.35, '#fffaf0', height * 0.835 - 0.05));
  return peak;
}

export function redRock() {
  const geometry = new THREE.IcosahedronGeometry(0.5, 3), p = geometry.attributes.position;
  for (let i = 0; i < p.count; i++) {
    const x = p.getX(i), y = p.getY(i), z = p.getZ(i);
    p.setXYZ(i, x * 1.35, Math.min(y, 0.27) * 1.25 + Math.sin(x * 17) * 0.012, z * 0.85);
  }
  geometry.computeVertexNormals();
  return new THREE.Mesh(geometry, mat('#e07a4b', { flatShading: true }));
}

export function sailsHouse() {
  const house = new THREE.Group();
  house.add(mesh(new THREE.CylinderGeometry(0.52, 0.56, 0.1, 28), mat('#ecd0ab'), 0, 0.05, 0));
  const shell = new THREE.SphereGeometry(0.4, 24, 16, 0, Math.PI, 0, Math.PI / 2);
  [[-0.28, 0.62], [-0.04, 0.95], [0.22, 0.78], [0.4, 0.5]].forEach(([x, s]) => {
    const sail = mesh(shell, mat('#fffaf0', { side: THREE.DoubleSide, roughness: 0.5 }), x, 0.09, 0);
    sail.scale.set(s * 0.62, s * 1.35, s);
    sail.rotation.set(0, -Math.PI / 2, 0);
    house.add(sail);
  });
  return house;
}

export function tent() {
  const group = new THREE.Group();
  const canvas = flatShape([[-0.3, 0], [0.3, 0], [0, 0.42]]);
  group.add(mesh(new THREE.ExtrudeGeometry(canvas, { depth: 0.55, bevelSize: 0.015, bevelThickness: 0.015 }), mat('#f2b632'), 0, 0, -0.27));
  const door = flatShape([[-0.12, 0], [0.12, 0], [0, 0.3]]);
  group.add(mesh(new THREE.ShapeGeometry(door), mat('#7a4b2d'), 0, 0.005, 0.305));
  return group;
}

export function camper() {
  const van = new THREE.Group();
  const lower = box(0.4, 0.2, 0.74, 0.07, mat('#ee7c5f'));
  lower.position.y = 0.19;
  const upper = box(0.38, 0.22, 0.7, 0.08, mat('#fff6e6'));
  upper.position.y = 0.36;
  const glass = mat('#7fb9c4', { roughness: 0.25 });
  van.add(lower, upper, mesh(new THREE.BoxGeometry(0.3, 0.12, 0.02), glass, 0, 0.36, 0.352));
  for (const side of [-1, 1]) {
    for (const z of [-0.2, 0.03, 0.24]) van.add(mesh(new THREE.BoxGeometry(0.02, 0.12, 0.18), glass, side * 0.187, 0.36, z));
    for (const z of [-0.22, 0.22]) {
      const wheel = mesh(new THREE.CylinderGeometry(0.085, 0.085, 0.07, 18), mat('#33323c'), side * 0.18, 0.09, z);
      wheel.rotation.z = Math.PI / 2;
      van.add(wheel);
    }
    van.add(mesh(new THREE.SphereGeometry(0.035, 12, 10), mat('#fff3c4', { emissive: '#ffdf80', emissiveIntensity: 0.6 }), side * 0.12, 0.2, 0.37));
  }
  const surfboard = mesh(new THREE.SphereGeometry(1, 18, 10), mat('#f2b632'), 0, 0.5, 0);
  surfboard.scale.set(0.1, 0.022, 0.4);
  van.add(surfboard);
  return van;
}

function envelopeProfile() {
  return Array.from({ length: 25 }, (_, i) => {
    const a = (i / 24) * Math.PI * 0.86, below = Math.max(0, a - 1.8);
    return new THREE.Vector2(Math.sin(a) * 0.62 * (1 - below * 0.22), Math.cos(a) * 0.68 - below * 0.16);
  });
}

export function balloon() {
  const group = new THREE.Group(), gores = 28, profile = envelopeProfile();
  const tones = ['#f2b632', '#fff3d6', '#ee7c5f', '#fff3d6'];
  for (let i = 0; i < gores; i++) {
    group.add(new THREE.Mesh(new THREE.LatheGeometry(profile, 3, (i / gores) * Math.PI * 2, (Math.PI * 2) / gores), mat(tones[i % 4], { side: THREE.DoubleSide })));
  }
  const basket = box(0.2, 0.16, 0.2, 0.03, mat('#b98250'));
  basket.position.y = -1.18;
  group.add(basket);
  for (const x of [-1, 1]) for (const z of [-1, 1]) {
    const rope = mesh(new THREE.CylinderGeometry(0.006, 0.006, 0.34, 5), mat('#7a5a3c'), x * 0.1, -0.97, z * 0.1);
    rope.rotation.set(z * 0.12, 0, -x * 0.12);
    group.add(rope);
  }
  return group;
}

export function cloud(scale) {
  const group = new THREE.Group(), white = mat('#fffdf8');
  [[0, 0, 0.26], [0.27, -0.03, 0.2], [-0.27, -0.04, 0.19], [0.12, 0.13, 0.19], [-0.12, 0.09, 0.17]].forEach(([x, y, r]) =>
    group.add(mesh(new THREE.SphereGeometry(r, 18, 14), white, x, y, 0)));
  group.scale.setScalar(scale);
  return group;
}

export function boat() {
  const group = new THREE.Group();
  const hull = mesh(new THREE.SphereGeometry(0.2, 18, 10, 0, Math.PI * 2, Math.PI / 2, Math.PI / 2), mat('#ee7c5f'), 0, 0.09, 0);
  hull.scale.set(1.4, 0.55, 0.6);
  const sail = flatShape([[0, 0.12], [0.24, 0.14], [0, 0.55]]);
  group.add(hull, new THREE.Mesh(new THREE.ShapeGeometry(sail), mat('#fffaf0', { side: THREE.DoubleSide })));
  group.add(mesh(new THREE.CylinderGeometry(0.01, 0.01, 0.55, 6), mat('#8a6240'), 0, 0.32, 0));
  return group;
}

const ROO_OUTLINE = [
  [0.18, 0], [0.62, 0], [0.66, 0.05], [0.4, 0.1], [0.36, 0.2], [0.5, 0.42], [0.53, 0.62], [0.46, 0.82],
  [0.6, 0.72], [0.68, 0.6], [0.73, 0.62], [0.66, 0.78], [0.5, 0.96], [0.47, 1.12], [0.53, 1.24], [0.68, 1.22], [0.78, 1.25],
  [0.77, 1.32], [0.62, 1.42], [0.55, 1.46], [0.56, 1.68], [0.5, 1.71], [0.45, 1.5], [0.4, 1.68], [0.34, 1.66], [0.37, 1.44],
  [0.32, 1.26], [0.24, 1.02], [0.06, 0.82], [-0.1, 0.56], [-0.16, 0.32], [-0.34, 0.16], [-0.62, 0.08], [-0.95, 0.07], [-0.96, 0.02],
  [-0.6, -0.01], [-0.25, 0.03], [0, 0.12], [0.1, 0.1],
];

export function kangaroo() {
  const roo = new THREE.Mesh(new THREE.ExtrudeGeometry(smoothShape(ROO_OUTLINE, 0.5), { depth: 0.16, bevelSize: 0.05, bevelThickness: 0.06, bevelSegments: 4 }), mat('#c88a5a'));
  roo.scale.setScalar(0.42);
  return roo;
}

export function magpie() {
  const black = mat('#17181c', { roughness: 0.6 });
  const bird = new THREE.Group(), body = new THREE.Group();
  bird.add(body);
  const torso = mesh(new THREE.SphereGeometry(1, 28, 20), black);
  torso.scale.set(0.19, 0.2, 0.42);
  const beak = mesh(new THREE.ConeGeometry(0.052, 0.24, 14), black, 0, 0.115, 0.63);
  beak.rotation.x = Math.PI / 2;
  const tailShape = smoothShape([[-0.07, 0], [0.07, 0], [0.085, -0.5], [0.04, -0.92], [0, -0.96], [-0.04, -0.92], [-0.085, -0.5]], 0.4);
  const tail = mesh(new THREE.ExtrudeGeometry(tailShape, { depth: 0.025, bevelEnabled: false }), black, 0, 0.02, -0.28);
  body.add(torso, mesh(new THREE.SphereGeometry(0.155, 24, 18), black, 0, 0.13, 0.4), beak, tail);
  body.add(...[-1, 1].map((s) => mesh(new THREE.SphereGeometry(0.02, 10, 8), mat('#fff8e8'), s * 0.125, 0.18, 0.48)));
  const wingShape = smoothShape([[0, 0.2], [0.35, 0.26], [0.75, 0.16], [1.02, -0.08], [0.86, -0.14], [0.7, -0.22], [0.52, -0.26], [0.3, -0.26], [0, -0.2]], 0.5);
  const wingGeometry = new THREE.ExtrudeGeometry(wingShape, { depth: 0.02, bevelEnabled: false });
  wingGeometry.rotateX(Math.PI / 2);
  const wings = [-1, 1].map((s) => {
    const hinge = new THREE.Group();
    hinge.position.set(s * 0.1, 0.08, 0.05);
    const wing = new THREE.Mesh(wingGeometry, mat('#17181c', { roughness: 0.6, side: THREE.DoubleSide }));
    wing.scale.x = s;
    hinge.add(wing);
    body.add(hinge);
    return hinge;
  });
  shadowed(bird);
  bird.userData.fly = (t) => {
    wings.forEach((wing, i) => { wing.rotation.z = (i ? 1 : -1) * (0.15 + Math.sin(t * 11) * 0.62); });
    tail.rotation.x = Math.PI / 2 - 0.12 + Math.sin(t * 11 - 1) * 0.06;
  };
  return bird;
}
