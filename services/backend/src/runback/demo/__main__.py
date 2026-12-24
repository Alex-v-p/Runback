"""Fills the demo sources volume once: `python -m runback.demo`. Exits at once when it is filled."""

import logging
import sys

from runback.core.config import get_settings
from runback.demo.service import DemoLibraryError, build_demo_library

logger = logging.getLogger("runback.demo")


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    settings = get_settings()

    if settings.mode != "demo" or settings.host_sources:
        logger.info("Not a demo library: nothing to build")
        return 0

    try:
        added = build_demo_library(settings.sources_root, settings.demo_fixtures_dir, settings.demo_library)
    except DemoLibraryError as error:
        logger.error("%s", error)
        return 1

    logger.info("Added %s", ", ".join(added) if added else "nothing: the demo library is complete")
    return 0


if __name__ == "__main__":
    sys.exit(main())
