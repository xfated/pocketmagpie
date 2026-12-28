---
name: movie
description: The way from plan to finished draft for a video in the style of a short film, a movie or a music video. Use as soon as the brief's `director` is `movie`, beside the pitch, build-edit and judge-draft skills.
---

# The movie flow

The other skills still say how to do each step. This one says what changes when the brief's `director` is `movie`.

## 1. Plan

- Read the fourth line of the `movie-planner`'s plan first: what opens and what answers. That pair is the film. When you can't see both halves in the clips, have
  the plan made again before anything is built.

## 2. Match it to the tools

- Go through the main moves with the pitch skill, section 2. A move means something in this film, so choose what makes it by
  that meaning, not by its name.
- A planned plain cut stays a plain cut. A made join stays made: when it can't be built, take the plan's easier way.
- In the pitch, `idea` holds the film in one sentence, and the `link` of a shot what its join carries over.

## 3. Build in the order of what matters

1. The opening and its answer, the last picture, and the longest hold, at their planned times.
2. The strongest moment, and what makes room for it.
3. The fast runs. Look at every frame of a run: each picture is whole, and they share what the plan says ties them.
4. Everything between. Check for every join that what should carry over really does: the last frame of a shot beside the first of the next.

When the shots are in place, look at the first, middle and last frame of each: whoever or whatever the shot is for is whole, with some room
around the head, unless the plan wants it to enter, leave or be seen in part. If not, crop with `pmag place` or choose other seconds.

Then, before any hard move, bring the shots into the light that the plan describes: match the grades on `pmag contact-sheet --grade`, add
the look, then compare all shots on `pmag frames --edit --count 48`, and each fast run with its own `--start` and `--end`. Correct those that fall out without a reason in the plan, then check that skin looks alive, the darks
keep their shapes and the bright parts aren't burnt. A join looks right or wrong only in its final light.

When a stretch doesn't hold, change the shot, its length or its place before you add an effect.

When parts are built apart, put them together by their times in the video. Look at every frame around each seam for a repeat, a gap or a change of colour.

## 4. Check

judge-draft, with these differences:

- Under `optional_notes`, hold `repeated`, `clip_returns`, `even_pace`, `plain_run` and `off_beat_cuts` against the plan. Change what it gives
  no reason for.
- Never more than three flashes within a second, whatever the plan says: the whole picture jumping to much brighter or
  darker and back. A run of short pictures that are about as bright as each other isn't one.
- A correction names the frames, what is wrong there, what a good version shows, and what already works and must stay. Compare each new
  version with the best one so far, side by side, and keep the better. After two corrections of the same thing without a gain, change the shot or the way it is made.
- Ask yourself, without the plan: what did I wonder, and when was I answered? Then check that every question the plan opens has its answer on
  screen, for as long as it was given.

## 5. The last look

Start a `movie-reviewer` when judge-draft would start a `reviewer`. Give it only this:

- the user's own words;
- the goal, which is the second line of the plan;
- the time and the name of each main move, as the user's comments or taste notes changed it, without what it means or why it is there;
- the name of the example, if the brief has one, with its `follow`, and the workflow's id when you work with `--workflow`.

Then:

- Repair what it lists, worst first, and look yourself first at what it marks "check". A main move is repaired or built another way, never removed or
  swapped for a plain cut. What is under "Protect" stays as it is.
- Its one point about the idea is yours to decide. Follow it when the film gets stronger with the clips you have. Don't start the
  video over for it. If you leave it, tell the user in one line.
- After the repairs, start one more `movie-reviewer`, tell it that it is the second look, and give it the first answer too. Fix what is still broken,
  then show the draft. Two looks are enough.
