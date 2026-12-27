"""Try the Grid Keeper page with made-up data. Needs only Python 3, no hardware and nothing to install:  python3 demo.py"""
import runpy, sys
from pathlib import Path
sys.argv = ["gk.py", sys.argv[1] if sys.argv[1:] else "8000", "demo"]
try: runpy.run_path(str(Path(__file__).resolve().parent / "lora" / "test" / "web" / "gk.py"), run_name="__main__")
except KeyboardInterrupt: pass
