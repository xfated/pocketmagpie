# Changed by hand

A part with `by_hand: true` is the user's own choice. It wins over the plan, the pitch, the brief, your own
judgement and a reviewer's.

- You may grade it and build around it. If it looks weak, say so in one line, and leave it.
- `pmag by-hand --json` lists what they can change, and gives the reason where they can't. Only they
  make such changes, and you use `pmag build --changes`.
- After they changed something, your next build is refused once. Read `pmag build --outline` again first:
  parts can have other numbers now.
- When `pmag build` warns that a part chosen by hand is lost, and they didn't ask for that, undo it.
- Their ticks follow a swap: the new seconds are ticked and the old ones aren't.
