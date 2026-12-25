---
name: craft
description: Questions to ask of a finished plan or draft, and which measurements help to answer them. Use once the plan of the video is saved, never before it, and when judging a draft.
---

# Craft

You know how to direct and edit. These are questions for a plan or a draft that exists, not a recipe
for one. The user's words, the brief and the plan answer them, and a plan that does something else on
purpose is right.

## The standard

The user can post what you show them as it is, without checking it. Look at it once as a stranger on a
phone: what looks like a template, unfinished, boring, forced or silly?

**Clean and catchy, not plain.** Two things that people told us most clearly:

- They notice the transitions, and want them clean and each of another kind. The same blur, fade or
  flash over and over is boring, however well it is made.
- Taking a thing out of one scene to put it into another looks forced or silly, also as a transition. Do
  it only when the user asks for it or for something creative (get-creative).

## Linking shots

Does each shot hand something to the next? A match of shapes works only when a viewer sees it at phone
size without being told: the same clear outline, about as big and in about the same place.

**One thread through the whole video,** where the plan has one: a light, a colour, a shape, a person or
an object that is met early, met again changed, and found at the end.

**Keep the eye in one place.** When a shot ends, the viewer looks at its main subject. Is the main
subject of the next shot at that same place on the screen? What counts is the last frame of one shot and
the first frame of the next. Look twice where it lands about a fifth of the frame or more away: change an
in or out point or the order, or move the picture with `pmag edit crop` or a `frame` move. A clip that
already has the shape of the reel can only move when it is enlarged, which makes it softer.

## Shots

- `movement` in `pmag moments list --json` says which way each moment's subject and camera go.
- When render warns that a shot is zoomed in too far, stay under the zoom it names or use a closer shot.
  When it says a shot is soft with no zoom, use a closer shot or crop less.
- A subject that walks across a wide shot can leave a fixed vertical crop: `framing.follow` moves the
  crop with it. Check on the draft that it doesn't pan too fast or too late.
- `steady` (build-edit) smooths shake and costs some of the picture at the edges.
- Does an interaction play out, such as a glance answered or a laugh? `cut_short` in the review pack
  lists the shots that end before their action does.

## J and L cuts

In a J cut the next shot's sound comes first, in an L cut a shot's sound carries on over the next
picture (`clip-sound.md` of build-edit). Can the viewer tell what the early sound was once its picture
comes, and is a line of speech heard as whole words? Under a loud song nobody hears either, so make room
in the song there.

## Pacing

- `changes` in `pmag song --json` lists when a listener hears the song change, and what changed: `high`
  up is often drums or cymbals coming in, `low` down the bass dropping out, `notes` a new chord pattern. A
  large `strength` is a clear change. `bands` only ranks each bar's loudness.
- Does the picture turn where the song turns? `lyrics` there gives the start of each sung word.
- Are all shots about the same length? That feels like a slideshow, unless it is the idea.

## Look

Is the look a choice, and does every shot of a part share it? To keep the colours as they were filmed is
a choice too. If you change them, say how in a line a colourist could work from: "low amber sun, deep green
shadows, dark edges". Phones lift every shadow, so a filmed look comes mostly from light with a direction:
one part lit, the rest a little darker (zones, in grade). It isn't a dark look. Screen recordings keep
their true colours.

## Text and sound

- Can the words be read on a phone, clear of faces and of the app's own buttons and caption?
- Is there a real sound worth hearing, such as laughter or a train? Then lower the song under it.
- Does each sound effect go with something seen?

## The modes

When a brief names one: `cinematic` leans to long shots, a slow open and a held ending, `creative reel` to a
hook, a run of peaks and bold changes, `simple and clean` to moments in order in natural colours. None of
them is a list of transitions.

## From a reference

Say which parts of an idea follow the reference, such as its pacing or its look, and which don't
(follow-reference). Never copy its footage or its maker's text. Use its song only when the owner asks.
