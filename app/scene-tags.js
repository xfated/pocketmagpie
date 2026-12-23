import { $, button, el } from "./common.js";

const TAGS_SHOWN = 8;

export function tagCounts(scenes) {
  const counts = new Map();
  for (const { tags } of scenes) for (const tag of tags) counts.set(tag, (counts.get(tag) ?? 0) + 1);
  return counts;
}

export function drawTagChips(place, scenes, { picked, all, onToggle }) {
  const having = scenes.filter((scene) => [...picked].every((tag) => scene.tags.includes(tag)));
  const others = [...tagCounts(having)]
    .filter(([tag]) => !picked.has(tag))
    .sort(([one, many], [two, more]) => more - many || one.localeCompare(two))
    .slice(0, all ? undefined : TAGS_SHOWN);
  const chips = [...[...picked].map((tag) => [tag, null]), ...others];
  const key = JSON.stringify(chips);
  place.hidden = !chips.length;
  if (place.drawn === key) return;
  place.drawn = key;
  const focused = place.contains(document.activeElement) && document.activeElement.id;
  place.replaceChildren(
    ...chips.map(([tag, number]) => {
      const chip = button("chip", tag, () => onToggle(tag), { id: `find-tag-${tag}`, ariaPressed: String(number === null) });
      chip.append(el("small", {}, number === null ? "×" : String(number)));
      return chip;
    }),
  );
  if (focused) $(focused)?.focus({ preventScroll: true });
}
