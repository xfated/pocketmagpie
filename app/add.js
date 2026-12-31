import { ask, askAndWait, button, el, inShownPlace, named, post, refreshNow, say, shownFolder } from "./common.js";
import { lookAndSay } from "./notices.js";
import { openSheet } from "./sheet.js";
import { listUsed, openPick } from "./used-songs.js";

const CHOOSE = "Choose it in the window on your Mac.";
const DROPPED = "A dropped file isn’t added. Choose it here.";

export async function openAdd(hint) {
  const [project, used = []] = await Promise.all([ask("/api/project"), listUsed()]);
  if (!project) return;
  const others = used.filter((song) => !song.in_project);
  const rows = el("div", { className: "more" });
  const run = async (path, busy, what = {}) => {
    say(busy);
    const done = await askAndWait(path, inShownPlace(what));
    if (!done) return;
    if (done.added === false) return say("");
    say("Done.");
    const now = await ask("/api/project");
    if (now) fill(now);
    refreshNow();
  };
  const showClips = async () => {
    if (!(await post("/api/clips/show"))) return;
    say("Put the new clips in the folder that opened, then look for them.");
    look.hidden = false;
  };
  const look = button("go", "Look for new clips", (event) =>
    lookAndSay(event, "Looking. This can take a few minutes, and you can close this."),
  );
  look.hidden = true;
  const entry = (title, text, onclick) =>
    el("li", {}, el("button", { type: "button", onclick }, el("span", {}, el("b", {}, title), el("small", {}, text))));
  function fill({ song, references }) {
    const inspo = Array.isArray(references) ? references : [];
    const names = inspo.map((each) => named(each.name));
    rows.replaceChildren(
      el(
        "ul",
        { className: "list" },
        entry("A song", song?.kept ? `${named(song.kept)} is in use` : "Any music file", () =>
          run("/api/song/add", CHOOSE),
        ),
        ...(others.length ? [entry("A song you’ve used", "From your earlier videos", () => openPick(others))] : []),
        entry("An inspo video", names.length ? `In use: ${names.join(", ")}` : "Claude follows its pace, text and cuts", () =>
          run("/api/inspo/add", CHOOSE),
        ),
        ...inspo.map((each, at) =>
          entry(`The song from ${names[at]}`, "Use it for yours", () =>
            run("/api/song/from-inspo", "Taking the song.", { name: each.name }),
          ),
        ),
        entry("More clips", "From this Mac", showClips),
      ),
    );
  }
  fill(project);
  openSheet(hint ? "add-dropped" : "add", "Add to this trip", null, () => [hint && el("p", {}, hint), rows, look]);
}

const carriesFiles = ({ dataTransfer }) => dataTransfer?.types.includes("Files");

window.addEventListener("dragover", (event) => carriesFiles(event) && event.preventDefault());
window.addEventListener("drop", (event) => {
  if (!carriesFiles(event)) return;
  event.preventDefault();
  if (shownFolder()) openAdd(DROPPED);
});
