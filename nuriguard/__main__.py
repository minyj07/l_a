"""``python -m nuriguard`` : 인자가 없으면 GUI, 있으면 CLI."""

import multiprocessing
import sys


def _main() -> int:
    multiprocessing.freeze_support()
    if len(sys.argv) > 1:
        from .cli import main as cli_main

        return cli_main()
    from .gui.app import main as gui_main

    return gui_main()


if __name__ == "__main__":
    sys.exit(_main())
