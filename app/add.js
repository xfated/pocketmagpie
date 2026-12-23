import { ask, askAndWait, button, el, named, post, refreshNow, say, shownFolder, whileBusy } from "./common.js";
import { prepare } from "./notices.js";
import { openSheet } from "./sheet.js";

const CHOOSE = "Choose it in the window on your Mac.";
const DROPPED = "A dropped file isn’t added. Choose it here.";

export async function openAdd(hint) {
  const project = await ask("/api/project");
  if (!project) return;
  const rows = el("div", { className: "more" });
  const run = async (path, busy, what = {}) => {
    say(busy);
    const done = await askAndWait(path, { folder: shownFolder(), ...what });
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
  const look = button("go", "Look for new clips", () =>
    whileBusy([look], async () => {
      say("Looking. This can take a few minutes, and you can close this.");
      if (await prepare()) say("Your new clips are in Scenes.");
    }),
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
