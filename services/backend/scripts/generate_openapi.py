"""Writes the API contract to openapi/runback-v1.json, or prints it when the argument is `-`.

Needs no database and no configuration. Run it in the development image; see
docs/development/containers.md.
"""

import json
import sys
from pathlib import Path

from runback.api.app import create_app, openapi_document

OUTPUT_FILE = Path(__file__).resolve().parent.parent / "openapi" / "runback-v1.json"


def main() -> None:
    document = json.dumps(openapi_document(create_app()), indent=2, sort_keys=True, ensure_ascii=False) + "\n"

    if sys.argv[1:] == ["-"]:
        sys.stdout.write(document)
        return

    if sys.argv[1:]:
        sys.exit("Usage: python scripts/generate_openapi.py [-]")

    OUTPUT_FILE.parent.mkdir(exist_ok=True)
    OUTPUT_FILE.write_text(document, encoding="utf-8")


if __name__ == "__main__":
    main()
