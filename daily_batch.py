"""Durable queue and periodic (daily, Istanbul time) Haiku scheduling."""

import json
import logging
import os
import tempfile
import threading
import time
from datetime import date as calendar_date
from datetime import datetime, timedelta, timezone
from pathlib import Path

from routing import Route

STATE_FILE = Path(__file__).resolve().parent / ".flash_batch.json"
ISTANBUL = timezone(timedelta(hours=3))
_LOCK = threading.RLock()
logger = logging.getLogger(__name__)


def today(now=None):
    return (now or datetime.now(timezone.utc)).astimezone(ISTANBUL).date().isoformat()


def _load():
    if not STATE_FILE.exists():
        return {"roots": {}}
    try:
        state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        if not isinstance(state, dict) or not isinstance(state.get("roots"), dict):
            raise ValueError("Invalid model queue state")
    except ValueError:  # Also covers invalid JSON and invalid UTF-8.
        # recover() finds the unresolved captures again, so an empty queue is safe.
        damaged = STATE_FILE.with_name(STATE_FILE.name + ".corrupt")
        os.replace(STATE_FILE, damaged)
        logger.exception("Queue file was damaged; moved it to %s and started a new one", damaged)
        return {"roots": {}}
    return state


def _save(state):
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=STATE_FILE.parent,
        prefix=".flash-batch-",
        suffix=".tmp",
        delete=False,
    ) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(state, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.replace(temporary, STATE_FILE)
    finally:
        temporary.unlink(missing_ok=True)


BATCH_INTERVAL_DAYS = 1
MAX_DAILY_FAILURES = 5
RETRY_BACKOFF_BASE_SECONDS = 60
RETRY_BACKOFF_MAX_SECONDS = 600


def _interval_days():
    raw = os.getenv("GREENSHOT_FLASH_INTERVAL_DAYS")
    if not raw:
        return BATCH_INTERVAL_DAYS
    try:
        return max(1, int(raw))
    except ValueError:
        return BATCH_INTERVAL_DAYS


def _is_due(last_run: str, current_date: str, interval_days: int) -> bool:
    if not last_run:
        return True
    try:
        due_date = (calendar_date.fromisoformat(last_run) + timedelta(days=interval_days)).isoformat()
    except ValueError:
        return last_run < current_date
    return current_date >= due_date


def _now_ts(now=None):
    return now.timestamp() if now is not None else time.time()


def _root(state, root, date):
    return state["roots"].setdefault(
        str(Path(root).resolve()), {"last_run": date, "pending": {}}
    )


def enqueue(root, path, title, route):
    """Persist an unresolved capture; duplicate paths update the same queue entry."""
    path = Path(path).resolve()
    from sorter import fingerprint

    expected = list(fingerprint(path))
    with _LOCK:
        state = _load()
        entry = _root(state, root, today())
        entry["pending"][str(path)] = {
            "title": title,
            "parts": list(route.parts),
            "reason": route.reason,
            "fingerprint": expected,
        }
        _save(state)


def recover(root, unsorted, router):
    """Recover captures whose move finished before their queue update was saved."""
    from sorter import (
        IMAGE_EXTENSIONS,
        classify_file,
        destination,
        fingerprint,
        regular_entry,
    )

    folders = {Path(unsorted), Path(root) / "Browser" / "Unsorted"}
    folders.update(
        Path(root) / "Browser" / "Manga" / site for site in router.site_aliases.values()
    )
    with _LOCK:
        state = _load()
        entry = _root(state, root, today())
        changed = False
        for folder in folders:
            if not folder.is_dir() or folder.resolve() != folder:
                continue
            for path in folder.iterdir():
                try:
                    if path.suffix.lower() not in IMAGE_EXTENSIONS or not regular_entry(
                        path
                    ):
                        continue
                    title, route = classify_file(path, router)
                    if title and not route.unresolved:
                        continue
                    if destination(Path(root), Path(unsorted), route) != folder:
                        continue
                    item = {
                        "title": title,
                        "parts": list(route.parts),
                        "reason": route.reason,
                        "fingerprint": list(fingerprint(path)),
                    }
                    if entry["pending"].get(str(path)) != item:
                        entry["pending"][str(path)] = item
                        changed = True
                except FileNotFoundError:
                    continue  # Another local move finished while recovery was scanning.
        if changed:
            _save(state)


def claim(root, *, now=None, force=False):
    """Claim the current day before work starts; return a snapshot, or None if not due."""
    date = today(now)
    now_ts = _now_ts(now)
    with _LOCK:
        state = _load()
        key = str(Path(root).resolve())
        new_root = key not in state["roots"]
        entry = _root(state, root, date)
        if not force:
            if (
                not _is_due(entry["last_run"], date, _interval_days())
                or entry.get("retry_after", 0) > now_ts
            ):
                if new_root:
                    _save(state)
                return None
        entry["previous_last_run"] = entry.get("last_run", "")
        entry["last_run"] = date
        entry.pop("retry_after", None)
        pending = dict(entry["pending"])
        _save(state)
        return pending


def _mark_run_complete(root, date):
    with _LOCK:
        state = _load()
        entry = _root(state, root, date)
        entry.pop("previous_last_run", None)
        entry.pop("retry_after", None)
        entry["failures"] = 0
        entry["last_run"] = date
        _save(state)


def _release_failed_claim(root, date, *, now=None):
    now_ts = _now_ts(now)
    with _LOCK:
        state = _load()
        entry = _root(state, root, date)
        prev = entry.pop("previous_last_run", "")
        failures = int(entry.get("failures", 0)) + 1
        entry["failures"] = failures
        if failures < MAX_DAILY_FAILURES:
            entry["last_run"] = prev if prev < date else ""
            delay = min(
                RETRY_BACKOFF_MAX_SECONDS,
                RETRY_BACKOFF_BASE_SECONDS * (2 ** (failures - 1)),
            )
            entry["retry_after"] = now_ts + delay
        else:
            entry["last_run"] = date
            entry.pop("retry_after", None)
        _save(state)


def run(root, unsorted, router, pending, classifier, *, now=None):
    """Process a claimed snapshot, retaining failed or unresolved entries for retry."""
    # Imported here to keep the queue usable independently of the watcher.
    from sorter import destination, fingerprint, move_capture, regular_entry

    date = today(now)
    items = []
    for name, item in pending.items():
        path = Path(name)
        try:
            resolved = path.resolve()
            allowed = resolved.is_relative_to(
                Path(root).resolve()
            ) or resolved.is_relative_to(Path(unsorted).resolve())
            if (
                not allowed
                or not regular_entry(path)
                or list(fingerprint(path)) != item.get("fingerprint")
            ):
                _remove(root, name, item)
                continue
        except FileNotFoundError:
            _remove(root, name, item)
            continue
        except OSError:
            logger.exception("Cannot inspect queued capture %s; will retry", path)
            continue
        if item.get("title"):
            rechecked = router.classify(item["title"])
            if not rechecked.unresolved:
                try:
                    folder = destination(root, unsorted, rechecked)
                    expected = fingerprint(path)
                    target = (
                        path
                        if folder == path.parent
                        else move_capture(path, folder, expected)
                    )
                    if target is not None:
                        _remove(root, name, item)
                        logger.info(
                            "Re-routed %s -> %s (%s)",
                            path.name,
                            target,
                            rechecked.reason,
                        )
                        continue
                except Exception:
                    logger.exception(
                        "Local re-route failed for %s; falling back to classifier", path
                    )
        items.append((name, item))
    if not items:
        _mark_run_complete(root, date)
        return
    try:
        for start in range(0, len(items), 30):
            group = items[start : start + 30]
            _process_group(
                root,
                unsorted,
                group,
                classifier,
                destination,
                fingerprint,
                move_capture,
                regular_entry,
            )
            retry_at = getattr(classifier, "retry_at", 0)
            if isinstance(retry_at, (int, float)) and retry_at > time.monotonic():
                _release_failed_claim(root, date, now=now)
                return
        _mark_run_complete(root, date)
    except Exception:
        _release_failed_claim(root, date, now=now)
        raise


def _process_group(
    root,
    unsorted,
    group,
    classifier,
    destination,
    fingerprint,
    move_capture,
    regular_entry,
):
    for name, item in group:
        path = Path(name)
        try:
            if not regular_entry(path):
                continue
            expected = fingerprint(path)
            if list(expected) != item.get("fingerprint"):
                _remove(root, name, item)
                continue
            local = Route(tuple(item["parts"]), item["reason"], True)
            route = classifier.resolve(item["title"], path, local)
            if route.unresolved:
                continue
            folder = destination(root, unsorted, route)
            target = (
                path if folder == path.parent else move_capture(path, folder, expected)
            )
            if target is None:
                continue
            _remove(root, name, item)
            logger.info("Haiku filed %s -> %s", path.name, target)
        except Exception:
            logger.exception("Haiku batch could not file %s; will retry", path)


def _remove(root, name, item):
    with _LOCK:
        state = _load()
        queue = state["roots"][str(Path(root).resolve())]["pending"]
        if queue.get(name) == item:
            del queue[name]
            _save(state)
