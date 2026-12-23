import {
  THREE, PLANET_RADIUS, ROAD_AXIS, UP, clamp, ease, span, mix, seeded, directionAt, shadowed, lights,
  ground, landHeight, road, gumTree, palm, mountain, redRock, sailsHouse, tent, camper, balloon, cloud, boat, kangaroo, magpie,
  paperPhoto, speechBubble,
} from './models.js';

const LOOK_AT = new THREE.Vector3(0, 0.3, 0);
const PHOTOS = ['balloon', 'roo', 'sea', 'falls', 'ridge', 'birds', 'creek', 'sunset', 'cliff'];
const FRAME_COUNT = 14;

function scenerySpots() {
  return {
    opera: directionAt(48, 30), rock: directionAt(36, -26), peak: directionAt(62, -58), palm: directionAt(28, 46),
    tent: directionAt(66, -2), roo: directionAt(27, 6), boat: directionAt(-22, 26),
    farPeak: directionAt(56, -82), lastPeak: directionAt(74, -100),
  };
}

const landRaisedAt = (spots) => [
  [spots.opera, 1.4, 0.03], [spots.rock, 1.6, 0.05], [spots.peak, 1.6, 0.05], [spots.palm, 1, 0.02],
  [spots.tent, 1.2, 0.03], [spots.roo, 1.2, 0.03], [spots.boat, -2.6, 0.05],
];

function plant(world, object, direction, { turn = 0, lift = 0.05, stand = 1.3 } = {}) {
  const holder = new THREE.Group();
  holder.position.copy(direction).multiplyScalar(PLANET_RADIUS + lift);
  holder.quaternion.setFromUnitVectors(UP, direction.clone().addScaledVector(UP, stand).normalize());
  object.rotation.y = turn;
  holder.add(object);
  world.add(shadowed(holder));
  return object;
}

const sized = (object, scale) => { object.scale.multiplyScalar(scale); return object; };

function plantLandmarks(world, spots) {
  plant(world, sized(sailsHouse(), 1.25), spots.opera, { turn: 0.1 });
  plant(world, redRock(), spots.rock, { turn: 0.1, lift: 0.02, stand: 0.8 });
  plant(world, sized(tent(), 1.1), spots.tent, { turn: 0.35 });
  plant(world, sized(palm(), 0.95), spots.palm);
  plant(world, sized(mountain(1.05, 0.55, '#8aa6b8'), 1.1), spots.peak);
  plant(world, mountain(0.8, 0.45, '#9db4c0'), spots.farPeak);
  plant(world, mountain(0.7, 0.42, '#7f9db0'), spots.lastPeak);
  return {
    boat: plant(world, sized(boat(), 1.3), spots.boat, { turn: 0.1, stand: 1.6 }),
    roo: plant(world, kangaroo(), spots.roo, { turn: -0.1 }),
  };
}

function plantTrees(world, spots, random) {
  const taken = Object.values(spots), rises = landRaisedAt(spots);
  for (let planted = 0, tries = 0; planted < 46 && tries < 900; tries++) {
    const d = directionAt(Math.asin(random() * 2 - 1) * 57.3, random() * 360);
    if (Math.abs(d.dot(ROAD_AXIS)) < 0.14 || taken.some((t) => t.angleTo(d) < 0.2)) continue;
    if (landHeight(d, rises) < 0.06) continue;
    plant(world, gumTree(random() > 0.3 ? 0.7 + random() * 0.45 : 0.42), d, { turn: random() * 6, stand: d.y > -0.2 ? 0.9 : 0.1 });
    taken.push(d);
    planted++;
  }
}

function drivingVan(world) {
  const van = shadowed(camper());
  world.add(van);
  const side = new THREE.Vector3().crossVectors(ROAD_AXIS, new THREE.Vector3(0, 0, 1)).normalize();
  const front = new THREE.Vector3().crossVectors(side, ROAD_AXIS).normalize();
  const basis = new THREE.Matrix4();
  return (t) => {
    const a = t * 0.22;
    const up = side.clone().multiplyScalar(Math.cos(a)).addScaledVector(front, Math.sin(a));
    const ahead = side.clone().multiplyScalar(-Math.sin(a)).addScaledVector(front, Math.cos(a));
    van.position.copy(up).multiplyScalar(PLANET_RADIUS + 0.06);
    van.quaternion.setFromRotationMatrix(basis.makeBasis(new THREE.Vector3().crossVectors(up, ahead), up, ahead));
  };
}

function hotAirBalloon(sky) {
  const hot = shadowed(balloon());
  hot.scale.setScalar(1.05);
  sky.add(hot);
  return (t) => {
    hot.position.set(-2.15 + Math.sin(t * 0.3) * 0.15, 2.75 + Math.sin(t * 0.7) * 0.12, 0.6);
    hot.rotation.set(0, t * 0.15, Math.sin(t * 0.5) * 0.04);
  };
}

function driftingClouds(sky) {
  const clouds = [[0.95, 3.3, 24, 20], [0.75, 3.25, 5, -62], [0.8, 3.3, -16, 72], [0.7, 3.4, 40, 150]].map(([scale, r, lat, lon]) => {
    const puff = shadowed(cloud(scale));
    sky.add(puff);
    return { puff, r, lat, lon };
  });
  return (t) => clouds.forEach(({ puff, r, lat, lon }, i) => {
    puff.position.copy(directionAt(lat, lon + t * (2 + i * 0.4))).multiplyScalar(r);
    puff.lookAt(puff.position.x * 2, puff.position.y, puff.position.z * 2);
  });
}

function flyingMagpie(sky) {
  const bird = magpie();
  bird.scale.setScalar(0.62);
  sky.add(bird);
  const spot = (q) => new THREE.Vector3(0.75 + Math.sin(q) * 2.2, 3.05 + Math.sin(q * 2) * 0.35, Math.cos(q) * 1.7);
  return (t) => {
    const q = -t * 0.55 + 1.1;
    bird.position.copy(spot(q));
    bird.lookAt(sky.localToWorld(spot(q - 0.1)));
    bird.rotateZ(0.25);
    bird.userData.fly(t);
  };
}

function orbitingPhotos(scene, random) {
  const frames = Array.from({ length: FRAME_COUNT }, (_, i) => {
    const frame = new THREE.Group();
    frame.add(paperPhoto(PHOTOS[i % PHOTOS.length], 0.82));
    scene.add(frame);
    return { frame, angle: (i / FRAME_COUNT) * Math.PI * 2, height: random() * 2 - 1, spin: random() * 0.8 - 0.4 };
  });
  return (t, around, ring) => frames.forEach(({ frame, angle, height, spin }, i) => {
    const q = angle + t * mix(0.1, 0.2, ring), radius = mix(2.75 + height * 0.25, 2.95, ring);
    const y = mix(height * 1.6 + Math.sin(t + i) * 0.08, 0, ring);
    frame.position.set(Math.sin(q) * radius, y - Math.cos(q) * radius * Math.sin(ring * 0.3) * 0.75 + 0.1, Math.cos(q) * radius);
    frame.rotation.set(-0.1 * ring, q, spin * 0.6 * (1 - ring), 'YXZ');
    frame.scale.setScalar(ease((around - i * 0.03) / 0.6) * mix(0.95, 0.92, ring) + 0.0001);
    frame.visible = around > 0.02;
  });
}

function popUp(bubble, shown, x, y, z, t) {
  bubble.visible = shown > 0.01;
  bubble.scale.setScalar(shown * 0.98 + 0.001);
  bubble.position.set(x, y + Math.sin(t * 1.4 + x) * 0.05, z);
  bubble.rotation.set(0, -x * 0.07, 0);
}

function chatBubbles(scene) {
  const ask = speechBubble('Start with\nthe balloon!', { width: 1.9, fill: '#c2472b', ink: '#fffaf0', fontSize: 76, tail: 1 });
  const reply = speechBubble('On it. Cutting\nto the beat.', { width: 2.1, fill: '#fffdf7', ink: '#2b2a33', fontSize: 72, tail: -1 });
  scene.add(ask, reply);
  return (t, chat, tall) => {
    const size = tall ? 0.8 : 1;
    popUp(ask, chat * size, tall ? 0.75 : 1.1, 2.25, 2.6, t);
    popUp(reply, ease((chat - 0.35) / 0.65) * size, tall ? -0.6 : -1.25, 0.35, 3.3, t);
  };
}

export function createPlanet({ shadowMapSize = 2048 } = {}) {
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(32, 1, 0.1, 400);
  lights(scene, shadowMapSize);
  const world = new THREE.Group(), sky = new THREE.Group();
  sky.add(world);
  scene.add(sky);

  const spots = scenerySpots(), random = seeded(77);
  world.add(ground(landRaisedAt(spots)), road());
  const landmarks = plantLandmarks(world, spots);
  plantTrees(world, spots, random);
  const drive = drivingVan(world);
  const floatBalloon = hotAirBalloon(sky);
  const drift = driftingClouds(sky);
  const fly = flyingMagpie(sky);
  const orbit = orbitingPhotos(scene, random);
  const talk = chatBubbles(scene);

  let spin = 0, held = false, speed = 0, lean = 0;
  const coast = () => { speed *= 0.94; spin += speed; lean *= 0.97; };

  const aimCamera = (view) => {
    const rise = view.tall ? 0.067 : 0.098;
    camera.position.set(view.px * 0.5, LOOK_AT.y + view.distance * rise + view.py * 0.3, view.distance);
    camera.lookAt(LOOK_AT);
  };

  return {
    scene, camera,
    grab() { held = true; speed = 0; },
    drop() { held = false; },
    drag(dx, dy) { speed = dx * 0.006; spin += speed; lean = clamp(lean + dy * 0.003, -0.35, 0.35); },
    update(time, progress, view) {
      if (!held && !view.still) coast();
      const around = span(progress, 0.35, 1), ring = span(progress, 2.1, 2.9);
      const chat = span(progress, 1.35, 1.9) * (1 - span(progress, 2.1, 2.5));
      sky.scale.setScalar(mix(1, 0.72, around));
      sky.position.y = mix(-0.95, -0.1, around);
      sky.rotation.x = 0.12 + lean;
      world.rotation.y = spin + Math.sin(time * 0.12) * 0.16 + progress * 1.1;
      aimCamera(view);
      drive(time);
      landmarks.boat.rotation.z = Math.sin(time * 1.6) * 0.08;
      landmarks.roo.position.y = Math.sin(time * 2.4) ** 2 * 0.12;
      floatBalloon(time);
      drift(time);
      fly(time);
      orbit(time, around, ring);
      talk(time, chat, view.tall);
    },
  };
}
