"""Decide from Windows itself whether a captured process is a game."""

from __future__ import annotations

import re
import winreg
from pathlib import Path, PureWindowsPath

import psutil

GAME_LIST = r"System\GameConfigStore\Children"
# These live beside or inside game libraries but are ordinary applications.
NOT_GAMES = {
    "steam",
    "steamwebhelper",
    "epicgameslauncher",
    "epicwebhelper",
    "riotclientservices",
    "riotclientux",
    "riot client",
    "eadesktop",
    "ealauncher",
    "battle.net",
    "ubisoftconnect",
    "upc",
    "galaxyclient",
    "playnite.desktopapp",
    "playnite.fullscreenapp",
    "wallpaper32",
    "wallpaper64",
    "wallpaperengine",
}
LIBRARY = re.compile(
    r"(?i)\\(?:steamapps\\common|games|epic games|riot games|xboxgames|gog games|gog galaxy\\games)\\"
)


def registered_games() -> set[str]:
    """Return lowercase executable names Windows Game Bar has recognised as games."""
    names = set()
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, GAME_LIST) as parent:
            for index in range(winreg.QueryInfoKey(parent)[0]):
                with winreg.OpenKey(parent, winreg.EnumKey(parent, index)) as child:
                    try:
                        path, _ = winreg.QueryValueEx(child, "MatchedExeFullPath")
                    except FileNotFoundError:
                        continue
                    names.add(PureWindowsPath(str(path)).stem.casefold())
    except OSError:
        pass  # The list is optional evidence.
    return names


def running_path(process: str) -> Path | None:
    """Return the executable of a running process given its name without .exe."""
    wanted = {process.casefold(), process.casefold() + ".exe"}
    for candidate in psutil.process_iter(["name"]):
        if (candidate.info["name"] or "").casefold() not in wanted:
            continue
        try:
            return Path(candidate.exe())
        except (psutil.Error, OSError):
            continue  # Anti-cheat can hide the path; another instance may not.
    return None


def is_game(process: str) -> bool:
    """Return whether the process (name without .exe) is a game."""
    key = process.casefold()
    if key in NOT_GAMES:
        return False
    if key in registered_games():
        return True
    path = running_path(process)
    return path is not None and (
        bool(LIBRARY.search(str(path))) or (path.parent / "UnityPlayer.dll").is_file()
    )
