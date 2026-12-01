"""Create an isolated discount-change Git repository for local investigations."""

from __future__ import annotations

import argparse
import os
import subprocess
from pathlib import Path

BASE_FILES = {
    "pricing.py": "def calculate_discount(customer, order_total):\n    if customer.is_premium:\n        return order_total * 0.20\n    return order_total * 0.05\n",
    "checkout.py": "from pricing import calculate_discount\n\n\ndef checkout(customer, total):\n    return total - calculate_discount(customer, total)\n",
    "invoices.py": "from pricing import calculate_discount\n\n\ndef invoice_amount(customer, subtotal):\n    return subtotal - calculate_discount(customer, subtotal)\n",
    "renewals.py": "from invoices import invoice_amount\n\n\ndef renewal_charge(customer, plan_price):\n    return invoice_amount(customer, plan_price)\n",
    "tests/test_checkout.py": "from types import SimpleNamespace\nfrom checkout import checkout\n\n\ndef test_premium_checkout():\n    customer = SimpleNamespace(is_premium=True)\n    assert checkout(customer, 100) == 80\n",
    "README.md": "# Sample commerce\n\nA controlled discount-contract change for HENKA investigations.\n",
}


def create_demo(destination: Path) -> Path:
    destination = destination.resolve()
    if destination.exists():
        raise FileExistsError(f"Refusing to overwrite existing path: {destination}")
    destination.mkdir(parents=True)
    environment = {
        **os.environ,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_AUTHOR_NAME": "HENKA Demo",
        "GIT_AUTHOR_EMAIL": "demo@henka.invalid",
        "GIT_COMMITTER_NAME": "HENKA Demo",
        "GIT_COMMITTER_EMAIL": "demo@henka.invalid",
        "GIT_AUTHOR_DATE": "2026-01-01T00:00:00Z",
        "GIT_COMMITTER_DATE": "2026-01-01T00:00:00Z",
    }

    def git(*arguments: str) -> None:
        subprocess.run(
            ["git", "-C", str(destination), "-c", "core.hooksPath=/dev/null", *arguments],
            env=environment,
            check=True,
            capture_output=True,
            timeout=15,
        )

    git("init", "-b", "main")
    for relative, content in BASE_FILES.items():
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)
    git("add", "--all")
    git("commit", "-m", "Return monetary discounts")
    git("checkout", "-b", "feature/discount-update")
    (destination / "pricing.py").write_text(
        "def calculate_discount(customer, order_total):\n    if customer.is_premium:\n        return 20\n    return 5\n"
    )
    git("add", "--all")
    git("commit", "-m", "Change discount return values")
    return destination


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--destination", type=Path, default=Path("repositories/sample-commerce"))
    print(create_demo(parser.parse_args().destination))
