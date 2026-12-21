import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import sorter
import windows_apps
from haiku_classifier import HaikuClassifier
from routing import Route, Routing
from sharex_history import CaptureInfo


def games(*names):
    return lambda process: process.casefold() in names


@pytest.mark.parametrize(
    ("title", "process", "expected"),
    [
        ("SilverPalace", "SilverPalaceClient-Win64-Shipping", ("Games", "Silver Palace")),
        ("ELDEN RING™", "eldenring", ("Games", "ELDEN RING")),
        ("Rocket League (64-bit, DX11, Cooked)", "eldenring", ("Games", "Rocket League")),
        ("", "SomeGame-Win64-Shipping", ("Games", "Some Game")),
        ("Trip plan — Claude", "claude", ("Applications", "Claude")),
        # A chat about a game is still a capture of the chat program.
        ("Bloodborne settings — Claude", "claude", ("Applications", "Claude")),
        ("a.py - Tools - Visual Studio Code", "Code.exe", ("Applications", "Visual Studio Code")),
        ("Rapor.docx - Word", "WINWORD", ("Applications", "Word")),
        ("(3) WhatsApp", "WhatsApp.Root", ("Applications", "WhatsApp")),
        ("Task Switching", "explorer", ("Applications", "Windows")),
        ("Untold", "someTool", ("Applications", "Some Tool")),
    ],
)
def test_programs_are_filed_without_a_model(tmp_path, title, process, expected):
    route = Routing(tmp_path, is_game=games("eldenring")).classify(title, process)
    assert (route.parts, route.unresolved) == (expected, False)


def test_host_processes_and_unknown_pages_stay_unresolved(tmp_path):
    router = Routing(tmp_path)
    assert router.classify("Minecraft 1.21", "javaw").unresolved
    assert router.classify("Some page — Ablaze Floorp", "floorp").unresolved
    # An unlisted browser is still recognised by its title suffix.
    assert router.classify("Some page - Firefox", "newbrowser").parts[0] == "Browser"


def test_existing_folder_matches_despite_spacing(tmp_path):
    (tmp_path / "Games" / "Stellar Blade").mkdir(parents=True)
    assert Routing(tmp_path).classify("StellarBlade").parts == ("Games", "Stellar Blade")


def test_program_folder_is_learned_and_forgotten_with_the_folder(tmp_path):
    index = tmp_path / "index.jsonl"
    entries = [
        {"process": "PBZ", "route": "Games/Phantom Blade Zero", "unresolved": False},
        {"process": "Old", "route": "Games/Deleted", "unresolved": False},
        {"process": "javaw", "route": "Games/Phantom Blade Zero", "unresolved": False},
    ]
    index.write_text("\n".join(map(json.dumps, entries)) + "\nbroken\n", encoding="utf-8")
    (tmp_path / "Games" / "Phantom Blade Zero").mkdir(parents=True)
    router = Routing(tmp_path)
    sorter.learn_programs(index, router)
    assert router.classify("Loading 42%", "PBZ").parts == ("Games", "Phantom Blade Zero")
    assert set(router.learned) == {"pbz"}
    sorter.learn_programs(tmp_path / "missing.jsonl", router)


def test_watcher_learns_program_while_running(tmp_path):
    root = tmp_path / "archive"
    root.mkdir()

    class History:
        titles = iter(["My Game", "Boss fight 60 FPS"])

        def lookup(self, _path):
            return CaptureInfo(next(self.titles), "mygame")

    router = Routing(root, is_game=games("mygame"))
    inbox = sorter.Inbox(root, root / "Unsorted", router, None, History())
    for second in (1, 2):
        capture = root / f"2026-12-21 10_00_0{second}-x.png"
        capture.write_bytes(b"png")
        inbox.process(capture)
    inbox.close()
    assert len(list((root / "Games" / "My Game").iterdir())) == 2


def test_program_correction_overrides_detection(tmp_path):
    corrections = tmp_path / "corrections.json"
    corrections.write_text(
        json.dumps({"processes": {"PBZ.exe": ["Games", "Phantom"]}}), encoding="utf-8"
    )
    assert Routing(tmp_path, corrections).classify("x", "pbz").parts == ("Games", "Phantom")


def test_game_detection_uses_windows_list_library_and_exclusions(tmp_path, monkeypatch):
    unity = tmp_path / "unity"
    unity.mkdir()
    (unity / "UnityPlayer.dll").write_bytes(b"")
    paths = {
        "pbz": Path(r"C:\Games\Phantom Blade Zero\PBZ.exe"),
        "indie": unity / "indie.exe",
        "code": Path(r"C:\Program Files\Microsoft VS Code\Code.exe"),
        "wallpaper64": Path(r"C:\Steam\steamapps\common\wallpaper_engine\wallpaper64.exe"),
    }
    monkeypatch.setattr(windows_apps, "registered_games", lambda: {"control_dx12"})
    monkeypatch.setattr(windows_apps, "running_path", lambda p: paths.get(p.casefold()))
    found = {p for p in (*paths, "Control_DX12", "gone") if windows_apps.is_game(p)}
    assert found == {"pbz", "indie", "Control_DX12"}


@pytest.mark.parametrize(
    ("category", "site", "expected"),
    [
        ("Study", "", ("Browser", "Study")),
        ("AI", "chatgpt.com", ("Browser", "AI", "ChatGPT")),
        # An unknown site gets the category folder, not a folder of its own.
        ("Reference", "example.com", ("Browser", "Reference")),
    ],
)
def test_web_pages_are_filed_by_category(tmp_path, category, site, expected):
    from PIL import Image

    image = tmp_path / "x.png"
    Image.new("RGB", (4, 4)).save(image)
    quotes = {"category": category, "subject": "One-off title", "installment": "", "site": site}
    reply = json.dumps(
        {"category": category, "subject": "One-off title", "installment": "", "site": site, "quotes": quotes}
    )
    classifier = HaikuClassifier(Routing(tmp_path), request=lambda *a, **k: reply)
    local = Route(("Browser", "Unsorted"), "unknown browser content", True)
    assert classifier.resolve("Page — Ablaze Floorp", image, local).parts == expected
