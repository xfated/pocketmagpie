# Joins from blocks

The next shot arrives in pieces, each already in its final place, and then is whole. It is one command that
does all the arithmetic, so take it in steps and change one block at a time.

## The blocks

`pmag edit join <the shot before the cut> <blocks> --json`

| Block | Say | Choices |
|---|---|---|
| What lands | `--pieces` | `strips:6`, `rows:4`, `grid:3x5`, `blocks:8`, `boxes` with `--box`, `objects` with a point `--at` on each |
| In which order | `--order` | `left`, `right`, `top`, `bottom`, `snake`, `diagonal`, `spiral`, `rings` with `--from x,y`, `random` with `--seed`, `given`; `--reverse`; `--together 2` for two at once |
| When | `--every` | seconds apart such as `0.08`, `hits`, or a time for each |
| How each one lands | `--flash white` | any colour, or none |
| What the pieces show | `--show c012@3.5` | other clips first; left out, the next shot itself |
| What stays in front | `--stays x,y` | a person or thing of the shot before, over all pieces until the cut |
| Blocky cut-outs | `--cells 9x16` | with `objects` |

`--cells` goes only with `objects`, `--show` goes neither with `objects` nor with `--still`, and `--stays`
needs every piece to land inside the shot before the cut. Neighbouring joins of one kind look like a template: carry one idea through
and vary one block, such as the order.

## Step by step

1. **Pick the hit.** The cut is where the last piece lands or the whole shot appears, so put the cut on the strong
   hit (`pmag hits --json`). The pieces come just before it.
2. **Pick what lands** from a still of each shot (`pmag frames`). One clear thing in the next shot: `objects`. An even view:
   strips, rows or a grid. A thing in this shot that is worth keeping: `--stays`.
3. **Pick the order** from what is in the picture: `rings` from the subject, `left` with a movement to the right.
4. **Pick the pace.** In the skilled edits that were measured, pieces came 0.07 to 0.11 s apart and the whole
   shot then rested for 0.4 to 2 s. Only the last landing has to be on a hit. `hits` suits a slow stretch
   with few pieces: it uses the hits inside the shot before the cut.
5. **Build it.** `--dry-run` shows the times first. `--replace` puts another version in its place.
6. **Look at it** frame by frame: `pmag frames --edit --start <first piece> --end <0.2 s after the cut> --json`. It makes the
   cut-outs and names the sheets to judge.
7. **Measure it** on the draft: `pmag landings`. It tells whether a piece jumps when the whole shot comes, can't be
   seen, or misses its hit. It finds faults; it can't tell whether the join looks good.

## Mixes to start from

- Even view, hard hit: `--pieces strips:6 --order random --every 0.08`
- From the subject outwards: `--pieces grid:3x5 --order rings --from 0.5,0.3 --every 0.08 --flash white`
- The main thing first, then its place: `--pieces objects --at 0.55,0.6 --every 0.3`
- Someone or something stays while the place changes: `--pieces blocks:8 --order random --every 0.1 --stays 0.55,0.6`
- Places flash by, then the next: `--pieces rows:4 --show c004@2 --show c009@1 --every 0.1`

## Inside one shot

`pmag edit pop <shot>` uses the same pieces on one shot: parts of it come, go and come back while the rest is dull,
grey or a colour. See **Colour pop, object by object**.

## When it fails

- Too few hits, or a piece before the shot starts: seconds in `--every`, fewer pieces or `--together`.
- A warning that the next shot would jump: it has a move, a zone or a change of size that the pieces don't have. Take
  that off for the join, or start it after the cut.
- A piece that takes half a thing: move its point, or `--of people` for people.
- A kept thing that hides the face of the next shot: another `--stays` point, or none.
