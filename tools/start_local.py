"""Cross-platform local launcher: one web process, no crawlers or external AI calls."""
from __future__ import annotations

import json
import os
import sys
import threading
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)
os.environ["JOBTRACK_SHARE"] = "0"

from src.config import local_port

PORT = local_port()
URL = f"http://127.0.0.1:{PORT}"


def main():
    try:
        with urllib.request.urlopen(URL + "/api/workspace/health", timeout=1) as response:
            if json.load(response).get("app") == "JobTrack":
                if os.environ.get("JOBTRACK_NO_BROWSER") != "1":
                    webbrowser.open(URL + "/workspace")
                print("JobTrack 已在运行，已打开工作台。")
                return
    except (OSError, ValueError, urllib.error.URLError):
        pass
    (ROOT / "data").mkdir(exist_ok=True)
    from src.config import get
    from sqlalchemy.engine import make_url
    import sqlite3
    from datetime import datetime
    database = make_url(os.environ.get("JOBTRACK_DB_URL") or get("database", "url", default="sqlite:///./data/jobtrack.db"))
    if database.get_backend_name() == "sqlite" and database.database and Path(database.database).is_file():
        directory = Path(database.database).resolve().parent / "backups"
        directory.mkdir(exist_ok=True)
        target = directory / ("before-start-" + datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".db")
        with sqlite3.connect(database.database) as source, sqlite3.connect(target) as destination:
            source.backup(destination)
        print("启动前已备份数据库：", target.name)
    import uvicorn
    print("工作台：", URL + "/workspace", "\n关闭此窗口或按 Ctrl+C 可停止。")
    if os.environ.get("JOBTRACK_NO_BROWSER") != "1":
        threading.Timer(1.2, lambda: webbrowser.open(URL + "/workspace")).start()
    uvicorn.run("app:app", host="127.0.0.1", port=PORT)


if __name__ == "__main__":
    main()
