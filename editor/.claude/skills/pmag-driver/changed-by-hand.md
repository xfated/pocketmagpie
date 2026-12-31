# Changed by hand

A part with `by_hand: true` is the user's own choice. It wins over the plan, the pitch, the brief, your own
judgement and a reviewer's.

- You may grade it and build around it. If it looks weak, say so in one line, and leave it.
- `pmag by-hand --json` lists what they can change, and gives the reason where they can't. Only they
  make such changes, and you use `pmag build --changes`.
- After they changed something, your builds are refused until you read `pmag build --outline` again: parts
  can have other numbers now.
- Their ticks follow a swap: the new seconds are ticked and the old ones aren't.
