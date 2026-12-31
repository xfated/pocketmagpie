export const STARTING_IDEAS = [
  ["Cinematic", "Like a film. Deep colours, dark shadows, glowing light. Slow wide shots, the best view last."],
  ["Fast and fun", "Full of energy. Only the best moments, quick and on the beat. Open with the most surprising one."],
  ["Morning to night", "Tell it like one day, from waking up to the last light. Keep the small moments between the sights."],
  ["All about us", "It's about the people. Faces, laughs and hugs first, places second."],
  ["Soft memories", "Gentle and nostalgic, like looking back years later. Quiet moments, warm light, no rush."],
  ["The funny side", "Keep the wobbles, wrong turns and silly faces. Playful, and end on the funniest one."],
  ["Food and details", "The small things that made the place. Food, streets and signs, up close, one after another."],
];

const isStartingIdea = (words) => STARTING_IDEAS.some(([, idea]) => idea === words);

export function wishAfterTapping({ wish, replaced }, idea) {
  const own = isStartingIdea(wish) ? replaced : wish || replaced;
  return { wish: idea === wish ? own : idea, replaced: own };
}

export const hasWordsToBringBack = ({ wish, replaced }) => replaced.trim() !== "" && replaced.trim() !== wish.trim();

export const wishAfterBringingBack = ({ wish, replaced }) => ({
  wish: replaced,
  replaced: isStartingIdea(wish) ? "" : wish,
});
