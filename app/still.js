import { stillAt } from "./common.js";

export const fileOf = (scene) => scene.id.split("@")[0];

const middleOfBestPart = ({ start = 0, length, end = length ?? 0, parts, moments }) => {
  const [from, to] = parts[0] ?? (moments[0] ? [moments[0].start, moments[0].end] : [start, end]);
  return (Math.max(from, start) + Math.min(to, end)) / 2;
};

export const stillAddress = (scene) => stillAt(fileOf(scene), middleOfBestPart(scene).toFixed(1));

export const isPhoto = (scene) => scene.kind === "photo";

export const stillOf = (scene) => (scene.proxy ? stillAddress(scene) : `/thumbnail/${fileOf(scene)}`);

export function showStill(picture, scene) {
  if (isPhoto(scene) && !scene.proxy) return;
  const wanted = stillOf(scene);
  if (picture.wanted === wanted) return;
  picture.wanted = wanted;
  picture.onerror = () => {
    picture.onerror = () => picture.removeAttribute("src");
    picture.src = `/thumbnail/${fileOf(scene)}`;
  };
  picture.src = wanted;
}
