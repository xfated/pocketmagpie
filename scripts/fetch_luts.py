"""Download DJI's conversion LUTs: uv run python -m scripts.fetch_luts

They are DJI's copyright, so they are never committed (README section 15).
"""

import hashlib
import sys
from http.client import HTTPException
from pathlib import Path
from urllib.request import urlopen

FOLDER = Path.home() / ".pocketmagpie/luts/dji"
# Linked from DJI's own page, https://www.dji.com/lut (Osmo Pocket 4P, size 33).
DJI = (
    "https://terra-1-g.djicdn.com/851d20f7b9f64838a34cd02351370894/HG224%20LUT/"
    "DJI%20OSMO%20Pocket%204P%20"
)
LUTS = {
    "dlog_to_rec709.cube": (
        f"{DJI}D-Log%20to%20Rec.709%20V2.0%20size33.cube",
        "d029a958519a41f3fb98ce9ad11cc1f3fe9c7c8c48a91955136363bcc19847b9",
    ),
    "dlog2_to_rec709.cube": (
        f"{DJI}D-Log2%20to%20Rec.709%20V1.0%20size33.cube",
        "ca19fb2da9ddb82261a6baa86a511ce22bb46a1d6ca5bf50ca4c4dbbd71eb1a1",
    ),
}


def main() -> int:
    FOLDER.mkdir(parents=True, exist_ok=True)
    for name, (url, sha256) in LUTS.items():
        try:
            with urlopen(url, timeout=60) as reply:
                content = reply.read()
        except (OSError, HTTPException) as error:
            print(f"{name} could not be downloaded ({error}).", file=sys.stderr)
            return 1
        if hashlib.sha256(content).hexdigest() != sha256:
            print(
                f"{name} is not the file we tested, so it was not saved. DJI may have "
                "released a new version: see https://www.dji.com/lut",
                file=sys.stderr,
            )
            return 1
        (FOLDER / name).write_bytes(content)
    print(f"DJI's LUTs are in {FOLDER}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
