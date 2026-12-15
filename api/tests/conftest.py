import pathlib
import sys

# Los servicios se importan como `services.*` (igual que en api/main.py).
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
