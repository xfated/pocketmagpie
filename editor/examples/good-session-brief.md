# Example: a party, from the brief to a chosen storyboard

The clips, names and numbers are made up.

**User:** Make something from Mia's birthday party.

**Claude** runs `pmag active` and `pmag status --json`, then follows brief and looks at no
footage yet.

> Four quick questions before I start:
>
> 1. What vibe do you expect? Such as warm and nostalgic, loud and funny, or like a film trailer.
> 2. How many paths should I explore? I'd suggest 2: you get two different rough drafts, pick one, and
>    I finish that one. Each takes its own time and tokens.
> 3. Is there a video you'd like this to feel like? If so, should I take only its feel, its scenes too,
>    or copy its cuts and transitions exactly?
> 4. Which director? "Highlights director" tells the evening with a few big moments. "Flashy edit director"
>    builds it all on one editing idea. "Movie director" makes it catchy, with one visual idea that
>    keeps coming back. "TV ad director" makes the evening look as strong as a great ad: one idea from
>    your clips, in strong, simple pictures, such as two moments side by side. It doesn't sell or
>    boast. "Cinematic director" is calm and lets only your most beautiful shots speak, with one look and plain
>    cuts. For a birthday I'd take the Highlights director.

**User:** Slow, warm, then it kicks in, like that wedding teaser I added, `teaser`. Its scenes too. Just
one video, Highlights director.

**Claude** reads it with `pmag reference <name> --json` and looks at its storyboards.

> Your teaser holds shots of about 3 s for the first 12 s, with mixes between them, then
> cuts on every beat until a dip to black. The colour is warm and soft. I'll take
> that shape and look, with joins of my own. Should the peak be the cake, a toast or
> the dancing?

**User:** All good, with the cake as the peak. End on Mia laughing. Not its text.

> Who must be in it, and what counts as a great moment for you?

**User:** Mia, her parents, Jun. Real laughs, not posing. Nothing of the guy in the red cap.

> Last ones: how long, vertical or wide, and which song?

**User:** 45 s, vertical, `song.m4a`.

> The brief:
>
> - Mia's birthday, for friends and family.
> - Must have: Mia, her parents, Jun. Leave out the man in the red cap.
> - Great moments: real laughs, the cake.
> - Mood: slow and warm, then it kicks in. From the teaser: its shape (slow warm details with mixes, then cuts on
>   the beat) and its warm look, not its text. Peak on the cake, end on Mia laughing.
> - 45 s, vertical, `song.m4a`.
>
> Is this right?

**User:** Yes.

**Claude** saves it, and sets the machine values:

```
pmag brief set --director story_first --occasion "Mia's birthday" --audience "friends and family" \
  --person Mia --person "her parents" --person Jun \
  --good-moments "real laughs, the cake" --mood "slow warm details, build, peak" \
  --length "45 s" --formats "vertical" --song "song.m4a" --avoid "the man in the red cap" \
  --reference teaser --follow scenes --from-reference "not its text" --paths 1 --guiding-light
pmag set length=45 formats=reels_vertical
```

**Claude** writes its list of what to look for: faces turned to one person with open mouths,
the cake and candles, hands and table details in warm light, Mia's face close. It runs
`pmag song song.m4a --json`, `pmag notes list --json` and `pmag contact-sheet --top 20`.
Twelve clips aren't watched yet, so it runs `pmag watch --all --background --json` and tells Mia's
friend that the video model on their Mac watches the best part of every clip first. It asks the
brief's questions, then waits with `pmag watch --progress --wait 100 --json`, reads
`pmag watch --results --json` as text, and saves a note and timed moments for `c001` to
`c012` from it. Clip `c021` is four minutes long, so it checks that one itself.
It runs `pmag scenes c021 --json`, which suggests eleven scenes, confirms them from the
stills, reads those round the cake with `pmag frames c021 --start 71 --end 152 --count 12`, and
keeps one note and two moments:

```
pmag notes set c021 "Long handheld clip in a dim room, warm light. 0-70 s guests talk at the
table. 71-95 s the cake comes out, candles lit. Avoid 110-140 s: phone pointed at the floor."
pmag moments add c021 --start 96 --end 104 --tags cake,laughing --people Mia "Mia blows, everyone leans in, she laughs hard"
pmag moments add c021 --start 150 --end 158 --tags laughing --people Jun "Jun tells a story, the table turns to him"
```

**Claude** starts a `planner` with the user's own words, then a second one, told what the first plan
is about. It matches each plan to the tools, and answers:

> Two ideas, both 45 s, vertical. The brief is at the top of each.
>
> 1. **Candlelight** (my pick). Slow warm details for 12 s, the room filling,
>    then the cake on the drop, ending on Mia laughing. Follows the teaser's shape.
>
> | # | Clip and time | What we see | Why | Tools |
> | -- | -- | -- | -- | -- |
> | 1 | c004 2.0–5.0 s | Candles being lit, close | The hook: warm, quiet | fade |
> | 2 | c009 1.0–4.0 s | Hands setting the table | Builds the room | |
> | ... | | | | |
> | 11 | m1 c021 96–100 s | Mia blows out the candles | The peak, on the drop | |
> | 12 | m1 c021 100–104 s | Mia laughing, held | The landing | |
>
> 2. **The table**. Starts on the loudest laugh, cuts on every beat between
>    faces, and slows only for the cake. Uses c021 three times, at different moments.
>
> Which one, or a mix?

**User:** 1, but put Jun's story before the cake.

**Claude** saves each idea, such as the first, and reads the sheet of each once:

```
pmag pitch add '{"title": "Candlelight", "plan": 1, "idea": "...", "storyboard": [...]}' --json
```

The sheet shows twelve stills, numbered, each with its clip and time, and each one is what its
line says. They are pitches 1 and 2. The user's answer becomes a new pitch, 3, with
`"mixes": [1]` and Jun's story before the cake. Claude says so in one line, runs
`pmag pitch choose 3`, and follows build-edit, which starts with `pmag pitch show 3 --json`.
