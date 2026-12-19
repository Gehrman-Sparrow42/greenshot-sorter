import json
import os
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import sorter
from routing import Routing
from sharex_history import CaptureInfo, ShareXHistory


def make_history(path, rows):
    con = sqlite3.connect(path)
    con.execute(
        "CREATE TABLE History (Id INTEGER PRIMARY KEY AUTOINCREMENT, FileName TEXT, "
        "FilePath TEXT, DateTime TEXT, Type TEXT, Host TEXT, URL TEXT, ThumbnailURL TEXT, "
        "DeletionURL TEXT, ShortenedURL TEXT, Tags TEXT)"
    )
    for file_path, tags in rows:
        con.execute(
            "INSERT INTO History (FileName, FilePath, Tags) VALUES (?, ?, ?)",
            (Path(file_path).name, str(file_path), json.dumps(tags)),
        )
    con.commit()
    con.close()


def test_history_returns_full_title_and_process_for_exact_path(tmp_path):
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    capture = inbox / "2026-12-19 17_15_41-Long_title.png"
    capture.write_bytes(b"png")
    other = tmp_path / "elsewhere" / capture.name
    db = tmp_path / "History.db"
    make_history(
        db,
        [
            (capture, {"WindowTitle": "Long title? - Example", "ProcessName": "floorp"}),
            (other, {"WindowTitle": "Wrong", "ProcessName": "x"}),
        ],
    )
    info = ShareXHistory(db, wait=0).lookup(capture)
    assert info == CaptureInfo("Long title? - Example", "floorp")


def test_history_missing_row_or_database_falls_back_quickly(tmp_path):
    capture = tmp_path / "2026-12-19 17_15_41-x.png"
    capture.write_bytes(b"png")
    assert ShareXHistory(tmp_path / "missing.db").lookup(capture) is None
    db = tmp_path / "History.db"
    make_history(db, [])
    old = time.time() - 3600
    os.utime(capture, (old, old))
    started = time.monotonic()
    assert ShareXHistory(db, wait=5).lookup(capture) is None
    assert time.monotonic() - started < 1  # Old files are not waited for.


def test_history_tolerates_corrupt_database(tmp_path):
    capture = tmp_path / "2026-12-19 17_15_41-x.png"
    capture.write_bytes(b"png")
    db = tmp_path / "History.db"
    db.write_bytes(b"not a database")
    assert ShareXHistory(db, wait=0).lookup(capture) is None


def test_process_name_adds_routing_evidence(tmp_path):
    router = Routing(tmp_path)
    # A truncated browser title without its suffix is still a browser capture.
    assert router.classify("Some page", "floorp.exe").parts == ("Browser", "Unsorted")
    assert router.classify("Some page").parts == ()
    assert router.classify("Example Show Episode 08", "PotPlayerMini64").parts == (
        "PotPlayer",
        "Example Show",
    )
    assert router.classify("Main Window", "shadPS4").parts == ("Bloodborne",)
    # Title evidence for native apps is kept even when the process is a browser host.
    (tmp_path / "Games" / "The Bazaar").mkdir(parents=True)
    router = Routing(tmp_path)
    assert router.classify("The Bazaar", "msedge").parts == ("Games", "The Bazaar")


def test_inbox_uses_metadata_for_route_name_and_index(tmp_path):
    root = tmp_path / "archive"
    root.mkdir()
    capture = root / "2026-12-19 17_15_41-Example_Series_Chapter_12_-_Man.png"
    capture.write_bytes(b"png")
    db = tmp_path / "History.db"
    title = "Example Series Chapter 12 - MangaDex — Ablaze Floorp"
    make_history(db, [(capture, {"WindowTitle": title, "ProcessName": "floorp"})])
    index = tmp_path / "capture_index.jsonl"
    inbox = sorter.Inbox(
        root, root / "Unsorted", Routing(root), None, ShareXHistory(db, wait=0), index
    )
    inbox.submit(capture)
    inbox.close()
    folder = root / "Browser" / "Manga" / "Example Series" / "Chapter 12" / "MangaDex"
    assert [p.name for p in folder.iterdir()] == [f"2026-12-19 17_15_41-{title}.png"]
    entry = json.loads(index.read_text(encoding="utf-8"))
    assert entry["window_title"] == title
    assert entry["process"] == "floorp"
    assert entry["metadata"] == "sharex"
    assert entry["route"] == "Browser/Manga/Example Series/Chapter 12/MangaDex"


def test_capture_filename_sanitizes_recorded_title():
    name = "2026-12-19 17_15_41-20_dolar_kaç_tl_-_Google.png"
    assert (
        sorter.capture_filename(name, "20 dolar kaç tl? - Google: Search")
        == "2026-12-19 17_15_41-20 dolar kaç tl - Google Search.png"
    )
    assert sorter.capture_filename(name, "???") == (
        "2026-12-19 17_15_41-20 dolar kaç tl - Google.png"
    )


def test_untitled_sharex_capture_is_filed_without_flash(tmp_path):
    root = tmp_path / "archive"
    root.mkdir()
    router = Routing(root)
    capture = root / "2026-12-19 17_21_01-%t.png"
    capture.write_bytes(b"png")
    title, route = sorter.classify_file(capture, router)
    assert (title, route.parts, route.unresolved) == ("", (), False)
    assert sorter.capture_filename(capture.name) == "2026-12-19 17_21_01-Untitled.png"
    game = CaptureInfo("", "shadPS4")
    assert sorter.classify_file(capture, router, game)[1].parts == ("Bloodborne",)
    assert (
        sorter.capture_filename(capture.name, "", "shadPS4")
        == "2026-12-19 17_21_01-shadPS4.png"
    )
