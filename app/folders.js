import { $, askAndWait, draw, el, openRecent, say } from "./common.js";

let others = [];
let after = () => {};

export function remember({ folder, recent }, reopen) {
  after = reopen;
  others = recent.filter((path) => path !== folder);
  draw($("folders"), others, () => [
    ...others.map((path) =>
      el("button", { role: "menuitem", title: path, onclick: () => openRecent(path) }, path.split("/").pop()),
    ),
    el("button", { role: "menuitem", className: "another", onclick: another }, "Another folder…"),
  ]);
  if (!others.length) close();
}

async function another() {
  close();
  say("Choose a folder in the dialog.");
  if (await askAndWait("/api/folder/choose", {})) after();
}

function close() {
  $("folders").hidden = true;
  $("choose").setAttribute("aria-expanded", "false");
}

function toggle() {
  const open = $("folders").hidden;
  $("folders").hidden = !open;
  $("choose").setAttribute("aria-expanded", String(open));
  if (open) $("folders").querySelector("button")?.focus();
}

$("choose").addEventListener("click", () => (others.length ? toggle() : another()));
document.addEventListener("keydown", ({ key }) => {
  if (key === "Escape" && !$("folders").hidden) {
    close();
    $("choose").focus();
  }
});
document.addEventListener("click", ({ target }) => {
  if (!target.closest(".menu-wrap")) close();
});
