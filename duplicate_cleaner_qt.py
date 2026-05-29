#!/usr/bin/env python
from __future__ import annotations

import multiprocessing


def main() -> int:
    multiprocessing.freeze_support()
    from qt.app import main as _main
    return _main()


if __name__ == "__main__":
    raise SystemExit(main())
