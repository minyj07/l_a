"""PyInstaller 진입점: nuriguard-cli.exe (명령줄)."""
import multiprocessing
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()
    from nuriguard.cli import main

    sys.exit(main())
