"""Pin the example videos that pocketmagpie.com has now. Run it after one is added or redrawn."""

import hashlib
import json
import urllib.request
from typing import Any

from pocketmagpie import effect_examples


def pinned(file: str) -> list[Any]:
    request = urllib.request.Request(
        effect_examples.ADDRESS + file, headers={"User-Agent": "pmag"}
    )
    with urllib.request.urlopen(request, timeout=60) as reply:
        body = reply.read()
    return [len(body), hashlib.sha256(body).hexdigest()]


def with_pins(effect: str, way: str | None, row: dict[str, Any]) -> dict[str, Any]:
    files = effect_examples.files(effect, way)
    return row | {"video": pinned(files.video), "still": pinned(files.still)}


def main() -> None:
    lines = []
    for effect, row in json.loads(effect_examples.LIST.read_text()).items():
        ways = [with_pins(effect, way["name"], way) for way in row["ways"]]
        made = with_pins(effect, None, row) | {"ways": ways}
        lines.append(f"{json.dumps(effect)}: {json.dumps(made)}")
    effect_examples.LIST.write_text("{\n" + ",\n".join(lines) + "\n}\n")


if __name__ == "__main__":
    main()
