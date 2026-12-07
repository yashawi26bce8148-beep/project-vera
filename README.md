# PROJECT VERA 2.0 – Dependency-Aware Voice Transaction Verification (prototype)

*Speak. Verify. Confirm. Transact.*

A working early-stage prototype: Flask REST API + SQLite + a responsive browser app.
It is a **proposed invention / research prototype**, not a granted patent, and nothing here
proves novelty or patentability.

## Quick start

```bash
cd vera2
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

Open <http://127.0.0.1:5000>. The database (`instance/vera.db`) and a secret key are created on first
run, and one demo transaction (the 25-box example) is loaded. Use **localhost** or HTTPS: browsers only
allow microphone recording on those. Set `PORT`, `HOST` or `VERA_DATA_DIR` to change where it runs / stores data.

## Tests

```bash
python -m unittest tests.test_vera -v
```

They cover the ten scenarios from the brief (25 boxes → 250 bottles / ₹12,500; box change to 30 →
300 / ₹15,000; uncertain price → provisional; confirm → recalculated; conflicting prices → clarification;
persistence across restarts; validation; no field ever reported as verified while unresolved) plus
upload validation, empty states and CSV safety.

## What is real and what is limited

| Feature | Status |
|---|---|
| Audio recording (MediaRecorder), upload, playback, storage | Real. Files are validated by extension, size (15 MB) and content signature, stored under random names, and served only to the session that owns them. |
| Speech recognition | **Off by default.** Without a configured engine the app says so and you type a **Manual transcript**. Optional Vosk adapter in `stt.py`; optional browser dictation (Web Speech API, labelled, uses the browser's own service). Confidence and timestamps are shown only when an engine supplies them. |
| Field extraction | Transparent regular-expression rules in `engine.py` for boxes, items per box, price, currency and revision phrases. It handles simple English only and will miss or misread other phrasing. |
| Revision vs. conflict | "make it / change to / should be / instead / I meant" count as an explicit revision. A bare "Actually…" or a repeated value without such a phrase is **not** assumed to be a correction; VERA flags it as *Conflicting* and asks. |
| Dependency graph and uncertainty propagation | Real. Uncertainty flows only along the four dependencies (box qty, items per box → total items; total items, price → total amount). |
| Clarifications | Asked only about unresolved *input* fields, never about calculated ones. This is the proposed research objective, not a proven advantage. |
| History | Original extracted values, revisions, user corrections and every event are stored; nothing is overwritten. |
| Accuracy figures | None. Nothing has been measured. Reports show counts of stored records only. |

## Enable Vosk (optional, offline)

1. `pip install vosk` and install `ffmpeg` (must be on PATH).
2. Download a model from <https://alphacephei.com/vosk/models> and unzip it.
3. `VOSK_MODEL_PATH=/path/to/model python app.py` (Windows PowerShell: `$env:VOSK_MODEL_PATH="C:\path\model"`).

Settings shows whether it is active. To use another engine, change `stt.transcribe()`; the rest of the app is unaffected.

## Layout

```
app.py            Flask app, REST API, SQLite schema, validation
engine.py         rule-based extraction, dependency graph, uncertainty propagation
stt.py            speech-to-text adapter (Vosk optional)
templates/        index.html (single-page shell)
static/           style.css, app.js, vendor/chart.umd.js (Chart.js 4.4.1, bundled for offline use)
tests/            unit tests
instance/         created at runtime: vera.db, uploads/, secret.key
```

## Database

`users`, `transactions`, `recordings`, `transaction_fields` (extracted / revised / corrected / calculated values kept in
separate columns), `dependencies`, `verification_events` (append-only history) and `clarifications`.

## Security notes

Inputs are validated on the server; the UI escapes all user text; state-changing requests require a custom header
(basic CSRF protection); destructive actions need confirmation; CSV export neutralises formula injection.
This is a single-user demo (an automatic demo session, no passwords). Add real authentication, HTTPS and a production
WSGI server before any multi-user or internet use.

## Browser support

Current Chrome, Edge, Firefox and Safari. Recording needs MediaRecorder (iOS Safari 14.3+). If the microphone is
blocked or unsupported, use **Upload Audio** or type a transcript.
