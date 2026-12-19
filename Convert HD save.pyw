"""Double-click to open the converter window (Windows opens .pyw files with Python without a console window)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from nocturne_save import gui  # noqa: E402

gui.main()
