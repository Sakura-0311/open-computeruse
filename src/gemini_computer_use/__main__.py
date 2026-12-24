"""Keep existing python -m launchers working during the rename."""

from open_computeruse.__main__ import main

if __name__ == "__main__":
    raise SystemExit(main())
