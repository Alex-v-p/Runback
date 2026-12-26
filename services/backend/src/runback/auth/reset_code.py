"""Creates a password reset code. Run it on the server: `python -m runback.auth.reset_code`.

With Docker Compose: `docker compose exec api python -m runback.auth.reset_code`.
"""

import sys

from runback.auth import service
from runback.core.config import get_settings
from runback.core.db import configure_database, create_database_engine, session_scope


def main() -> int:
    engine = create_database_engine(get_settings().database_url.get_secret_value())
    configure_database(engine)

    try:
        return print_reset_code()
    finally:
        engine.dispose()


def print_reset_code() -> int:
    with session_scope() as db:
        code = service.create_reset_code(db) if service.is_set_up(db) else None

    if code is None:
        sys.stderr.write("Runback is not set up yet. Open it in the browser and choose a password.\n")
        return 1

    # Standard output of this command only: never the log.
    sys.stdout.write(
        f"Reset code: {code}\nIt works once, for 15 minutes. Enter it on the password reset page.\n"
    )

    return 0


if __name__ == "__main__":
    sys.exit(main())
