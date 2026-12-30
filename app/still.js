import { stillAt } from "./common.js";

const middleOfBestPart = (scene) => {
  const moment = scene.moments[0];
  const [start, end] = scene.part ?? (moment ? [moment.start, moment.end] : [0, scene.length ?? 0]);
  return (start + end) / 2;
};

export const stillAddress = (scene) => stillAt(scene.id, middleOfBestPart(scene).toFixed(1));

export const stillOf = (scene) => (scene.proxy ? stillAddress(scene) : `/thumbnail/${scene.id}`);

export function showStill(picture, scene) {
  if (scene.kind === "photo" && !scene.proxy) return;
  const wanted = stillOf(scene);
  if (picture.wanted === wanted) return;
  picture.wanted = wanted;
  picture.onerror = () => {
    picture.onerror = null;
    picture.src = `/thumbnail/${scene.id}`;
  };
  picture.src = wanted;
}
