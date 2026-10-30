import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from restraintcalc.server import main; main(open_browser=False, port=8775)
