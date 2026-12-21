from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Route:
    parts: tuple[str, ...]
    reason: str
    unresolved: bool = False


def safe_component(value: str) -> str:
    """Return one safe Windows folder component, or an empty string."""
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", str(value))
    value = re.sub(r"\s+", " ", value).strip(" .")
    if (
        not value
        or value in {".", ".."}
        or re.match(r"(?i)^(?:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\.|$)", value)
    ):
        return ""
    return (
        value.encode("utf-16-le")[:510]
        .decode("utf-16-le", errors="ignore")
        .rstrip(" .")
    )


def _key(value: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", value)).strip().casefold()


def _compact(value: str) -> str:
    """Key that ignores spaces and punctuation, so SilverPalace matches Silver Palace."""
    return "".join(c for c in _key(value) if c.isalnum())


SITES = {
    "mangadex": "MangaDex",
    "asura scans": "Asura Scans",
    "asura comic": "Asura Scans",
    "asuracomic": "Asura Scans",
    "reaper scans": "Reaper Scans",
    "flame scans": "Flame Scans",
    "flame comics": "Flame Scans",
    "luminous scans": "Luminous Scans",
    "void scans": "Void Scans",
    "drake scans": "Drake Scans",
    "night scans": "Night Scans",
    "surya scans": "Surya Scans",
    "webtoon": "Webtoon",
    "webtoons": "Webtoon",
    "bilibili": "Bilibili",
    "tapas": "Tapas",
    "tappytoon": "Tappytoon",
    "mangaplus": "MangaPlus",
    "bato.to": "Bato.to",
    "batoto": "Bato.to",
    "manhuaplus": "ManhuaPlus",
    "mangakakalot": "MangaKakalot",
    "manganelo": "MangaNelo",
    "vyvymanga": "Vyvymanga",
    "mangareader": "MangaReader",
    "mangapark": "MangaPark",
    "kun manga": "Kun Manga",
    "harimanga": "Harimanga",
    "toongod": "ToonGod",
    "hivetoon": "Hivetoon",
    "nhentai": "nhentai",
}
BROWSERS = r"(?:Google Chrome|Chrome|Mozilla Firefox|Firefox|Microsoft Edge|Edge|Opera GX|Opera|Brave|Vivaldi|Arc|Zen Browser|Zen|Thorium|LibreWolf|Waterfox|Ablaze Floorp|Ablaze Fl|Ablaze|Floorp)"
TRUNCATED_BROWSERS = r"(?:Li(?:b(?:r(?:e(?:W(?:o(?:l(?:f)?)?)?)?)?)?)?|Fir(?:e(?:f(?:o(?:x)?)?)?)?|Chr(?:o(?:m(?:e)?)?)?|Edg(?:e)?|Bra(?:v(?:e)?)?|Ope(?:r(?:a(?:\s+GX)?)?)?|Viv(?:a(?:l(?:d(?:i)?)?)?)?|Flo(?:o(?:r(?:p)?)?)?|Wat(?:e(?:r(?:f(?:o(?:x)?)?)?)?)?|Zen(?:\s+Br(?:o(?:w(?:s(?:e(?:r)?)?)?)?)?)?)"
BROWSER_SUFFIX = re.compile(
    r"(?i)(?:(?:\s*[-|–—_]\s*|^)"
    + BROWSERS
    + r"|\s*[-|–—_]\s*"
    + TRUNCATED_BROWSERS
    + r")\s*$"
)
CHAPTER = re.compile(
    r"(?i)\b(chapter|episode|volume|vol|ch|ep|capitulo|cap)\.?\s*(\d+(?:[.]\d+)?)\b"
)
YOUTUBE = re.compile(r"(?i)(?<!\w)(?:youtube|youtu\.be)(?!\w)")
GAME_ALIASES = {
    "bloodborne": "Bloodborne",
    "shadps4": "Bloodborne",
    "v rising": "V Rising",
    "vrising": "V Rising",
    "persona 5 royal": "Persona 5 Royal",
    "onimusha_ way of the sword": "Onimusha",
    "onimusha way of the sword": "Onimusha",
    "onimusha: way of the sword": "Onimusha",
    "ff16": "Final Fantasy XVI",
    "dos ii _ de (2560x1440) - (dx11) - (x64) - (7 wt)": "Divinity Original Sin 2",
    "guigubahuang": "Tale of Immortal",
    "rivals": "Marvel Rivals",
    "sonsoftheforest": "Sons of the Forest",
    "mortalshell2": "Mortal Shell 2",
    "ghostrunner2": "Ghostrunner 2",
    "nier_automata": "NieR Automata",
    "nte": "Neverness to Everness",
    "shiftatmidnight": "Shift at Midnight",
    "portal with rtx - direct3d 9": "Portal with RTX",
    "horizon forbidden west™ complete edition": "Horizon Forbidden West",
    "tetris® effect_ connected": "Tetris Effect Connected",
    "kino der toten · multiplayer": "Call of Duty Black Ops",
    "steins;gate re_boot": "Steins;Gate ReBoot",
    "gargantua — relativistic black hole": "Gargantua Black Hole Visualizer",
}


PLATFORMS = {
    "twitch": ("Video", "Twitch"),
    "reddit": ("Social", "Reddit"),
    "wikipedia": ("Reference", "Wikipedia"),
    "google search": ("Search", "Google Search"),
    "tiktok": ("Video", "TikTok"),
    "x.com": ("Social", "X.com"),
    "twitter": ("Social", "Twitter"),
    "google gemini": ("AI", "Google Gemini"),
    "grok": ("AI", "Grok"),
    "chatgpt": ("AI", "ChatGPT"),
    "claude": ("AI", "Claude"),
    "github": ("Development", "GitHub"),
    "whatsapp": ("Social", "WhatsApp"),
    "colab": ("Docs", "Colab"),
}


GENERIC_TITLES = {"greenshot", "screenshot", "untitled", "new tab", "image", "desktop"}

# Executable names (without .exe) reported by the capture tool for the captured window.
BROWSER_PROCESSES = {
    "chrome", "firefox", "msedge", "opera", "brave", "vivaldi", "arc", "zen",
    "thorium", "librewolf", "waterfox", "floorp",
}
PLAYER_PROCESSES = {"potplayer", "potplayer64", "potplayermini", "potplayermini64"}
# These run many unrelated programs, so their name says nothing about the content.
HOST_PROCESSES = {
    "applicationframehost", "wwahost", "msedgewebview2", "java", "javaw", "python",
    "pythonw", "electron", "nw", "hl2", "dosbox", "retroarch",
}
SYSTEM_APPS = {
    "explorer": "Windows",
    "searchhost": "Windows",
    "startmenuexperiencehost": "Windows",
    "shellexperiencehost": "Windows",
    "shellhost": "Windows",
    "lockapp": "Windows",
    "taskmgr": "Task Manager",
}
UNREAL_GAME = re.compile(r"(?i)[-_](?:win64|win32|wingdk)[-_]shipping$")


def process_key(process: str) -> str:
    return re.sub(r"(?i)\.exe$", "", _key(process or ""))


def _spaced(name: str) -> str:
    """Split a single CamelCase word; leave names that already have spaces alone."""
    if " " in name:
        return name
    return re.sub(r"(?<=[a-z]{2})(?=[A-Z][a-z]{2})", " ", name)


class Routing:
    def __init__(self, root: Path, corrections: Path | None = None, is_game=None):
        self.root = Path(root)
        self.is_game = is_game or (lambda process: False)
        self.learned: dict[str, tuple[str, ...]] = {}
        data = {}
        if corrections is not None and Path(corrections).exists():
            with Path(corrections).open(encoding="utf-8-sig") as file:
                data = json.load(file)
        self.exact = {
            _key(title): self._correction(title, parts)
            for title, parts in data.get("exact_titles", {}).items()
        }
        self.process_routes = {
            process_key(process): self._correction(process, parts)
            for process, parts in data.get("processes", {}).items()
        }
        self.series_aliases = self._aliases(data.get("series_aliases", {}))
        self.site_aliases = {_key(k): v for k, v in SITES.items()}
        self.site_aliases.update(self._aliases(data.get("site_aliases", {})))
        self.known = {}
        if self.root.is_dir():
            excluded = {
                "browser",
                "browser screenshots",
                "manga",
                "potplayer",
                "unsorted",
                "media",
                "games",
                "applications",
            }
            self.known = {
                _key(p.name): p.name
                for p in self.root.iterdir()
                if p.is_dir()
                and _key(p.name) not in excluded | GENERIC_TITLES
                and safe_component(p.name) == p.name
            }
        self.grouped_known: dict[str, tuple[str, ...]] = {}
        for group_name in ("Games", "Applications"):
            group_dir = self.root / group_name
            if not group_dir.is_dir():
                continue
            for p in group_dir.iterdir():
                if (
                    p.is_dir()
                    and _key(p.name) not in GENERIC_TITLES
                    and safe_component(p.name) == p.name
                ):
                    self.grouped_known.setdefault(_key(p.name), (group_name, p.name))
        self.compact_known = {
            _compact(key): parts
            for key, parts in [
                *self.grouped_known.items(),
                *((key, (name,)) for key, name in self.known.items()),
            ]
            if len(_compact(key)) >= 4
        }
        self.site_names = {
            _compact(name): name
            for name in [
                "YouTube",
                *(parts[1] for parts in PLATFORMS.values()),
                *self.site_aliases.values(),
            ]
        }
        manga = self.root / "Browser" / "Manga"
        self.series = (
            {_key(p.name): p.name for p in manga.iterdir() if p.is_dir()}
            if manga.is_dir()
            else {}
        )
        old_manga = self.root / "manga"
        if old_manga.is_dir():
            for p in old_manga.iterdir():
                if p.is_dir():
                    self.series.setdefault(_key(p.name), p.name)

    @staticmethod
    def _correction(name: str, parts: object) -> tuple[str, ...]:
        if (
            not isinstance(parts, list)
            or not parts
            or any(
                not isinstance(p, str)
                or not p
                or safe_component(p) != p
                or _key(p) == "unsorted"
                for p in parts
            )
        ):
            raise ValueError(f"Invalid correction route for {name!r}")
        return tuple(parts)

    @staticmethod
    def _aliases(mapping: dict) -> dict[str, str]:
        result = {}
        for alias, target in mapping.items():
            if (
                not _key(alias)
                or not isinstance(target, str)
                or not target
                or safe_component(target) != target
            ):
                raise ValueError(f"Invalid alias target for {alias!r}")
            result[_key(alias)] = target
        return result

    def canonical_series(self, value: str) -> str:
        value = safe_component(value)
        return self.series_aliases.get(_key(value), self.series.get(_key(value), value))

    def canonical_site(self, value: str) -> str:
        value = safe_component(value)
        return self.site_aliases.get(_key(value)) or self.known_site(value) or value

    def known_site(self, value: str) -> str:
        """Map a site name or domain (chatgpt.com) to its folder name, if it has one."""
        domain = re.fullmatch(r"(?i)(?:www\.)?([\w-]+)(?:\.[a-z]{2,})+", value.strip())
        for name in (value, domain[1] if domain else ""):
            if _key(name) in self.site_aliases:
                return self.site_aliases[_key(name)]
            if _compact(name) in self.site_names:
                return self.site_names[_compact(name)]
        return ""

    def _site(self, title: str) -> tuple[str, str]:
        text = _key(title)
        for alias in sorted(self.site_aliases, key=len, reverse=True):
            if re.search(r"(?<!\w)" + re.escape(alias) + r"(?!\w)", text):
                return alias, self.site_aliases[alias]
        return "", ""

    @staticmethod
    def _clean_series(value: str) -> str:
        value = re.sub(r"(?i)^\s*(?:read(?: online)?|raw)\s+", "", value)
        value = re.sub(r"(?i)^\s*\(\s*(?:s\d+|season\s+\d+)[^)]*\)\s*", "", value)
        value = re.sub(r"(?i)\s*[-|–—_]\s*read online\b.*$", "", value)
        return safe_component(value.strip(" -_|–—:·"))

    def _known_route(self, name: str) -> tuple[str, ...] | None:
        """Return an existing game or application folder for a name or its alias."""
        key = _key(name)
        if key in self.known:
            return (self.known[key],)
        if key in self.grouped_known:
            return self.grouped_known[key]
        if key in GAME_ALIASES:
            game = GAME_ALIASES[key]
            if _key(game) in self.known:
                return (self.known[_key(game)],)
            return self.grouped_known.get(_key(game), (game,))
        return self.compact_known.get(_compact(name))

    def _native_process_route(self, process: str) -> tuple[str, ...] | None:
        key = _key(process)
        if not key or key in GENERIC_TITLES:
            return None
        return self.learned.get(key) or self._known_route(process)

    def learn(self, process: str, parts: tuple[str, ...]) -> None:
        """Keep sending a program to the same folder when its window title changes."""
        key = process_key(process)
        if (
            key
            and key not in BROWSER_PROCESSES | PLAYER_PROCESSES | HOST_PROCESSES
            and len(parts) == 2
            and parts[0] in ("Games", "Applications")
        ):
            self.learned[key] = tuple(parts)

    def _new_program_route(self, title: str, process: str) -> tuple[str, ...] | None:
        """Name a folder for a program seen for the first time."""
        key = process_key(process)
        if key in SYSTEM_APPS:
            return ("Applications", SYSTEM_APPS[key])
        name = re.sub(r"(?i)\.exe$", "", process.strip())
        if UNREAL_GAME.search(name) or self.is_game(name):
            fallback = re.sub(r"(?i)[-_]?client$", "", UNREAL_GAME.sub("", name))
            label = re.sub(r"\s*\([^)]*\)|[®™©]|\s+-\s+Direct3D.*$|[\s_]+DX1[12]$", "", title)
            label = safe_component(label)
            if (
                not any(c.isalnum() for c in label)
                or len(label) > 60
                or _key(label) in GENERIC_TITLES
            ):
                label = safe_component(fallback)
            label = _spaced(label)
            return (self._known_route(label) or ("Games", label)) if label else None
        wanted = _compact(name)
        for segment in reversed(re.split(r"\s+[-|–—]\s+", title)):
            segment = safe_component(re.sub(r"^\s*(?:\(\d+\)|[●•*])\s*", "", segment))
            part = _compact(segment)
            if 3 <= len(part) <= 40 and (part in wanted or wanted in part):
                return ("Applications", segment)
        label = safe_component(_spaced(name))
        if not label:
            return None
        return ("Applications", label[0].upper() + label[1:])

    def classify(self, title: str, process: str = "") -> Route:
        """Route a window title, using the capturing process name as extra evidence."""
        title = title.strip()
        proc = process_key(process)
        if _key(title) in self.exact:
            return Route(self.exact[_key(title)], "exact correction")
        if proc in self.process_routes:
            return Route(self.process_routes[proc], "program correction")
        if not title:
            native_route = self._native_process_route(proc)
            if native_route:
                return Route(native_route, "known application or game")
            if proc and proc not in (
                BROWSER_PROCESSES | PLAYER_PROCESSES | HOST_PROCESSES
            ):
                new_route = self._new_program_route("", process)
                if new_route:
                    return Route(new_route, "new application or game")
            return Route((), "empty title", True)
        player = re.search(
            r"(?i)(?:(?:\s*[-|–—_]\s*|^)potplayer|\.(?:mkv|mp4|avi|webm|ts|flv)\s*[-|–—_]\s*(?:p(?:o(?:t(?:p(?:l(?:a(?:y(?:e(?:r)?)?)?)?)?)?)?)?)?)\s*$",
            title,
        )
        if player or proc in PLAYER_PROCESSES:
            name = (title[: player.start()] if player else title).strip()
            name = re.sub(r"(?i)\.(?:mkv|mp4|avi|webm|ts|flv)$", "", name)
            name = re.sub(r"^\[[^]]+\]\s*", "", name)
            name = re.sub(
                r"(?i)(?:(?:\s*[-–—_]\s*|[\s.]+)(?:s\d+\s*e\d+|s\d+\s*[-–—_]\s*\d{1,3}|episode\s*\d+|e\d+)|\s+[-–—_]\s+\d{2,3}(?:v\d+)?)\b.*$",
                "",
                name,
            )
            name = re.sub(
                r"(?i)\s*(?:\[(?:\d{3,4}p|[xh]26[45]|hevc|[a-f\d]{8})\]\s*)+$", "", name
            )
            if "." in name and " " not in name:
                name = name.replace(".", " ")
            name = safe_component(name)
            return (
                Route(("PotPlayer", name), "media player")
                if name
                else Route(("PotPlayer",), "player without media title", True)
            )

        browser = BROWSER_SUFFIX.search(title)
        web_title = title[: browser.start()].strip() if browser else title
        site_alias, site = self._site(web_title)
        youtube = bool(YOUTUBE.search(web_title))
        other_site = next(
            (
                parts
                for key, parts in PLATFORMS.items()
                if re.search(
                    r"(?:^|[-–—_|·]\s*|^\(\d+\)\s*)" + re.escape(key) + r"$",
                    _key(web_title),
                )
            ),
            None,
        )
        # The recorded process outranks words in a native window's title, such as a
        # chat about a game. A browser suffix still wins for unlisted browsers.
        program = bool(proc) and not browser and proc not in (
            BROWSER_PROCESSES | HOST_PROCESSES
        )
        is_web = not program and bool(browser or site or youtube or other_site)
        # Native names are exact, including legacy version/build suffix cleanup.
        native = re.sub(
            r"(?i)\s+(?:v\d[\d.\-v]*|plus\s+\d+\s+trainer.*|build\s+\d+.*|patch\s+[\d.]+.*)$",
            "",
            title,
        ).strip()
        native_route = self._known_route(native)
        if program and not native_route:
            native_route = self._native_process_route(proc)
        game = next(
            (
                mapped
                for alias, mapped in GAME_ALIASES.items()
                if re.search(r"(?<!\w)" + re.escape(alias) + r"(?!\w)", _key(web_title))
            ),
            "",
        )
        if (
            game
            and not is_web
            and not native_route
            and (not program or UNREAL_GAME.search(proc) or self.is_game(proc))
        ):
            native_route = self._known_route(game) or (game,)
        if not is_web and native_route:
            return Route(native_route, "known application or game")
        in_browser = bool(browser) or proc in BROWSER_PROCESSES
        is_web = is_web or in_browser
        if not is_web:
            # Long release names may be cut off before the player suffix.
            release = re.match(
                r"(?i)^(.+?)[.\s]S\d{1,2}E\d{1,3}(?:[.\s].*)?(?:\d{3,4}p|web[-.]?dl|bluray|h\.?26[45]|hevc|\.(?:mkv|mp4))",
                title,
            )
            if release:
                show = safe_component(release[1].replace(".", " "))
                if show:
                    return Route(("Media", show), "episode release filename")
            if program:
                new_route = self._new_program_route(native, process)
                if new_route:
                    return Route(new_route, "new application or game")

        chapter = CHAPTER.search(web_title)
        strong_marker = chapter and _key(chapter.group(1)) in {
            "chapter",
            "ch",
            "capitulo",
            "cap",
        }
        season = re.search(r"(?i)\(\s*(?:season\s*|s)(\d+)\s*\)", web_title)
        known_serial = False
        if in_browser and chapter:
            names = (web_title[: chapter.start()], web_title[chapter.end() :])
            known_serial = any(
                _key(self._clean_series(n)) in self.series for n in names
            )
            # Reader titles commonly use 'Episode N _ Series' for webtoons.
            known_serial |= bool(
                re.match(r"(?i)^episode\s+\d+(?:\.\d+)?\s+_\s+\S", web_title)
            )
        manga_evidence = (
            not youtube
            and not other_site
            and (site or strong_marker or known_serial or (season and chapter))
        )
        if manga_evidence:
            # Site titles usually appear as a separated final segment; remove only that segment.
            body = web_title
            if site_alias:
                body = re.sub(
                    r"(?i)(?:^|\s*[-|–—_»]\s*)"
                    + re.escape(site_alias)
                    + r"(?=$|\s*[-|–—_»]).*$",
                    "",
                    body,
                ).strip()
            marker = CHAPTER.search(body)
            series = body
            segment = ()
            if marker:
                before = body[: marker.start()].strip(" -_|–—:")
                after = body[marker.end() :].strip(" -_|–—:")
                # Chapter-first titles can carry a season tag before the series.
                before_clean = self._clean_series(before)
                series = (
                    before
                    if before_clean
                    and (any(c.isalpha() for c in before_clean) or not after)
                    else after
                )
                family = _key(marker.group(1))
                label = (
                    "Episode"
                    if family in {"episode", "ep"}
                    else "Volume"
                    if family in {"volume", "vol"}
                    else "Chapter"
                )
                number = "".join(
                    str(unicodedata.decimal(c)) if c.isdecimal() else c
                    for c in marker.group(2)
                )
                season_number = (
                    "".join(str(unicodedata.decimal(c)) for c in season.group(1))
                    if season
                    else ""
                )
                segment = (
                    (f"Season {season_number} " if season_number else "")
                    + label
                    + " "
                    + number,
                )
            series = self.canonical_series(self._clean_series(series))
            if series and _key(series) not in self.site_aliases:
                return Route(
                    ("Browser", "Manga", series) + segment + ((site,) if site else ()),
                    "manga",
                )
            if site:
                return Route(
                    ("Browser", "Manga", site), "manga site without series", True
                )
        if is_web:
            if game:
                gaming_site = (
                    "YouTube" if youtube else other_site[1] if other_site else ""
                )
                return Route(
                    ("Browser", "Gaming", game)
                    + ((gaming_site,) if gaming_site else ()),
                    "browser game",
                )
            if youtube:
                return Route(("Browser", "Video", "YouTube"), "youtube")
            if other_site:
                return Route(("Browser",) + other_site, "known website")
            return Route(("Browser", "Unsorted"), "unknown browser content", True)
        return Route((), "unknown application", True)
