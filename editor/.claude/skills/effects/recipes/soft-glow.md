**Soft glow**, bright parts spill soft light, close round them or over a wide area.
**Choose for this video:** from which brightness, how wide, how strong, which color.
**Close round bright parts**, bright parts spilling soft light round them: `{"effects": [{"effect": "glow", "from": 8.0, "to": 12.0, "settings": {"threshold": 0.65, "size": 0.06, "strength": 0.8}}]}`
**Wide and misty**, a lens diffusion filter: highlights lifted and soft over a wide area: `{"effects": [{"effect": "glow", "from": 8.0, "to": 12.0, "settings": {"threshold": 0.3, "size": 0.12, "strength": 0.5}}]}`
**As a red-orange fringe**, halation: the red-orange fringe of film round lamps, snow and other bright edges. `outside` keeps the bright parts themselves clean; without it, snow and clouds turn pink. Lower `threshold` for more fringe: `{"effects": [{"effect": "glow", "from": 8.0, "to": 12.0, "settings": {"threshold": 0.45, "size": 0.03, "colour": "#ff3a10", "tint": 1, "strength": 1, "outside": true}}]}`
