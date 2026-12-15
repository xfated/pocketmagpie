/** The Activity screen: every command, by whom, and what came of it. */

import { $, ask, day, draw, el, time, why } from "./common.js";

const WHO = { "you-ui": "You, here", "you-terminal": "You, in a terminal", claude: "Claude" };
let shown = [];

export async function refresh() {
  const found = await ask("/api/activity");
  if (found) show(found.commands);
  return Boolean(found);
}

$("changes-only").addEventListener("change", () => show(shown));

function show(commands) {
  shown = commands;
  const short = $("changes-only").checked;
  const rows = commands.filter(
    ({ changed, result }) => !short || Object.keys(changed).length || result !== "ok",
  );
  draw($("commands"), rows, () =>
    rows.length ? [table(rows)] : [el("p", { className: "quiet" }, "Nothing here yet.")],
  );
}

function table(rows) {
  // Sweden writes dates as 2027-03-04, which is what `day` reads.
  const days = Map.groupBy(rows, ({ at }) => day(new Date(at).toLocaleDateString("sv")));
  return el(
    "table",
    {},
    ...[...days].map(([name, commands]) =>
      el(
        "tbody",
        {},
        el("tr", {}, el("th", { colSpan: 4, scope: "rowgroup" }, name)),
        ...commands.map(row),
      ),
    ),
  );
}

function row({ at, seconds, actor, command, changed, result }) {
  const names = Object.keys(changed);
  const more = names.length > 3 ? ` and ${names.length - 3} more` : "";
  const ok = result === "ok";
  return el(
    "tr",
    {},
    el("td", {}, time(at)),
    el("td", {}, el("span", { className: `who ${actor}` }, WHO[actor] ?? actor)),
    el(
      "td",
      {},
      el("code", {}, `pmag ${command}`),
      names.length > 0 &&
        el("div", { className: "quiet" }, `Changed ${names.slice(0, 3).join(", ")}${more}`),
      !ok && el("div", { className: "failed" }, why(result)),
    ),
    el("td", { className: "quiet" }, `${ok ? "Done" : "Not done"}, ${took(seconds)}`),
  );
}

const took = (seconds) =>
  seconds < 60 ? `${seconds.toFixed(1)} s` : `${Math.round(seconds / 60)} min`;
