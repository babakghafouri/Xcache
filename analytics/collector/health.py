import time
from pathlib import Path
p = Path('/state/heartbeat')
raise SystemExit(0 if p.exists() and time.time() - p.stat().st_mtime < 90 else 1)
