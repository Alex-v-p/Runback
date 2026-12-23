"""Logging of the API and the worker: to standard error, where Docker collects it.

Never log a query string, search words, note text, credentials or cookies.
"""

import logging


def configure_logging() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
