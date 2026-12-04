"""Export the OpenAPI contract from the assembled FastAPI application."""

import argparse
import json
from pathlib import Path

from goulash.main import create_app


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", nargs="?", type=Path, default=Path("contracts/openapi.json"))
    parser.add_argument("--check", action="store_true", help="fail if the saved contract differs")
    args = parser.parse_args()
    schema = json.dumps(create_app().openapi(), ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    exported = schema.encode("utf-8")
    if args.check:
        if not args.path.is_file() or args.path.read_bytes() != exported:
            parser.exit(1, f"{args.path}: stale OpenAPI contract. Run goulash.openapi again.\n")
    else:
        args.path.parent.mkdir(parents=True, exist_ok=True)
        args.path.write_bytes(exported)


if __name__ == "__main__":
    main()
