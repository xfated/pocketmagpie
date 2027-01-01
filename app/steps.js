export const STEPS = [
  ["clips", "Clips", "#clips"],
  ["scenes", "Scenes", "#scenes"],
  ["idea", "Idea", "#wishes"],
  ["draft", "Draft", "#watch"],
  ["export", "Export", "#finished"],
];

const UNDER_WAY = ["queued", "running"];

export const isUnderWay = (project, step) => project.jobs.some((job) => job.step === step && UNDER_WAY.includes(job.state));

export const readyWhen = ({ hasReadyClip, hasVideo, hasDraft, hasCut, isMakingDraft = false, isMakingFinal = false }) => ({
  clips: true,
  scenes: hasReadyClip,
  idea: hasReadyClip || hasVideo,
  draft: hasDraft || hasCut || isMakingDraft,
  export: hasVideo || isMakingFinal,
});

export const readySteps = (project) =>
  readyWhen({
    hasReadyClip: project.clips.ready > 0,
    hasVideo: project.videos.length > 0,
    hasDraft: project.videos.some(({ final }) => !final),
    hasCut: Boolean(project.cut),
    isMakingDraft: isUnderWay(project, "draft"),
    isMakingFinal: isUnderWay(project, "final"),
  });

// WITH_BARS in pocketmagpie/render.py: change both together.
export const WITH_BARS = /_with_bars$/;

export const newestMade = (videos) => videos.find(({ format }) => !WITH_BARS.test(format));

export const ideasToPick = (pitches) =>
  pitches.some(({ state }) => state === "chosen") ? [] : pitches.filter(({ state }) => state === "open");
