"""Export public API contracts without database or model connections."""

import argparse
import json
from pathlib import Path

from henka_backend.api.app import create_app
from henka_backend.bootstrap.settings import Settings


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    target = Path(__file__).resolve().parents[1] / "docs/openapi.json"
    content = json.dumps(create_app(Settings()).openapi(), indent=2, sort_keys=True) + "\n"
    if args.check:
        if not target.exists() or target.read_text() != content:
            raise SystemExit(
                "OpenAPI changed. Run python scripts/export_openapi.py and npm run generate:api."
            )
    else:
        target.write_text(content)


if __name__ == "__main__":
    main()
