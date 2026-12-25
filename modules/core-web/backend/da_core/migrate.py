import sys
from pathlib import Path

from alembic import command
from alembic.config import Config


def apply() -> None:
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).parent / "migrations"))
    command.upgrade(config, "head")


if __name__ == "__main__":
    try:
        apply()
    except Exception as exc:
        print(f"DA migration failed ({type(exc).__name__})", file=sys.stderr)
        raise SystemExit(1) from None
