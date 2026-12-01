"""Prepare private local configuration without overwriting existing settings."""

from __future__ import annotations

import argparse
import json
import os
import secrets
from pathlib import Path

from create_demo import create_demo


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--demo", action="store_true", help="Create sample commerce repository")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    env = root / ".env"
    if not env.exists():
        template = (root / ".env.example").read_text()
        content = template.replace(
            "HENKA_API_TOKEN=\n", f"HENKA_API_TOKEN={secrets.token_urlsafe(32)}\n"
        )
        content = content.replace(
            "POSTGRES_PASSWORD=henka-local", f"POSTGRES_PASSWORD={secrets.token_hex(20)}"
        )
        descriptor = os.open(env, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(descriptor, "w") as stream:
            stream.write(content)
        print("Created private .env. Copy its HENKA_API_TOKEN into the dashboard to connect.")
    else:
        print("Preserved existing .env.")
    configuration = root / "config"
    configuration.mkdir(exist_ok=True)
    profiles = configuration / "providers.json"
    if not profiles.exists():
        profiles.write_text(json.dumps([], indent=2) + "\n")
        profiles.chmod(0o600)
        print("Created empty provider profiles. Deterministic analysis needs no model.")
    repositories = root / "repositories"
    repositories.mkdir(exist_ok=True)
    demo = repositories / "sample-commerce"
    if args.demo and not demo.exists():
        create_demo(demo)
        print(
            "Created sample-commerce. Register /repositories/sample-commerce in the Docker dashboard."
        )
    print("Start with docker compose up --build -d. Dashboard: http://localhost:8080")


if __name__ == "__main__":
    main()
