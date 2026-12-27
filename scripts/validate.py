"""Validate the official competition dataset (120 restaurants, 3,000 dishes, 40 intents)."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))


def main() -> int:
    from app.db import official

    folder = ROOT / "data" / "official"
    if not folder.exists():
        print(f"Missing official dataset folder: {folder}")
        return 1
    restaurants, dishes = official.read(folder)
    intents = json.loads((folder / "intents.json").read_text(encoding="utf-8"))
    errors = official.validate(restaurants, dishes)
    if len(intents) != 40:
        errors.append(f"expected 40 intents, found {len(intents)}")
    print(
        f"restaurants={len(restaurants)} dishes={len(dishes)} intents={len(intents)} errors={len(errors)}",
        *errors,
        sep="\n",
    )
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
