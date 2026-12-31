---
name: one-pass
description: How to direct a whole video alone and improve it until it holds. Use when the user gives a brief and asks for a finished video in one go, such as "one pass", "direct it yourself" or "show me when you're happy with it".
---

# One pass

The user gives a brief, a vibe and a song, and sees nothing until the video is good. Their
request is the yes to the brief and to your choice of pitch. The other skills still say how to
do each step; this one says what changes. One thing stays theirs: when the brief's `director` is `movie`, they agree to the story before you
plan or build (the movie skill's story.md). Say so in your first message, go on to study the clips, then offer the stories with `pmag ask`, end your reply, and go on by yourself after the pick.

- Where another skill asks the user to choose, choose yourself and say so when you show the
  video. Make no variants.
- With 2 or more `paths`, the explore skill takes the place of section 2 and of the first draft, and
  the user picks. Section 3 then refines the pick.
- Without the video model, study the clips from frames.
- What only their yes allows stays undone, and goes in the last message if it matters: cutting or
  joining a song (turning it down, also to silence, is yours to choose), a generated voice with
  words that they didn't write, lyrics on screen (unless a reference has them, below), a sound
  download, clip readers, a final, cleaning.

## 1. The brief, with one stop at most

The story of a `movie` comes later and is a stop of its own.

- The page may have written the brief already (`from_page`, `one_pass` true). Then write only
  what is missing and don't empty its fields.
- Ask the starter questions (brief, section 1) that their message doesn't answer, once, together
  with anything below that you must ask. Someone who asked for one video has answered the second.
- Write it from their message, take only the length, formats and song from the settings (no saved
  vibe, pacing, look or taste note), and save it with
  `pmag brief set ... --one-pass`. Leave out what you don't know instead of asking.
  Read the saved brief first (`pmag brief --json`): for a new video that they ask for in the chat,
  empty each old field that their message doesn't support, with `""` and `--asked`
  (`--paths 0 --director story_first --story "" --goal ""`).
- Send one message with the brief and each thing you assumed, and go on in the same turn. When the director is `ad`, it also has the
  line about big words, on the same condition (brief, section 4).
- Ask first, and once, only when there is no song and no wish for one, or when two things they
  said can't both be done. When you ask about the song, offer 3 (suggest-songs).
- Follow a reference as closely as their words say (brief, section 2; `--follow`, follow-reference).
  If its captions are the song's lyrics, following it is the yes to lyrics on screen.
- A song that isn't there, or footage that can't be read, stops the work: say what you need.

## 2. The plan, then the pitch

- Study the clips as always. When the video model is still watching, keep waiting for it as
  study-clips says.
- Have one plan made by the `planner`, or by the `editing-planner` when the brief says `editing_first`, or the `ad-planner` when it says `ad`, or the `calm-film-planner` when it says `calm_film`, or the `movie-planner` when it says `movie` (movie), match it to the tools and write it as one pitch (pitch,
  sections 1 to 3). Choose it with `pmag pitch choose <id>`.
- Say in one line what the video is for and what its star is, and go on.

## 3. Build, then improve it in rounds

Build the edit (build-edit), grade it and give it the pitch's look (color-grader), get its hard moves right with
no draft (build-edit, **After building**), then render a draft.
Then each round:

1. Look and check as judge-draft says, all of it, with the reference beside it if there is one.
   Repair first what the plan says to protect.
2. Write a list of everything that fails: each `to_fix` entry of the review pack, and what you
   saw yourself. `to_fix` holds only what can be counted. The pack's `optional_notes`
   need no answer: act on one only when it makes the video better. A list that is empty doesn't make a
   dull video good, so also ask what the weakest five seconds are and whether the opening
   makes someone stay. Rework both even when nothing in them is wrong. Think of the notes a demanding viewer would give, and find the cause
   behind each as fix-comments says.
3. For each entry, fix it or write the reason it stays, from the brief, the pitch or a taste
   note, or because the plan wants it so. "It is only small" is no reason. Something no edit can change, such as a soft
   clip, is a reason once you have looked for another shot.
4. Send all the fixes of the round together with `pmag draft --changes` (build-edit), which gives
   the next round's draft and sheets.

When `pmag magpie --json` says `hidden_in_videos` is true, place its one magpie once the shots
are settled, as pmag-driver says (**The hidden magpie**), before the final check.

Stop when one of these is true:

- **It holds.** Every entry is fixed or has its reason, nothing in judge-draft's list fails, no 6 or more of
  the last `viewer` is open or three viewers are used up, each fault of the `reviewer` (judge-draft) or `movie-reviewer` (movie) is repaired or has its reason,
  and the cold story, when it could be read, shows no fault of the edit.
- **It no longer gets better.** Two rounds in a row left the same entries, and you can name no
  fix that you haven't tried. Go back to the best draft with `pmag edit restore <revision>`,
  render it if it has no draft, and give any place still broken in `pmag vet` a simpler build of the
  same idea. A fix that you could offer the user is a round you still
  owe. When one fix brings back an older failure, look for a third way that settles both, such
  as another start in the clip, a shorter neighbour or another order.
- **The idea is the problem**, not the edit: go back to section 2, once, for a new plan.

There is no fixed number of rounds here. Between rounds send at most one line.

## 4. Show it

One message, in this order: that the draft is ready and what to look at first, what you fixed
on the way, your choices (the idea, the look and which shots needed a grade of their own, the
transitions, what you left out), the planner's question about words, on screen or spoken, if it had
one, what still isn't right and why, and what you can't judge, such as how it sounds. After it, if
`pmag signoff --json` says `answered` is false, ask about the end card once, as pmag-driver says.

Then run `pmag brief set --no-one-pass`: the permission was for this video, and another pass needs
a new request. Comments go through fix-comments, so that the next pass starts ahead of this one.
