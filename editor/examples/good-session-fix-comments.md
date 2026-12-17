# Example: three comments on a draft

The clips and numbers are made up.

**User:** The second shot drags. The mix at 0:14 looks muddy. Can the end be white instead of
black?

**Claude** runs `pmag comments --json`. The comments are 1 (at 5.0 s), 2 (at 14.0 s) and 3 (at
the end). Each `clips` gives the slot and the second of its clip: 1 is slot 2, `c003` at 8.0 s.
Claude runs `pmag build` to check them against the current edit: the mix is the `then` of
shot 5, which ends at 14.2 s, and the last shot has `{"transition": "dip", "length": 1.0}`.

**Claude** runs `pmag frames --draft --start 13.5 --end 15 --count 6` and reads the sheet: both
shots are dark, so the mix looks grey.

Then, one command at a time:

```
pmag edit trim 2 --out -2beat --json
```

> Shot 2 now ends two beats earlier.

```
pmag build '{"clips": [... all shots, shot 5 now with "then": {"transition": "cut"}, and the last one with {"transition": "dip", "length": 1.0, "settings": {"colour": "white"}}]}' --json
```

> At 0:14 it is now a cut, because both shots are too dark to mix cleanly. The ending dips to
> white.

```
pmag comments --done 1 --note "Shot 2 ends two beats earlier"
pmag comments --done 2 --note "A cut at 0:14 instead of a mix"
pmag comments --done 3 --note "The ending dips to white"
```

**Claude** runs `pmag render --draft --json`, then `pmag frames --draft --start 13.5 --end 15
--count 6` and the last seconds, and checks them (judge-draft).

> The new draft is ready. Shot 2 is shorter, 0:14 is a clean cut, and the end fades to white.
> Worth a look: the cut at 0:14, in case you'd rather keep a softer change there.
