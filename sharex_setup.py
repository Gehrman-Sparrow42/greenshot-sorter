"""Configure ShareX to feed the sorter the way Greenshot used to.

Run while ShareX is closed (ShareX rewrites its configs on exit):

    ShareX.exe -ExitShareX
    python sharex_setup.py
    ShareX.exe -silent

Settings: F13 region, F14 active window, Ctrl+8 full screen, Shift+PrintScreen
last region; PNG saved straight into the inbox and copied to the clipboard;
HDR screenshot color correction on; a quiet custom capture chime
(assets/capture.wav) instead of ShareX's own sound; no toasts or uploads.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
from pathlib import Path

PROJECT = Path(__file__).resolve().parent
CAPTURE_SOUND = PROJECT / "assets" / "capture.wav"
NAME_PATTERN = "%y-%mo-%d %h_%mi_%s-%t"  # Same shape as the old Greenshot names.
HOTKEYS = [
    ("F13", "RectangleRegion"),
    ("PrintScreen, Shift", "LastRegion"),
    ("F14", "ActiveWindow"),
    ("D8, Control", "PrintScreen"),
]


def _set_everywhere(node, key, value):
    if isinstance(node, dict):
        if key in node:
            node[key] = value
        for child in node.values():
            _set_everywhere(child, key, value)
    elif isinstance(node, list):
        for child in node:
            _set_everywhere(child, key, value)


def configure_application(app: dict, inbox: Path) -> None:
    app.update(
        UseCustomScreenshotsPath=True,
        CustomScreenshotsPath=str(inbox),
        CustomScreenshotsPath2=str(inbox),
        SaveImageSubFolderPattern="",
        SaveImageSubFolderPatternWindow="",
        DisableUpload=True,
        ShowStartScreen=False,
    )
    task = app["DefaultTaskSettings"]
    task["AfterCaptureJob"] = "CopyImageToClipboard, SaveImageToFile"
    task["GeneralSettings"].update(
        PlaySoundAfterCapture=CAPTURE_SOUND.is_file(),
        UseCustomCaptureSound=CAPTURE_SOUND.is_file(),
        CustomCaptureSoundPath=str(CAPTURE_SOUND) if CAPTURE_SOUND.is_file() else "",
        PlaySoundAfterUpload=False,
        PlaySoundAfterAction=False,
        ShowToastNotificationAfterTaskCompleted=False,
    )
    task["ImageSettings"].update(ImageFormat="PNG", ImageAutoUseJPEG=False)
    task["CaptureSettings"].update(
        HDRScreenshotColorCorrection=True, ShowCursor=False, CaptureShadow=False
    )
    task["UploadSettings"].update(
        NameFormatPattern=NAME_PATTERN, NameFormatPatternActiveWindow=NAME_PATTERN
    )
    _set_everywhere(task, "FileExistAction", "UniqueName")
    _set_everywhere(task, "RegionCaptureDisableAnnotation", True)


def configure_hotkeys(config: dict) -> None:
    template = json.loads(json.dumps(config["Hotkeys"][0]["TaskSettings"]))
    config["Hotkeys"] = [
        {
            "HotkeyInfo": {"Hotkey": key, "Win": False},
            "TaskSettings": {**json.loads(json.dumps(template)), "Description": "", "Job": job},
        }
        for key, job in HOTKEYS
    ]


def sharex_running() -> bool:
    if os.name != "nt":
        return False
    result = subprocess.run(
        ["tasklist", "/FI", "IMAGENAME eq ShareX.exe", "/NH"],
        capture_output=True,
        text=True,
        check=False,
    )
    return "ShareX.exe" in result.stdout


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--personal", type=Path, default=Path.home() / "Documents" / "ShareX",
        help="ShareX personal folder holding ApplicationConfig.json",
    )
    parser.add_argument(
        "--inbox",
        type=Path,
        default=Path(os.getenv("GREENSHOT_SOURCE_DIR", PROJECT.parent / "GREENSHOT DB")),
    )
    args = parser.parse_args()
    if sharex_running():
        parser.error("close ShareX first (ShareX.exe -ExitShareX); it rewrites configs on exit")
    for name, configure in (
        ("ApplicationConfig.json", lambda data: configure_application(data, args.inbox.resolve())),
        ("HotkeysConfig.json", configure_hotkeys),
    ):
        path = args.personal / name
        if not path.is_file():
            parser.error(f"{path} not found; start and exit ShareX once to create it")
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        configure(data)
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Updated {path}")


if __name__ == "__main__":
    main()
