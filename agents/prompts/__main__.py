"""`python -m agents.prompts --lock`: record fingerprints of new prompt versions.

Refuses to change the fingerprint of a version already in the lock: that
would mean an old version's meaning changed under existing analyses.
"""

import argparse
import json
import sys
from pathlib import Path

from agents.prompts import ALL_PROMPTS

LOCK = Path(__file__).with_name("versions.lock.json")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--lock", action="store_true", help="add new versions to the lock file")
    args = parser.parse_args()

    lock: dict[str, str] = json.loads(LOCK.read_text()) if LOCK.exists() else {}
    changed = [p.ref for p in ALL_PROMPTS if p.ref in lock and lock[p.ref] != p.fingerprint()]
    if changed:
        print(f"Edited without a version bump: {', '.join(changed)}. Create a new _vN file.")
        return 1
    new = {p.ref: p.fingerprint() for p in ALL_PROMPTS if p.ref not in lock}
    if not args.lock:
        print(f"{len(lock)} locked, {len(new)} new: {', '.join(new) or '-'}")
        return 0
    lock.update(new)
    LOCK.write_text(json.dumps(dict(sorted(lock.items())), indent=2) + "\n")
    print(f"Locked: {', '.join(new) or 'nothing new'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
