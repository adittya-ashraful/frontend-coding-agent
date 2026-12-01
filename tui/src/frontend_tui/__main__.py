"""CLI entrypoint for `frontend-tui` (`python -m frontend_tui`)."""

from __future__ import annotations

import sys

from frontend_tui.app import FrontendTUIApp
from frontend_tui.config import parse_cli_config


def main(argv: list[str] | None = None) -> int:
    config = parse_cli_config(argv)
    app = FrontendTUIApp(config=config)
    app.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
