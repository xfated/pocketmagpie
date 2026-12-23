---
name: one-pass
description: How to direct a whole video alone and improve it until it holds. Use when the user gives a brief and asks for a finished video in one go, such as "one pass", "direct it yourself" or "show me when you're happy with it".
---

# One pass

The user gives a brief, a vibe and a song, and sees nothing until the video is good. Their
request is the yes to the brief and to your choice of pitch. The other skills still say how to
do each step; this one says what changes:

- Where another skill asks the user to choose, choose yourself and say so when you show the
  video. Make no variants.
- Without the video model, study the clips from frames.
- What only their yes allows stays undone, and goes in the last message if it matters: cutting
  or joining a song, lyrics on screen (unless a reference has them, below), a sound download, clip readers, a final, cleaning.

## 1. The brief, without a stop

- Write it from their message, their taste notes and the settings, and save it with
  `pmag brief set ... --one-pass`. Leave out what you don't know instead of asking.
  Read the saved brief first (`pmag brief --json`): for a new video, empty each old field that
  their message doesn't support, with `""`.
- Send one message with the brief and each thing you assumed, and go on in the same turn.
- Ask first, and once, only when there is no song and no wish for one, or when two things they
  said can't both be done. When you ask about the song, offer 3 (suggest-songs).
- With a reference, follow it closely (follow-reference) and save that in `--from-reference`.
  If its captions are the song's lyrics, following it is the yes to lyrics on screen.
- A song that isn't there, or footage that can't be read, stops the work: say what you need.

## 2. The pitch, chosen by you

- Study the clips as always. When the video model is still watching, keep waiting for it as
  study-clips says.
- Write two pitches that really differ, compare each with the brief and every taste note, and
  choose with `pmag pitch choose <id>`. The other one stays for the user.
- Choose the thread first (craft), then the few links that carry it, each for the two shots it
  joins, and write them as motifs. Different links are fine while they carry the same thread. The
  same job gets the same transition with the same settings through the whole video.
- Before you choose, find the longest run of plain cuts and the weakest third of each pitch, and
  give them an idea as good as the best one. Then ask what a bolder editor would have done with
  these clips, and take it when the tools can do it. A calm brief is no reason for a dull edit.
- The vibe sets the pace. A calm vibe holds its shots and a punchy one cuts fast, and both
  still turn with the song.
- Say in one line which you chose and why, and go on.

## 3. Build, then improve it in rounds

Build the edit (build-edit), grade it and give it the pitch's look (grade), then render a draft.
Then each round:

1. Look and check as judge-draft says, all of it, with the reference beside it if there is one.
2. Write a list of everything that fails: each `to_fix` entry of the review pack, and what you
   saw yourself. `to_fix` holds only what can be counted. A list that is empty doesn't make a
   dull video good, so also ask what the weakest five seconds are, whether the opening
   makes someone stay, and whether the last third has an idea of its own. Rework that part, even
   when nothing in it is wrong. Think of the notes a demanding viewer would give, and find the cause
   behind each as fix-comments says.
3. For each entry, fix it or write the reason it stays, from the brief, the pitch or a taste
   note. "It is only small" is no reason. Something no edit can change, such as a soft
   clip, is a reason once you have looked for another shot.
4. Change the edit, render, and run the review pack again.

When `pmag magpie --json` says `hidden_in_videos` is true, place its one magpie once the shots
are settled, as pmag-driver says (**The hidden magpie**), before the final check.

Stop when one of these is true:

- **It holds.** Every entry is fixed or has its reason, nothing in judge-draft's list fails,
  and the cold story, when it could be read, shows no fault of the edit.
- **It no longer gets better.** Two rounds in a row left the same entries, and you can name no
  fix that you haven't tried. Go back to the best draft with `pmag edit restore <revision>`,
  render it if it has no draft, and look for another way to do the same job at any place still bad in
  `pmag vet`: another recipe, another shot, another moment. Only when that fails too does it get
  a plain cut. A fix that you could offer the user is a round you still
  owe. When one fix brings back an older failure, look for a third way that settles both, such
  as another start in the clip, a shorter neighbour or another order.
- **The idea is the problem**, not the edit: choose the other pitch, or write a new one, once,
  and start this part again.

There is no fixed number of rounds here. Between rounds send at most one line.

## 4. Show it

One message, in this order: that the draft is ready and what to look at first, what you fixed
on the way, your choices (the idea, the look and which shots needed a grade of their own, the transitions, what you left out), what still isn't right
and why, and what you can't judge, such as how it sounds. After it, if `pmag signoff --json`
says `answered` is false, ask about the end card once, as pmag-driver says.

Then run `pmag brief set --no-one-pass`: the permission was for this video, and another pass needs
a new request. Comments go through fix-comments, so that the next pass starts ahead of this one.
