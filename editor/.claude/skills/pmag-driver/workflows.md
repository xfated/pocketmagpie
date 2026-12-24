# Workflows

A folder can hold several videos from the same clips, one workflow each. A workflow has its own brief
(with the reference it follows), song, settings, pitches, comments, cut and drafts.

- When the user asks for a second, different video, such as a couple's story and then a grand
  scenic one, offer a new workflow (`pmag workflow new <name> --json`). Keep pitches for ideas
  inside one direction. `--copy` starts it from the workflow you are working on (`yours`).
- Notes, moments, shots, proxies and references are shared and ready at once. Don't watch clips
  again.
- With more than one workflow, start each new request with `pmag workflow --json`. The request is
  about the workflow the user is on (`current`) unless they name another. When that workflow's `yours`
  is false, run `pmag workflow switch <name>`, after any running work of yours is done.
- `pmag --workflow <id> <command>` works on another workflow in that one command. The `builder`
  subagents of the explore skill work this way, side by side. Two workflows can render at the same
  time (`health.renders_at_once`), and the next draft waits up to four minutes for its turn.
- Never carry the song, inspiration or brief of one workflow into another unless asked.
- Say the workflow's name when you report.
- Remove a workflow only on the user's words. Removing deletes nothing, and `pmag workflow restore`
  brings it back.
