"""Module entrypoint: `python -m jarwes` or `python -m jarwes login`."""

from __future__ import annotations

import sys


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] in {"login", "auth"}:
        sys.argv = [sys.argv[0], *sys.argv[2:]]
        from jarwes.login import main as login_main

        return login_main()

    from jarwes.bridge import main as bridge_main

    return bridge_main()


if __name__ == "__main__":
    raise SystemExit(main())
