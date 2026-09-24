"""PyInstaller 진입점: NuriGuard.exe (GUI)."""
import multiprocessing
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()  # sLLM 별도 프로세스(spawn) 지원
    from nuriguard.gui.app import main

    sys.exit(main())
