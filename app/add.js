import { ask, askAndWait, button, clock, el, inShownPlace, named, post, refreshNow, say, shownFolder } from "./common.js";
import { lookAndSay } from "./notices.js";
import { openSheet } from "./sheet.js";
import { listUsed, openPick } from "./used-songs.js";

const CHOOSE = "Choose it in the window on your Mac.";
const DROPPED = "A dropped file isn’t added. Choose it here.";

export async function openAdd(hint, { songAndInspo = false } = {}) {
  let [project, used] = await Promise.all([ask("/api/project"), listUsed()]);
  if (!project) return;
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
  function fill(found) {
    project = found;
    const { song, references } = found;
    const inspo = Array.isArray(references) ? references : [];
    const names = inspo.map((each) => named(each.name));
    rows.replaceChildren(
      el(
        "ul",
        { className: "list" },
        entry("A song", song?.kept ? songInUse(song) : "Any music file", () => run("/api/song/add", CHOOSE)),
        usedEntry(),
        entry("An inspo video", names.length ? `In use: ${names.join(", ")}` : "Claude follows its pace, text and cuts", () =>
          run("/api/inspo/add", CHOOSE),
        ),
        ...inspo.map((each, at) =>
          entry(`The song from ${names[at]}`, "Use it for yours", () =>
            run("/api/song/from-inspo", "Taking the song.", { name: each.name }),
          ),
        ),
        !songAndInspo && entry("More clips", "From this Mac", showClips),
      ),
    );
  }
  function usedEntry() {
    if (!used) {
      return entry("A song you’ve used", "They couldn’t be loaded. Press to try again.", async () => {
        used = await listUsed();
        fill(project);
        rows.querySelectorAll("button")[1].focus({ preventScroll: true });
      });
    }
    const others = used.filter((song) => !song.in_project);
    return others.length ? entry("A song you’ve used", "From videos you’ve made", () => openPick(others, taken)) : null;
  }
  const [name, title] = songAndInspo ? ["song-and-inspo", "Song and inspo"] : ["add", "Add to this trip"];
  const show = () => openSheet(hint ? "add-dropped" : name, title, null, () => [hint && el("p", {}, hint), rows, look]);
  async function taken({ title, seconds }) {
    const [now, songs] = await Promise.all([ask("/api/project"), listUsed()]);
    used = songs;
    if (now) fill(now);
    show();
    rows.querySelector("button").focus({ preventScroll: true });
    const next = now?.videos?.length === 0 ? "Your first draft will play it." : "Make a new draft to hear it.";
    say(`“${title}” is in use. It’s ${clock(seconds)} long. For a longer video, add the whole song. ${next}`);
    refreshNow();
  }
  fill(project);
  show();
}

const songInUse = ({ kept, title, length }) =>
  `${title ?? named(kept)} is in use${length ? `, ${clock(length)} long` : ""}`;

const carriesFiles = ({ dataTransfer }) => dataTransfer?.types.includes("Files");

window.addEventListener("dragover", (event) => carriesFiles(event) && event.preventDefault());
window.addEventListener("drop", (event) => {
  if (!carriesFiles(event)) return;
  event.preventDefault();
  if (shownFolder()) openAdd(DROPPED);
});
