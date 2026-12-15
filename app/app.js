const $ = (id) => document.getElementById(id);

/** Ask the server, and show its one-line explanation if it can't do it. */
async function ask(path, method = "GET") {
  $("message").textContent = "";
  try {
    const answer = await fetch(path, { method });
    const result = await answer.json();
    if (answer.ok) return result;
    $("message").textContent = result.error;
  } catch {
    $("message").textContent = "The app isn't running. Fix: pmag app, then reload.";
  }
}

function show(result) {
  if (result) $("folder").textContent = result.folder ?? "No folder is open";
}

$("choose").addEventListener("click", async () => {
  $("choose").disabled = true;
  show(await ask("/api/folder/choose", "POST"));
  $("choose").disabled = false;
});

show(await ask("/api/folder"));
