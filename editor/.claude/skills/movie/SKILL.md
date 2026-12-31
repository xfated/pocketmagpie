---
name: movie
description: The way from plan to finished draft for a short film or a music video. Use as soon as the brief's `director` is `movie`, beside the pitch, build-edit and judge-draft skills.
---

# The short film and music video flow

The other skills still say how to do each step. This one says what changes when the brief's `director` is `movie`: a short film or a music video that has to be engaging and catchy.

## 1. The story, agreed

Before any plan, agree on the story with the user and save it in the brief, in one pass too: [story.md](story.md).

## 2. Plan

- Read the visual idea that returns first: you can describe it in one sentence, and it grows each time. Then the form in the `movie-planner`'s plan: its rushes and rests, how many pictures each holds, its look and its material. When it could be drawn as a
  row of about equal shots, or when most of its joins are cuts between two rests, viewers will see joined clips, so have the plan made again before anything is built, unless
  the request or the example wants such a film and the plan says what else carries most of its length.
- Then read how it tells the agreed story: its beginning, its turn and its end. When you can't see one of them in the clips, or the plan tells
  another story, have it made again too.

## 3. Match it to the tools

- Go through the main moves with the pitch skill, section 2. A move means something in this film, so choose what makes it by
  that meaning, not by its name.
- A planned plain cut stays a plain cut. A made join stays made: when it can't be built, take the plan's easier way.
- In the pitch, `idea` holds the film in one sentence, and the `link` of a shot what its join carries over. A storyboard holds at most 48 shots. When the plan has more pictures, give
  every rest its own line and each rush a few of its pictures, and say in `see` how many it has. Build all of them from the plan.

## 4. Build in the order of what matters

1. The whole form at once, rough: every rush with all of its pictures and every rest, at their planned times, in the planned look.
2. The material, first in one rush, or where the plan wants it most. Make it as rich, as large and as changeable as the plan says, then carry it through the rest.
3. The strongest moment, and what makes room for it. Then the opening, its answer and the last picture.
4. Every frame of each rush: the pictures share what the plan says ties them, and none is an accident. Neighbours are about as bright as each other, with the material on them. If they
   flash, change the order, the grade or how the material moves, not the number of pictures.
5. Everything between. Check for every join that what should carry over really does: the last frame of a shot beside the first of the next.

When the shots are in place, look at the first, middle and last frame of each: whoever or whatever the shot is for is whole, with some room
around the head, unless the plan wants it to enter, leave or be seen in part. If not, crop with `pmag place` or choose other seconds.

Before any hard move, bring the shots into the light that the plan describes, as far from the camera's own colours as it says: match the grades on `pmag contact-sheet --grade`, add
the look, then compare all shots on `pmag frames --edit --count 48`, and each fast run with its own `--start` and `--end`. Correct those that fall out without a reason in the plan, then check that skin, the darks and the bright parts are as the plan describes them. Where it says nothing, skin looks
alive, the darks keep their shapes and the bright parts aren't burnt. When one shot falls out, correct that shot: weakening the look for its sake costs the whole film. A join looks right or wrong only in its final light.

When a stretch of rests doesn't hold, read [craft.md](craft.md), and change the shot, its length or its place before you add an effect.

When parts are built apart, put them together by their times in the video. Look at every frame around each seam for a repeat, a gap or a change of colour.

## 5. Check

judge-draft, with these differences:

- Judge the draft muted first: `pmag frames --draft --whole --json`. If these stills would pass for any travel video of the same clips, it isn't finished, however clean it is. Find the
  rush with too few pictures, the material that is thinner or the look that is weaker than planned, and build that again.
- Under `optional_notes`, hold `repeated`, `clip_returns`, `even_pace`, `plain_run` and `off_beat_cuts` against the plan. Change what it gives
  no reason for.
- Never more than three flashes within a second, whatever the plan says: the whole picture jumping to much brighter or
  darker and back. A run of short pictures that are about as bright as each other isn't one.
- A correction names the frames, what is wrong there, what a good version shows, and what already works and must stay. Compare each new
  version with the best one so far, side by side, and keep the better. After two corrections of the same thing without a gain, change the shot or the way it is made.
- Ask yourself, without the plan: what did I wonder, and when was I answered? Then check that every question the plan opens has its answer on
  screen, for as long as it was given.

## 6. The last look

Start a `movie-reviewer` when judge-draft would start a `reviewer`. Give it only this:

- the user's own words;
- the story they agreed to, and the goal: the brief's `goal` when there is one, and tell it that it comes from what they said after a
  draft, else the second line of the plan;
- the time and the name of each main move, as the user's comments or taste notes changed it, without what it means or why it is there;
- the name of the example, if the brief has one, with its `follow`, and the workflow's id when you work with `--workflow`.

Then:

- When it says "not yet", go back to the form, the look or the material that it names, and build that again before any small repair.
- Repair what it lists, worst first, and look yourself first at what it marks "check". A main move is repaired or built another way, never removed or
  swapped for a plain cut. What is under "Protect" stays as it is.
- Its one point about the idea is yours to decide. Follow it when the film gets stronger with the clips you have. Don't start the
  video over for it. If you leave it, tell the user in one line.
- When the brief has a `goal`, judge-draft's `goal.md` says how to go on. Without one, after the repairs, start one more `movie-reviewer`, tell it
  that it is the second look, and give it the first answer too. After a "not yet" it judges the whole film again, and if it still says
  "not yet", build once more what it names, and tell the user plainly what the film still lacks. Fix what is still broken, then show the
  draft. Two looks are enough. With a `goal`, the reviewer's `Goal` line decides, not the `Verdict`.
