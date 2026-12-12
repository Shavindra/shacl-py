"""On retry allow only matching files. After publication require both hashes."""

import hashlib
import json
import sys
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen


def check(version, before):
    local = {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in Path("dist").iterdir()
    }
    if set(local) != {
        f"shacl_py-{version}-py3-none-any.whl",
        f"shacl_py-{version}.tar.gz",
    }:
        raise SystemExit("Unexpected distribution files")
    for attempt in range(24):
        try:
            with urlopen(
                f"https://pypi.org/pypi/shacl-py/{version}/json", timeout=30
            ) as reply:
                remote = {
                    f["filename"]: f["digests"]["sha256"]
                    for f in json.load(reply)["urls"]
                }
        except HTTPError as exc:
            if exc.code != 404:
                raise
            remote = {}
        if not remote.items() <= local.items():
            raise SystemExit("Published hashes differ from the release artefacts")
        if before or remote == local:
            return
        time.sleep(10)
    raise SystemExit("Timed out waiting for the release on PyPI")


if __name__ == "__main__":
    check(sys.argv[1], "--before" in sys.argv)
