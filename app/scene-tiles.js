export const wholeClip = (clip) => ({ ...clip, start: 0, end: clip.scenes.at(-1).end, several: false });

function sceneTiles(clip) {
  const several = clip.scenes.length > 1;
  return clip.scenes.map((scene) => ({ ...clip, ...scene, id: several ? `${clip.id}@${scene.start}` : clip.id, several }));
}

export const tilesOf = (clips, whole) => clips.flatMap((clip) => (whole.has(clip.id) ? [wholeClip(clip)] : sceneTiles(clip)));
