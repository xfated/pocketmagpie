---
name: grade-folder
description: Colour grade the photos and videos of a folder themselves and give back a graded copy of each, with no edit or reel. Use when the user asks to colour grade, colour correct, fix the colours of, relight with masks, or improve the look of all or some of their photos, pictures, clips or files, such as "color grade everything in this folder" or "make my trip photos look better". Not for shots of an edit, a cut or a reel; that is grade.
---

# Grade a folder

The user gets a graded copy of each photo and video, at its own size and length. No brief,
song, pitch, notes or cut. You are the colourist: look at every file and decide its grade and
masks yourself. The user shouldn't need to know a setting.

The craft is in the **grade** skill: read it first, and follow its sections 1 to 4 and 6 for
what to look for, white balance, exposure, matching, masks and judging. Only the commands differ:

| In grade | Here |
| -- | -- |
| `pmag contact-sheet --grade` | `pmag grades sheet --json` (all pages; or name clips) |
| `pmag contact-sheet --grade --clip <n>` | `pmag grades sheet --clip c005 --json` |
| `pmag scopes --clip <n>` | `pmag grades scopes c005 --json` |
| `pmag edit grade` and `pmag edit zones` | `pmag grades set '<json>'` |
| a draft and `pmag frames --draft` | `pmag grades sheet --clip c005 --compare --json`, before and after, large |

There is no reel here, so nothing about a crop, a pitch, a neighbour on screen or time on screen
applies, and there is no reel grade, no look from `pmag luts` and no `colour_match`: you match the
files yourself. Never run `pmag edit` for this: the folder may hold a reel of the user's.

## 1. Get ready

`pmag scan --json`, then `pmag proxies --json`, which makes small copies to look at. Nothing needs
to be watched or analysed, whatever `unwatched` or `pmag status` says. Then `pmag grades list --json`: `undecided` is your list
of work, and grades from an earlier session are kept. `unreadable` files, such as DNG, can't be
graded: tell the user which.

When the user named only some files, or only photos or only videos, work on those alone, and
give their clip names to every command.

## 2. Look at everything first

- `pmag grades sheet --before --json` shows the files as they are. Read every page in `files`.
- `pmag grades scopes --json` measures them. For a big folder, name the clips of one group at a time.
- Sort the files into groups that belong together: the same place and light, as in one walk or
  one room. File names and times help, but trust the pictures. A
  file that belongs to no group is graded for itself.
- The pages are for sorting. Before you grade a file, see it large:
  `pmag frames c005 --count 1 --json`, with a higher count for a video. Draw a mask's points on
  that picture.
- Tell the user in a few lines what you see and plan, group by group: "the lake shots are flat
  and grey, so I'll relight them; the two indoor photos are too orange". Then go on
  without waiting for an answer.

## 3. Grade, one group at a time

1. Grade the group's best file first, and look at it. It sets the look of the group.
2. Bring the others to it. Start from its numbers, then correct each by its own light: a copied
   grade is a start, not an answer. Masks are never copied, because the picture differs.
3. Set many files at once:
   `pmag grades set '{"c001": {"grade": {"exposure": -0.3, "warmth": 0.2}, "zones": [{"name": "sky", "key": {"hue": [185, 235], "saturation": [0.25, 1], "soft": 0.15}, "grade": {"exposure": -0.5}}]}, "c002": {}}' --json`.
   An entry replaces all of that file's grade, `{}` says that the file is good as it is, and
   `null` takes your decision back. Never give `{}` to a file that you haven't looked at.
4. Look at the group with `pmag grades sheet c001 c002 c003 --json`. For each file with zones,
   check its masks on the `--clip` sheet too.

- One grade covers a whole video. When its light changes on the way, as from outside to inside,
  choose what suits every column of the `--clip` sheet, and tell the user that it is a compromise.
- When a video cuts from one scene to another, one grade can't suit both. Grade the main scene, use
  masks with a `key` that finds nothing in the other, and say so.
- An `object` zone works on videos only; on a photo use `shape` or `key`. Set the zone first: the
  sheet's `warnings` print the `pmag cutouts` command to run.
- Not every file needs masks. Use them where they earn it: a flat landscape, a glaring wall, a
  person who should stand out.
- A photo's points are drawn at `"at": 0`.

## 4. Judge the whole folder

Read every page of `pmag grades sheet --json` again. Fix each file that stands out from its
group, went too far, or looks no better than before. Skin, white things and skies come first.

Then tell the user what changed, one line for each group, and which files you left as they are.
The before and after sheets are on the page beside the chat: press the name of the trip, then
**Your trips**, then **Colours, before and after**.

## 5. Make the copies

1. `pmag grades export --dry-run --json` gives `to_make`, `video_seconds` and `estimated_mb`.
2. Say how many photos and videos it will write, how long the videos are together and about how
   much space they take, and ask once if you may start. It is heavy work for the Mac. Skip the
   question only when the user already said to finish without asking.
3. Run `pmag grades export --json`. For more than a few videos, run
   it as a background command. `copy` in `pmag grades list --json` says which are done.
   `pmag render --cancel` stops it, and the next run goes on where it stopped.
4. `failed` names each file with a reason, and `not_ours` a file of the user's that sits where a
   copy would go. Follow the `Fix`, or tell the user.

Tell the user that the copies are in `Exports/Graded` in their folder, with the same names (ending
in .jpg or .mp4), and that the originals are unchanged. HDR videos come out in normal colour, so
say that when they look less bright than the user is used to.

For a change afterwards, such as "the beach ones are too warm", set those files again, show their
sheet, and export again: only the changed copies are replaced.
