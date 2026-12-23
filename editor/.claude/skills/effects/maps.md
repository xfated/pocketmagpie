# Maps

The `map` effect draws a map from place names. It needs its data once: `pmag maps fetch`
(about 80 MB from GitHub, so tell the user before the first time).

- Use only places the user typed or confirmed. Propose the list of stops first ("Vancouver,
  Banff, Jasper?") and wait for the yes.
- Never take a place from a clip's data, and don't guess one from a picture without asking.
- `pmag maps find <name> --json` gives the full name to use; `--in` narrows it. When a name
  could be several places, ask which; for a name that is two places, such as Georgia (the
  country and the US state), confirm the country or state. Read the saved full name back: it shows a wrong
  place, such as a village with a country's name.
- For a place the data lacks, such as a village or a sight, give it by hand as
  `{"name": "Hakone", "latitude": 35.2, "longitude": 139.0}`, with its position from what you
  know, and only for a name the user confirmed.
- The data shows countries, states and provinces, towns and lakes, with no streets. A route
  is a smooth arc between places and does not follow roads: say so.
- Borders are Natural Earth's, which show who controls the land in practice. Some countries
  dispute them.
- For streets, the user adds a map picture with `pmag pictures`, and you draw a `path` on
  top, with points read by eye.
- The colours start as a dark map with white lines and pins and one warm accent for
  `highlight`. Change them to suit the shots, but keep the ground muted and use one accent.
- Labels are `text` effects at the numbers of `pmag maps positions <effect number> --json`.
