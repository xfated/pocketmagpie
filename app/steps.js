export const STEPS = [
  ["clips", "Clips", "#clips"],
  ["scenes", "Scenes", "#scenes"],
  ["idea", "Idea", "#wishes"],
  ["draft", "Draft", "#watch"],
  ["export", "Export", "#finished"],
];

const UNDER_WAY = ["queued", "running"];

export const isUnderWay = (project, step) => project.jobs.some((job) => job.step === step && UNDER_WAY.includes(job.state));

export function readySteps(project) {
  const hasReadyClip = project.clips.ready > 0;
  const hasVideo = project.videos.length > 0;
  return {
    clips: true,
    scenes: hasReadyClip,
    idea: hasReadyClip || hasVideo,
    draft: project.videos.some(({ final }) => !final) || Boolean(project.cut) || isUnderWay(project, "draft"),
    export: hasVideo || isUnderWay(project, "final"),
  };
}
