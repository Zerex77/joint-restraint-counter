"""Start Joint Restraint Counter (double-click the .exe or run: python run_app.py)."""
import multiprocessing
from restraintcalc.server import main

if __name__ == '__main__':
    multiprocessing.freeze_support()
    main()
