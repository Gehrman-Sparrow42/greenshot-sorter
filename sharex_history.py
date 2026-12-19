"""Read the window title and process ShareX recorded for a saved capture.

ShareX writes `%t` into filenames with spaces replaced by underscores and the
title truncated, but its History.db keeps the full window title and the process
name in the row's Tags JSON. The row appears when the capture task completes,
shortly after the file itself, so recent files are polled briefly.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CaptureInfo:
    window_title: str
    process_name: str


def default_history_path() -> Path:
    configured = os.getenv("GREENSHOT_SHAREX_HISTORY")
    if configured:
        return Path(configured)
    return Path.home() / "Documents" / "ShareX" / "History.db"


class ShareXHistory:
    def __init__(self, path: Path | None = None, wait=3.0, recent=60.0, interval=0.25):
        self.path = Path(path) if path else default_history_path()
        self.wait = wait  # How long to wait for the row of a just-written file.
        self.recent = recent  # Files older than this are not waited for.
        self.interval = interval
        self._warned = False

    def lookup(self, capture: Path) -> CaptureInfo | None:
        if not self.path.is_file():
            return None
        try:
            age = time.time() - capture.stat().st_mtime
        except OSError:
            return None
        deadline = time.monotonic() + (self.wait if age < self.recent else 0)
        while True:
            info = self._query(capture)
            if info or time.monotonic() >= deadline:
                return info
            time.sleep(self.interval)

    def _query(self, capture: Path) -> CaptureInfo | None:
        wanted = os.path.normcase(os.path.abspath(capture))
        try:
            uri = self.path.resolve().as_uri() + "?mode=ro"
            with closing(sqlite3.connect(uri, uri=True, timeout=1)) as con:
                rows = con.execute(
                    "SELECT FilePath, Tags FROM History WHERE FileName = ? ORDER BY Id DESC",
                    (capture.name,),
                ).fetchall()
        except sqlite3.Error as exc:
            if not self._warned:
                logger.warning("ShareX history unavailable (%s): %s", self.path, exc)
                self._warned = True
            return None
        for file_path, tags in rows:
            if not file_path or os.path.normcase(os.path.abspath(file_path)) != wanted:
                continue
            try:
                data = json.loads(tags or "{}")
            except ValueError:
                return None
            if not isinstance(data, dict):
                return None
            title = str(data.get("WindowTitle") or "").strip()
            process = str(data.get("ProcessName") or "").strip()
            return CaptureInfo(title, process) if title or process else None
        return None
