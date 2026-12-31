import { clock, span } from "./common.js";

export const WHOLE_VIDEO = "whole_video";
const SAME_MOMENT_SECONDS = 0.01;
const SHORTEST_SPAN_SECONDS = 0.2;

export const isWhole = ({ part }) => part === WHOLE_VIDEO;
export const isSameMoment = (one, other) => Math.abs(one - other) < SAME_MOMENT_SECONDS;
export const timesOf = ({ start, end }) => (end === null ? clock(start) : span(start, end));
const isSpot = ({ x }) => typeof x === "number";

export const momentOn = ({ draft: { name, number, alternative, revision, format }, at }) => ({
  draft: { name, number, alternative, revision, format },
  at,
  from: null,
  part: null,
  called: null,
  spot: null,
  editing: null,
});

export const wholeOf = (screen) => ({ ...momentOn(screen), part: WHOLE_VIDEO });

export function noteOn(screen, note, called) {
  const { start, end, part = null, x, y, format, alternative, revision } = note;
  const moment = isWhole(note) ? wholeOf(screen) : momentOn(screen);
  const onItsOwnDraft = { ...moment, draft: { ...moment.draft, alternative, revision }, editing: note };
  if (isWhole(note)) return onItsOwnDraft;
  return {
    ...onItsOwnDraft,
    at: end ?? start,
    from: end === null ? null : start,
    part,
    called,
    spot: isSpot(note) ? { x, y, format } : null,
  };
}

export function movedTo(subject, at, isPartOn) {
  if (isSameMoment(subject.at, at)) return subject;
  const { part, called } = isPartOn(subject.part, at) ? subject : { part: null, called: null };
  return { ...subject, at, spot: null, part, called };
}

export const spanOf = ({ from, at }) => (from === null ? null : [Math.min(from, at), Math.max(from, at)]);
export const isTooShort = ([start, end]) => end - start <= SHORTEST_SPAN_SECONDS;

export function toSave(subject) {
  const { draft, at, part, spot, editing } = subject;
  const { alternative, revision } = draft;
  const marked = spanOf(subject) ?? [at, at];
  const end = isTooShort(marked) ? null : marked[1];
  return { alternative, revision, part, replaces: editing?.id, start: marked[0], end, spot };
}

export function isLoveOf({ draft, part, from, spot, at }) {
  const isPlainMoment = !spot && from === null;
  return (note) =>
    note.loved &&
    note.alternative === draft.alternative &&
    note.revision === draft.revision &&
    (note.part ?? null) === part &&
    (part !== null || (isPlainMoment && !isSpot(note) && note.end === null && isSameMoment(note.start, at)));
}

export function titleOf(subject) {
  if (isWhole(subject)) return "Your note on the whole video";
  const marked = spanOf(subject);
  const time = marked ? span(...marked) : clock(subject.at);
  if (subject.called) return `Your note on ${subject.called}, ${time}`;
  return `Your note ${marked ? "from" : "at"} ${time}`;
}
