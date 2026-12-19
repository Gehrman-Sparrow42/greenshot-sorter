# Greenshot Sorter

A Windows background watcher that files screenshots from the top level of the screenshot archive. Captures come from [ShareX](https://getsharex.com/) (GPL-3.0), which replaced Greenshot because Greenshot's captures look washed out on HDR displays. The sorter uses the window title and process name that ShareX records, optional personal corrections and, for ambiguous captures, Gemini Flash Medium through the official Antigravity CLI. Older Greenshot captures in the archive keep working.

## Architecture

```mermaid
flowchart LR
    S[ShareX hotkey] --> A[New capture]
    H[(ShareX History.db)] -->|full title, process| B
    A --> B[Local title rules and corrections]
    B --> C[Collision-safe move]
    B -->|Ambiguous| D[Persistent daily queue]
    D --> E[Flash title batch]
    E -->|Evidence needed| F[Image request]
    E --> G[Validate route and move]
    F --> G
    G -->|Unresolved or failed| D
```

Local rules file captures immediately; a separate worker revisits unresolved captures. Archive preview applies local rules without moving files. See [routing.py](routing.py), [sorter.py](sorter.py), [sharex_history.py](sharex_history.py), [daily_batch.py](daily_batch.py), and [flash_classifier.py](flash_classifier.py) for the routing, watcher, capture metadata, scheduling, and model integration.

## Capture setup (ShareX)

ShareX saves each capture as PNG straight into the inbox and copies it to the clipboard. HDR screenshot color correction is on. Capture sound, notifications and uploads are off. Hotkeys match the old Greenshot setup:

| Hotkey | Capture |
| --- | --- |
| F13 | Region |
| F14 | Active window |
| Ctrl+8 | Full screen |
| Shift+PrintScreen | Last region |

Captures are named `yyyy-MM-dd HH_mm_ss-<window title>`, as Greenshot named them. To apply or restore these settings, close ShareX, run the setup script and start ShareX again. ShareX rewrites its configuration on exit, so the script refuses to run while ShareX is open.

```powershell
& "$env:LOCALAPPDATA\Programs\ShareX\ShareX.exe" -ExitShareX
python sharex_setup.py
& "$env:LOCALAPPDATA\Programs\ShareX\ShareX.exe" -silent
```

ShareX writes the title into the filename with underscores for spaces and cuts it at 50 characters. It also records the full window title and process name in its `History.db`. The sorter reads that record and routes by the full title. The process name is extra evidence: a browser process marks a web capture even if the title is truncated, PotPlayer marks media, and a known game executable routes to its game. The filed capture is renamed with the full title and spaces, so new files match the Greenshot-era names. If the record is missing, the sorter falls back to the filename and restores spaces when the title has underscores and no spaces. A capture without a window title (ShareX writes `%t`) goes to Unsorted as `<timestamp>-Untitled.png`.

Each filed capture is appended to `capture_index.jsonl` beside the script, which is excluded from Git. An entry records the source filename, final path, window title, process, whether the metadata came from ShareX, the route and its reason.

## Where screenshots go

| Window title | New folder |
| --- | --- |
| Example Series Chapter 12 – MangaDex – Firefox | Browser / Manga / Example Series / Chapter 12 / MangaDex |
| Example Series – MangaDex – Firefox | Browser / Manga / Example Series / MangaDex |
| Bloodborne guide – YouTube – Firefox | Browser / Gaming / Bloodborne / YouTube |
| A video – YouTube | Browser / Video / YouTube |
| Example Show Episode 08 – PotPlayer | PotPlayer / Example Show |
| shadPS4 | Bloodborne |

A browser name identifies the application. A site name needs its own evidence. Missing chapter and site levels are omitted. Browser captures with insufficient evidence go in `Browser/Unsorted`; other unresolved captures go in the configured Unsorted folder. Images with missing capture timestamps or empty titles also use that folder. Original filenames are preserved, with a numeric suffix on collisions.

## Run or preview

Install the dependencies and run from the repository directory:

```powershell
python -m pip install -r requirements.txt
python sorter.py
```

The watcher scans loose images on startup and periodically checks for files left open by their writer. `Run_Dashboard.vbs` (used by the launcher and the Windows Startup entry) runs it hidden and restarts it 15 seconds after a crash. A normal stop or a second watcher for the same inbox does not restart it. To stop the watcher for good, end the `wscript.exe` running `Run_Dashboard.vbs` before ending `python.exe`. It watches only the inbox root. Windows permits one watcher per resolved inbox per login session. Supported capture formats are PNG, JPEG, BMP and WebP.

To preview the existing archive, run the following in the project directory. The first command prints CSV rows. The second creates a new UTF-8 CSV at a path outside the archive. Choose a fresh report filename each time.

```powershell
python sorter.py --preview-archive
python sorter.py --preview-archive --report "$env:TEMP\greenshot-preview.csv"
```

The preview records the current folder, proposed folder, reason and whether a live capture would need Flash. It runs local rules only and leaves archived captures in place. A different folder may reflect a new layout or an earlier manual choice.

## Teach the sorter a correction

Copy `corrections.example.json` to `corrections.json`, edit it, then restart the watcher. Use `exact_titles` to map a complete window title to an array of folder names under the archive. Use `series_aliases` to map alternate series spellings to the same name while retaining the detected installment, or `site_aliases` to map alternate reader-site names. The local corrections file is excluded from Git.

## Flash fallback

The watcher files each capture immediately using local rules. Unresolved captures are recorded in a local persistent queue and revisited once per day after midnight in Istanbul (UTC+3). If the watcher was stopped at midnight, it catches up when next started. A separate worker keeps local filing responsive. The last run date is saved, so restarting the watcher does not repeat the run that day. Unresolved or failed items remain queued for the next daily run.

A run groups up to 30 unique titles per request using the official signed-in Antigravity CLI and `gemini-3.8-flash-medium`. Captures needing visual evidence may require additional image-specific requests during that run. A daily batch is therefore a scheduled collection of requests, not necessarily a single model call. Results are validated locally and files are moved without overwriting existing captures. The queue and run date are stored in `.flash_batch.json` beside the script, excluded from Git.

To run the pending queue immediately, stop the watcher and run `python sorter.py --run-flash-batch`. This marks today as run. The command does not scan or enqueue the archive. Windows allows only one watcher or manual batch for the same inbox at a time.

Archive preview and unit tests run without an Antigravity account. To use live Flash, install the official Windows CLI and sign in interactively under the same Windows user that runs the watcher. For local-only sorting, set `GREENSHOT_FLASH=0` in the launch environment.

## Settings

The sorter reads Windows environment variables at startup. `.env.example` lists examples; set the values in the environment used by the launcher.

| Variable | Default |
| --- | --- |
| `GREENSHOT_SOURCE_DIR` | `GREENSHOT DB` beside the project folder |
| `GREENSHOT_UNSORTED_DIR` | `Unsorted` under the inbox |
| `GREENSHOT_LOG_FILE` | `greenshot_sorter.log` beside the script |
| `GREENSHOT_CORRECTIONS` | `corrections.json` beside the script, when present |
| `GREENSHOT_FLASH` | `1` (enabled for daily queued captures) |
| `GREENSHOT_SHAREX_HISTORY` | `Documents\ShareX\History.db` in the user profile |
| `GREENSHOT_CAPTURE_INDEX` | `capture_index.jsonl` beside the script |

Install `requirements.txt` in the Python environment running the launcher. Run the offline regression suite from the project directory with `python -m pytest -q` (pytest also collects the `unittest` cases).
