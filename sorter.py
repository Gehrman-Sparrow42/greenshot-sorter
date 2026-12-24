"""Watch the Greenshot inbox, or preview local routing across an existing archive."""

import argparse
import csv
import ctypes
import errno
import hashlib
import json
import logging
import os
import re
import shutil
import stat
import sys
import tempfile
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from ctypes import wintypes
from logging.handlers import RotatingFileHandler
from pathlib import Path

from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer

import daily_batch
from routing import Route, Routing, safe_component
from sharex_history import ShareXHistory

logger = logging.getLogger(__name__)

PROJECT = Path(__file__).resolve().parent


def load_env_file(env_path: Path | None = None) -> dict[str, str]:
    """Load KEY=VALUE pairs from .env without overriding explicit environment vars."""
    path = env_path or (PROJECT / ".env")
    loaded: dict[str, str] = {}
    if not path.is_file():
        return loaded
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError as exc:
        logger.warning("Could not read .env file %s: %s", path, exc)
        return loaded
    for raw_line in lines:
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not key:
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
            value = value[1:-1]
        loaded[key] = value
        os.environ.setdefault(key, value)
    return loaded


load_env_file()


def _resolve_configured_path(env_name: str, default: Path) -> Path:
    raw = os.getenv(env_name)
    if not raw:
        return default
    candidate = Path(raw)
    return candidate if candidate.is_absolute() else (PROJECT / candidate)


SOURCE_DIR = _resolve_configured_path(
    "GREENSHOT_SOURCE_DIR", PROJECT.parent / "GREENSHOT DB"
)
LOG_FILE = _resolve_configured_path(
    "GREENSHOT_LOG_FILE", PROJECT / "greenshot_sorter.log"
)
CAPTURE_INDEX = _resolve_configured_path(
    "GREENSHOT_CAPTURE_INDEX", PROJECT / "capture_index.jsonl"
)
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".bmp", ".webp"}
CAPTURE = re.compile(r"^(\d{4}-\d{2}-\d{2}\s+\d{2}[_:-]\d{2}[_:-]\d{2}\s*[-_]?\s*)(.*)$")


def _restore_title(title):
    # ShareX's %t always replaces spaces with underscores. A title with
    # underscores but no spaces is treated as such a capture; Greenshot titles keep spaces.
    # ShareX leaves the placeholder itself when the window has no title.
    title = re.sub(r"%(?:t|pn)(?![a-z])", "", title).strip()
    if "_" in title and " " not in title:
        title = re.sub(r"\s+", " ", title.replace("_", " ")).strip()
    return title


def capture_filename(name, window_title=None, process=None):
    """Return the Greenshot-style capture filename.

    The recorded window title wins over the title in the filename, which ShareX
    truncates and writes with underscores for spaces.
    """
    path = Path(name)
    match = CAPTURE.fullmatch(path.stem)
    if not match or not match[2].strip():
        return path.name
    title = (
        safe_component(window_title or "")
        or safe_component(_restore_title(match[2]))
        or safe_component(process or "")
        or "Untitled"
    )
    return f"{match[1]}{title}{path.suffix}"


def classify_file(path, router, info=None):
    """Return the routing title and route, preferring recorded capture metadata."""
    match = CAPTURE.fullmatch(path.stem)
    title = _restore_title(match[2]) if match else ""
    if match and info and info.window_title:
        title = info.window_title
    process = info.process_name if info else ""
    if not title:
        route = router.classify("", process) if match and process else None
        if route and route.parts:
            return "", route
        return "", Route((), "Missing capture timestamp or window title")
    return title, router.classify(title, process)


def record_capture(index, source, target, title, info, route):
    """Append where a capture came from and where it was filed."""
    entry = {
        "filed_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "source": source.name,
        "file": str(target),
        "window_title": title,
        "process": info.process_name if info else "",
        "metadata": "sharex" if info else "filename",
        "route": "/".join(route.parts),
        "reason": route.reason,
        "unresolved": route.unresolved,
    }
    with Path(index).open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(entry, ensure_ascii=False) + "\n")


def learn_programs(index, router):
    """Restore which folder each program was last filed in, if it still exists."""
    try:
        lines = Path(index).read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return
    for line in lines:
        try:
            entry = json.loads(line)
            parts = tuple(entry["route"].split("/"))
            if not entry["unresolved"] and router.root.joinpath(*parts).is_dir():
                router.learn(entry["process"], parts)
        except (ValueError, KeyError, TypeError, AttributeError):
            logger.warning("Skipping unreadable capture index entry")


def destination(root, unsorted, route):
    if not route.parts:
        return unsorted
    root_resolved = Path(root).resolve()
    folder = root_resolved.joinpath(*route.parts).resolve()
    if not folder.is_relative_to(root_resolved) or folder == root_resolved:
        raise ValueError("Route leaves the archive or points back into the inbox")
    return folder


def regular_entry(path):
    info = path.lstat()
    return (
        stat.S_ISREG(info.st_mode)
        and not getattr(info, "st_file_attributes", 0)
        & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def preview(archive, unsorted, router, stream):
    counts = Counter()
    writer = csv.writer(stream)
    writer.writerow(
        ("filename", "current_folder", "proposed_folder", "local_decision", "reason")
    )
    for directory, dirs, names in os.walk(archive):
        base = Path(directory)
        dirs[:] = sorted(
            d
            for d in dirs
            if not (
                getattr((base / d).lstat(), "st_file_attributes", 0)
                & stat.FILE_ATTRIBUTE_REPARSE_POINT
            )
        )
        for name in sorted(names):
            path = base / name
            if path.suffix.lower() not in IMAGE_EXTENSIONS or not regular_entry(path):
                continue
            # Our collision suffix is metadata when an original sibling confirms it.
            stem = re.sub(r"_\d+$", "", path.stem)
            original = path.with_name(stem + path.suffix)
            _, route = classify_file(original if original.is_file() else path, router)
            target = destination(archive, unsorted, route)
            relative = (
                target.relative_to(archive)
                if target.is_relative_to(archive)
                else target
            )
            status = "needs Haiku" if route.unresolved else "local"
            writer.writerow(
                (name, base.relative_to(archive), relative, status, route.reason)
            )
            counts["images"] += 1
            counts["different folder"] += target != base
            counts["needs Haiku"] += route.unresolved
    return counts


def fingerprint(path):
    info = path.stat()
    return info.st_ino, info.st_size, info.st_mtime_ns


@contextmanager
def exclude_writers(path):
    """Keep a Windows handle that allows reading and moving, but excludes writers."""
    if os.name != "nt":
        yield
        return
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    open_file = kernel.CreateFileW
    open_file.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    )
    open_file.restype = wintypes.HANDLE
    handle = open_file(str(path), 0x80000000, 0x1 | 0x4, None, 3, 0x80, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield
    finally:
        kernel.CloseHandle(wintypes.HANDLE(handle))


def stable_capture(path, timeout=5, interval=0.25):
    previous = None
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        current = fingerprint(path)
        if current == previous and current[1]:
            try:
                with exclude_writers(path):
                    return current
            except PermissionError:
                pass
        previous = current
        time.sleep(interval)
    return None


MAX_TARGET_PATH_CHARS = 240


def _bounded_target_name(folder, filename, index, max_path_chars=MAX_TARGET_PATH_CHARS):
    suffix = Path(filename).suffix
    stem = Path(filename).stem
    collision = "" if index == 0 else f"_{index}"
    if os.name == "nt":
        budget = max_path_chars - (len(str(folder)) + 1) - len(collision) - len(suffix)
        if budget < 1:
            raise OSError(
                errno.ENAMETOOLONG,
                f"Destination folder path exceeds Windows path budget: {folder}",
            )
        stem = stem[:budget].rstrip(" .") or stem[:1]
    return f"{stem}{collision}{suffix}"


def publish_unique(source, folder, filename):
    """Publish within a volume without replacing an existing capture."""
    index = 0
    while True:
        target = folder / _bounded_target_name(folder, filename, index)
        try:
            if os.name == "nt":
                # Windows rename fails if the target already exists.
                source.rename(target)
            else:
                os.link(source, target)
                source.unlink()
            return target
        except FileExistsError:
            index += 1


def move_capture(path, folder, expected, filename=None):
    filename = filename or capture_filename(path.name)
    with exclude_writers(path):
        if not regular_entry(path) or fingerprint(path) != expected:
            return None  # The inbox is rescanned and will classify the replacement.
        folder.mkdir(parents=True, exist_ok=True)
        try:
            return publish_unique(path, folder, filename)
        except OSError as exc:
            if exc.errno != errno.EXDEV and getattr(exc, "winerror", None) != 17:
                raise
        # An externally configured Unsorted folder can be on another volume.
        # Finish copying before making the final filename visible.
        with tempfile.NamedTemporaryFile(
            dir=folder, prefix=".greenshot-", suffix=".part", delete=False
        ) as tmp:
            staging = Path(tmp.name)
        try:
            shutil.copy2(path, staging)
            target = publish_unique(staging, folder, filename)
            try:
                path.unlink()
            except OSError:
                # The source still exists. Roll back our copy before the retry.
                target.unlink()
                raise
            return target
        finally:
            staging.unlink(missing_ok=True)


class Inbox(FileSystemEventHandler):
    def __init__(self, root, unsorted, router, flash, history=None, index=None):
        super().__init__()
        self.history = history
        self.index = index
        self.root = root
        self.unsorted = unsorted
        self.router = router
        self.flash = flash
        self.local_worker = ThreadPoolExecutor(1, thread_name_prefix="greenshot-local")
        self.ai_worker = ThreadPoolExecutor(1, thread_name_prefix="greenshot-haiku")
        self.pending = set()
        self.lock = threading.Lock()

    def submit(self, path):
        path = Path(path)
        if path.parent != self.root or path.suffix.lower() not in IMAGE_EXTENSIONS:
            return
        with self.lock:
            if path in self.pending:
                return
            self.pending.add(path)
        self.local_worker.submit(self.process, path)

    def tick(self):
        """Run the periodic work; an error waits for the next round instead of stopping the watcher."""
        for step in (self.scan, self.schedule_batch):
            try:
                step()
            except Exception:
                logger.exception("Periodic %s failed; will retry", step.__name__)

    def scan(self):
        for path in self.root.iterdir():
            self.submit(path)

    def on_created(self, event):
        if not event.is_directory:
            self.submit(event.src_path)

    def on_moved(self, event):
        if not event.is_directory:
            self.submit(event.dest_path)

    def finish(self, path):
        with self.lock:
            self.pending.discard(path)

    def process(self, path):
        try:
            if not regular_entry(path):
                return
            expected = stable_capture(path)
            if expected is None:
                logger.warning("File still being written; will retry: %s", path.name)
                return
            info = self.history.lookup(path) if self.history else None
            title, route = classify_file(path, self.router, info)
            name = capture_filename(
                path.name,
                info.window_title if info else None,
                info.process_name if info else None,
            )
            target = self.move(path, expected, route, name)
            if target and info and not route.unresolved:
                self.router.learn(info.process_name, route.parts)
            if target and self.index:
                try:
                    record_capture(self.index, path, target, title, info, route)
                except OSError as exc:
                    logger.warning("Could not record capture metadata: %s", exc)
            if target and route.unresolved:
                daily_batch.enqueue(self.root, target, title, route)
        except FileNotFoundError as exc:
            logger.warning("Capture vanished or path inaccessible while processing %s: %s", path.name, exc)
        except OSError as exc:
            logger.error("OS/path error processing %s: %s", path.name, exc)
        except Exception:
            logger.exception("Could not process %s; will retry", path.name)
        finally:
            self.finish(path)

    def schedule_batch(self):
        if not self.flash:
            return
        daily_batch.recover(self.root, self.unsorted, self.router)
        pending = daily_batch.claim(self.root)
        if pending is not None:
            self.ai_worker.submit(self.run_batch, pending)

    def run_batch(self, pending):
        try:
            daily_batch.run(
                self.root, self.unsorted, self.router, pending, self.flash
            )
        except Exception:  # The executor would keep this to itself.
            logger.exception("Haiku batch stopped early; the queue is kept")

    def move(self, path, expected, route, filename=None):
        target = move_capture(
            path, destination(self.root, self.unsorted, route), expected, filename
        )
        if target:
            logger.info("Moved %s -> %s (%s)", path.name, target, route.reason)
        return target

    def close(self):
        self.local_worker.shutdown(wait=True)
        self.ai_worker.shutdown(wait=True)


@contextmanager
def single_watcher(root):
    if os.name != "nt":
        yield True
        return
    name = hashlib.sha256(os.path.normcase(str(root)).encode()).hexdigest()
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateMutexW
    create.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    create.restype = wintypes.HANDLE
    mutex = create(None, False, "Local\\GreenshotSorter-" + name)
    if not mutex:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS
    finally:
        kernel.CloseHandle(wintypes.HANDLE(mutex))


def watch(root, unsorted, router):
    from haiku_classifier import HaikuClassifier

    enabled = os.getenv("GREENSHOT_FLASH", "1").lower() not in {"0", "off", "false"}
    inbox = Inbox(
        root,
        unsorted,
        router,
        HaikuClassifier(router) if enabled else None,
        history=ShareXHistory(),
        index=CAPTURE_INDEX,
    )
    observer = Observer()
    observer.schedule(inbox, str(root), recursive=False)
    observer.start()
    try:
        logger.info(
            "Watching %s (Haiku batch every %s days: %s)",
            root,
            daily_batch._interval_days(),
            "enabled" if enabled else "disabled",
        )
        while True:
            inbox.tick()
            time.sleep(30)  # Recover from locks, replacements and missed OS events.
    except KeyboardInterrupt:
        pass
    finally:
        observer.stop()
        observer.join()
        inbox.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--preview-archive",
        type=Path,
        nargs="?",
        const=SOURCE_DIR,
        help="preview local routes, defaulting to the configured archive",
    )
    parser.add_argument(
        "--report", type=Path, help="new preview CSV outside the archive"
    )
    parser.add_argument(
        "--run-flash-batch",
        action="store_true",
        help="process the pending queue now and mark today as run",
    )
    args = parser.parse_args()
    root = (args.preview_archive or SOURCE_DIR).resolve()
    unsorted = Path(os.getenv("GREENSHOT_UNSORTED_DIR", root / "Unsorted")).resolve()
    if root.is_relative_to(unsorted):
        parser.error("Unsorted must be a subfolder of, or separate from, the inbox")
    corrections = Path(os.getenv("GREENSHOT_CORRECTIONS", PROJECT / "corrections.json"))
    if args.preview_archive and args.run_flash_batch:
        parser.error("--run-flash-batch cannot be combined with preview")
    if args.preview_archive:
        if not root.is_dir():
            parser.error("archive directory does not exist")
        router = Routing(root, corrections if corrections.exists() else None)
        if args.report:
            report = args.report.resolve()
            if any(
                report.is_relative_to(p) for p in (root, unsorted, SOURCE_DIR.resolve())
            ):
                parser.error("report must be outside the archive and Unsorted")
            with report.open("x", newline="", encoding="utf-8-sig") as stream:
                counts = preview(root, unsorted, router, stream)
        else:
            sys.stdout.reconfigure(errors="backslashreplace")
            counts = preview(root, unsorted, router, sys.stdout)
        print(
            f"{counts['images']} images, {counts['different folder']} different folders, "
            f"{counts['needs Haiku']} need Haiku, 0 model calls.",
            file=sys.stderr,
        )
        return
    if args.report:
        parser.error("--report requires --preview-archive")
    with single_watcher(root) as acquired:
        if acquired:
            root.mkdir(parents=True, exist_ok=True)
            handler = RotatingFileHandler(
                LOG_FILE, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
            )
            logging.basicConfig(
                level=logging.INFO,
                handlers=[handler],
                format="%(asctime)s - %(levelname)s - %(message)s",
            )
            from windows_apps import is_game

            router = Routing(
                root, corrections if corrections.exists() else None, is_game
            )
            learn_programs(CAPTURE_INDEX, router)
            if args.run_flash_batch:
                from haiku_classifier import HaikuClassifier

                pending = daily_batch.claim(root, force=True)
                daily_batch.run(
                    root, unsorted, router, pending, HaikuClassifier(router)
                )
            else:
                watch(root, unsorted, router)
        else:
            parser.error("watcher or batch already running for this inbox")


if __name__ == "__main__":
    main()
