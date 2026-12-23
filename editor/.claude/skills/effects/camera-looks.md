# Seen through a camera

A shot that looks like it is on a camera's screen, or in its pictures. The parts come from
the `screen` effect and, for some, from `tone`, `tape`, `flicker`, `gate` and insets; change
any of them. In each recipe the shot is `c001`, from 0 to 4 s, and the look starts at 0.8, so
that the plain shot shows first. Start a look there or on a cut, move all its times
with the shot (the `from` and `to` of a screen part count from the effect's own start). Give the
insets that shot's `clip`; an inset's `in` is the shot's `in` plus the time from the shot's start
to the inset's start.
- **Frame nothing important.** A look must not hide the picture: move or drop what covers a
  face or the subject, and shrink the shot rather than lay a frame over it (binoculars are
  the exception). They were laid out for 9:16, and the three film ones marked wide (camera
  screen, film strip and viewfinder) for 16:9: for another format, check where each part sits
  in the frames of a draft. The film ones marked upright are 9:16 round 16:9 pictures.
- **The focus box goes on the subject.** Read its place off `pmag frames`: `x` is part of the
  width, `y` of the height.
- **The clock is the clip's own.** `clock` is the time at the effect's start: the `taken` of
  `pmag frames <clip> --json`, plus the seconds of the clip at which the effect starts. It runs
  in reel time, so it won't match a slowed or sped-up shot. A clip without `taken` gets no
  clock: ask the user, or leave the date and time out. Never write a place.
- **Made-up readings are decoration.** Exposure, speed, height, distance, temperature and
  battery are invented. Tell the user so, and change or drop any they could take as true.
- The set's fonts they use: `pmag fetch-fonts Inter`, `"DM Mono"`, `VT323` and `Caveat`.
- A click comes only from pmag's sounds: `pmag sounds make shutter --name click`.
