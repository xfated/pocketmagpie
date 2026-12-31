---
name: ask
description: Ask the user a question in the app, with pictures, clips, sounds or colours to choose from, and get the answer. Use when a choice is easier to see or hear than to read.
---

# Asking in the app

`pmag ask '<json>' --json` puts a question on the app's page. The user taps an option, or types
their own answer under **Other**. The page adds Other to every question, so never list it, or
"none of these", as an option.

## When

- The answer changes the video, and the eye or ear decides it: a font, a look, a transition, a
  title's place, an opening shot, a part of the song, the colour of a line.
- Or you need the user's own words and a picture helps them answer: "What is happening here?"
  beside a clip.
- Not when you can decide: you direct, so choose, and say why. Not for a yes or no that one line
  in the chat settles, and not for what the brief, the taste notes or an earlier answer
  (`pmag questions list --all --json`) already says.
- One question at a time. Ask two together only when neither depends on the other.

The stories of a short film or music video are offered their own way: the movie skill's story.md.

## What to show

- Show the real thing on the user's own footage: an `edit` with their clip, at the size and place
  it would have in the video. A `sample` is a drawn example: use it only to show how something
  moves.
- Two to four options that truly differ, each one you would be glad to build. In a question about
  fonts, only the font changes. A card of things to tick for their style may have more
  (learn-style).
- `label` is a plain name that the user understands, with the reason to choose it in `detail`. No
  setting names.
- A still (`at`) for what stands still, a stretch (`from` and `to`) for what moves or sounds.

| Key | Shows |
| -- | -- |
| `edit` | A small edit of 1 to 15 s, with the keys that `pmag build` takes. It never changes the project |
| `clip`, `draft`, `reference` | A clip such as `c012`, a draft such as `5` or `2b`, a reference by name |
| `song` | `true`, with `from` and `to` in the song |
| `sound`, `technique`, `sample` | By name, from `pmag sounds`, `pmag technique`, `pmag effects` and `pmag transitions` |
| `effect` | An effect's example video, by the name in `pmag effects-menu --tags`, where `has_example`. No times. It is not on their footage |
| `colours` | A list such as `["#1b1340", "#f7a541"]` |

The question's own `edit` is shared: each option's `edit` replaces only the keys that it gives.
`show` on the question itself is what all the options are about. `several` lets the user pick more
than one. Leave `options` out for a question that is answered in words.

Three fonts on the same frame:

```json
{
  "ask": "Which font do you like for the opening title?",
  "edit": {"clips": [{"clip": "c004", "in": 2.0, "until": 2.0}]},
  "options": [
    {"label": "Elegant", "detail": "Thin and quiet, like a film title",
     "show": [{"at": 1.0, "edit": {"effects": [{"effect": "text", "from": 0, "to": 2.0, "settings":
       {"words": "Slow mornings", "font": "Instrument Serif", "size": 0.09, "colour": "white", "y": 0.3}}]}}]},
    {"label": "Bold", "detail": "Easy to read on a phone",
     "show": [{"at": 1.0, "edit": {"effects": [{"effect": "text", "from": 0, "to": 2.0, "settings":
       {"words": "Slow mornings", "font": "Anton", "size": 0.09, "colour": "white", "y": 0.3}}]}}]},
    {"label": "Handwritten", "detail": "Like a note in a diary",
     "show": [{"at": 1.0, "edit": {"effects": [{"effect": "text", "from": 0, "to": 2.0, "settings":
       {"words": "Slow mornings", "font": "Caveat Bold", "size": 0.09, "colour": "white", "y": 0.3}}]}}]}
  ]
}
```

An open question about one clip:

```json
{
  "ask": "What should people feel when they see this?",
  "detail": "It could open the video or close it.",
  "show": [{"clip": "c012", "from": 3.0, "to": 7.0}]
}
```

## Then

1. Read the `sheet` in the answer: it holds every picture, with its option's number. If words run
   off the frame, can't be read, or two options look the same, `pmag questions withdraw <id>` and ask again.
2. Tell the user in one line that the question is in the app, then run
   `pmag questions wait <id> --json`. It waits 100 seconds. Wait twice at most, then go on with
   work that doesn't need the answer, or stop and say what you are waiting for.
3. When the user answers later, you are told, or `pmag status --json` lists it in
   `questions.answers_to_read`. Read it with `pmag questions --json`.
4. An answer given in the chat counts too: save it with `pmag questions answer <id> --pick 2`, or
   `--words "<their words>"`.
5. The user's words win over the option they picked. Words alone mean that none of the options was
   right: follow them, and ask again with new pictures only if they leave a real choice open.
6. Say in one line what you do with the answer. If it says something lasting about their taste,
   save it with the taste skill.
