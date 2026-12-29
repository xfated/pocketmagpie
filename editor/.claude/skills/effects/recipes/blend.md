**Blend**, one shot melts into the next, all of it at once, or its bright or dark parts first.
**Choose for this video:** all at once, bright parts first or dark parts first, how long.
**All at once**, both shots play on while one melts into the other: `{"then": {"transition": "mix", "length": 1.0}}`. From 0.3 s, a softer cut, to 2 s, a memory or time going by.
**Suits:** two calm shots whose main things stand in different places, or agree in shape. **Not:** a fast song's cuts, or two busy pictures.
**Look for:** the middle frame, in which both shots show: it should look good on its own, without two faces or two horizons across each other.
**The bright parts first**, the bright parts of the shot turn into the next one first and the dark ones last (`first` `dark` turns it around); it works best where one shot has clear lights and darks, such as a sky over land: `{"then": {"transition": "mix", "length": 1.0, "settings": {"first": "light", "soft": 0.3}}}`
**Not on** faces: forehead and teeth change first, so a lit face looks like a skull.
**Look for:** dark flecks that stay in a bright part, such as leaves in a cave mouth or branches against the sky. `ignore_details` (such as 0.08) lets them turn with the light around them, and the large dark shape keeps its edge.
