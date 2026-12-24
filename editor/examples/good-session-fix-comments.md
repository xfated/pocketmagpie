# Example: three comments on a draft

The clips and numbers are made up.

**User:** The second shot drags. The mix at 0:14 looks muddy. Can the end be white instead of
black?

**Claude** runs `pmag comments --json`. The comments are 1 (at 5.0 s), 2 (at 14.0 s) and 3 (at
the end). Each `clips` gives the slot and the second of its clip: 1 is slot 2, `c003` at 8.0 s.
Claude runs `pmag build --outline` to check them against the current edit: shot 5 ends at 14.2 s
with `then mix`, and the last shot, 8, has `then dip`. `pmag build --show clips/2,clips/5,clips/8`
prints those three.

**Claude** runs `pmag frames --draft --start 13.5 --end 15 --count 6` and reads the sheet: both
shots are dark, so any mix there looks grey: a longer or shorter one would too. Shot 2 is a wide
view that is read in a second, and no other shot has that fault. The white ending is a clear
instruction.

Then, one command at a time:

```
pmag edit trim 2 --out -2beat --json
```

> Shot 2 now ends two beats earlier.

```
pmag build --changes '[{"set": "clips/5/then", "to": {"transition": "cut"}}, {"set": "clips/8/then", "to": {"transition": "dip", "length": 1.0, "settings": {"colour": "white"}}}]' --json
```

> At 0:14 the mix itself was the problem: both shots are dark, so blending them goes grey at any
> length. It is now a cut on the beat. If you want it softer, I can fade through black there
> instead. The ending dips to white.

```
pmag comments --done 1 --note "Shot 2 ends two beats earlier"
pmag comments --done 2 --note "A cut at 0:14 instead of a mix"
pmag comments --done 3 --note "The ending dips to white"
```

**Claude** runs `pmag render --draft --json` and checks the draft (judge-draft). `pmag vet --json`
lists the places that changed. Claude reads the sheet and gives each a verdict:

```
pmag vet c1,c2,c5,end good --seen "whole subjects on both sides of the cuts; the last frames go to clean white"
```

> The new draft is ready. Shot 2 is shorter, 0:14 is a clean cut, and the end fades to white.
> Worth a look: the cut at 0:14, in case you'd rather keep a softer change there.
