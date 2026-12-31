const wholeClip = (clip) => ({ ...clip, start: 0, end: clip.scenes.at(-1).end, several: false, id: `${clip.id}@0` });

export const tilesOf = (clips, whole) =>
  clips.flatMap((clip) =>
    whole.has(clip.id)
      ? [wholeClip(clip)]
      : clip.scenes.map((scene) => ({ ...clip, ...scene, id: `${clip.id}@${scene.start}`, several: clip.scenes.length > 1 })),
  );
