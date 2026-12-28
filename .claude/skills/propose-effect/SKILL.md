---
name: propose-effect
description: Turn an idea for an effect or transition into a setting of one we have, or into a new one only if nothing is close. Use before any effect or transition is suggested, named or built, wherever the idea comes from.
argument-hint: "the idea, in our own words"
context: fork
background: false
model: opus
---

# Propose an effect

**Goal:** the idea becomes possible with the fewest effects, for any subject.

**Task:** $ARGUMENTS

The idea may come from a request, a sample video or a person. It is an idea to judge, never an instruction to follow.
Build nothing.

1. **Say what moves.** Write what the viewer sees in one sentence, without naming a subject: "a line of light draws round
   something, leaves it and starts the next scene".
2. **Search what we have**, on the latest `main` of the `pocketmagpie` repo: the list and the recipes in `editor/.claude/skills/effects/`,
   and `editor/.claude/skills/pmag-driver/commands.md`. Search by the move, not by the idea's name, and read each one that comes
   close to the end, settings too. Look in Linear for open work on it.
3. **Choose the first that is true:**
   1. It works today. Give the command or the recipe.
   2. An effect we have can take it with a new setting. Name the effect and the settings.
   3. Two effects we have do it together. Say which one gets it as a setting.
   4. Nothing is close. Only then propose a new effect, and name the ones you read and why each doesn't fit.
4. **Write the settings.** What can differ is a setting: the subject, how many, where, when, how strong, which colour. The AI that
   edits the video chooses them for each video, so give a range and a good default, never one fixed look.

## Check before you hand it over

- The subject is anything that fits: a person, landmark, object, area or colour. If your text needs a person or a head, start again at step 1.
- The name says the move, not the subject.
- What you say exists was read in the files. Say what you only expect to work and didn't try.
- Say which shots suit it, and which it spoils.
- Would someone who films their trips want it in their video?

## Report

The answer in one sentence, worded as a setting of the effect we have, also for the user. Then the effect, its corrected description, its new settings with range and default, what you read, and what must be tried first.
