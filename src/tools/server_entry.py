"""PyInstaller entry point: kai-server.exe serve | work | doctor | ..."""
import multiprocessing
import sys

from kai.__main__ import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())
