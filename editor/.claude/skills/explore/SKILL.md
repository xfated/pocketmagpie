---
name: explore
description: Several different videos from the same clips, each planned and built by a fresh subagent on its own workflow as a rough draft, for the user to pick one. Use whenever the brief's `paths` is 2 or more, and when the user asks for more ideas to look at.
---

# Exploring paths

A path is one idea with its rough draft, on a workflow of its own. The user picks by watching, and
only the path they pick is refined. Nobody who makes a path sees the work on another one: that
is what keeps the ideas different.

How many paths there are is the user's choice for each project, and is asked with the brief
(brief, section 1). With 1, use the pitch skill instead.

## 1. One plan for each path

- The brief is confirmed, the clips are studied, and the song, length and format are set. When its `director` is `movie`, the user has agreed to
  the story too (the movie skill's story.md).
- Start one `planner`, or `editing-planner` when the brief's `director` is `editing_first`, or `ad-planner` when it is `ad`, or `calm-film-planner` when it is `calm_film`, or `movie-planner` when it is `movie`, for each path, one after the other (pitch, section 1). Each path can follow an
  inspiration video more or less closely: tell the planner how closely its own does.

Send the user the ideas in one message, a name and one sentence each, and go on without
waiting for an answer.

## 2. A workflow and a builder for each path

- Name the workflow you are on after the first plan (`pmag workflow rename`). Make one for each other
  plan with `pmag workflow new "<the plan's title>" --copy --stay --json`, before anything is built. Its
  `workflow.id` is what goes after `--workflow`.
- Where the paths follow the inspiration video differently, save it on each workflow:
  `pmag --workflow <id> brief set --follow <feel, scenes or exactly>`.
- Where the paths tell different stories (the movie skill's story.md), save each on its own workflow too, also the one you are on:
  `pmag --workflow <id> brief set --story "..."`.
- Start one `builder` for each path, all in one message, so that they work side by side. Each message
  holds the workflow's id, the plan's id and the user's own words, and nothing about the other
  paths. When there is little memory, start them one after the other.
- Don't render or build yourself while they work.

## 3. The user picks

First run `pmag --workflow <id> brief set --paths 1` for each of these workflows, the one you are on too:
opened later, each is a video of its own to refine, not a project to explore again.

Show all the drafts in one message: the name of each workflow, its idea in a sentence, what its draft does
best, what is still rough, and its planner's question about words, on screen or spoken, if it had one. Say
that they are rough drafts, that the page's workflow menu opens each one, and which you would pick and why.
Then stop, also in one pass: the pick is theirs.

- They pick one: `pmag workflow switch <id>`, and go on in section 4. When the `note` of the switch
  says that this conversation stays on its workflow, put `--workflow <id>` in every command from
  here on.
- They like parts of two: a new plan that mixes them, on a new workflow, built the same way. Give the
  planner the sentences of both, and the user's words on what to keep.
- None of them: ask what was missing, and start again with their answer in the planners' messages.

Leave the other workflows as they are. The user can come back to them.

## 4. Refine the pick

Read its plan (`pmag plan show <plan id> --json`, with the new id if the builder reports one) and the
builder's list of what to fix first. Then improve it in rounds as the one-pass skill says in section 3,
starting with that list, until it holds. Add the sounds that the plan names for its joins: the rough draft has none. The idea stays the one they picked: make it cleaner, and don't
make it another video.
