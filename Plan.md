# Job Tracker Plan
## Context
The draft plan for a portable Windows job-application tracker (Python + CustomTkinter, one `JobTracker.exe`) was reviewed. Its storage/recovery design and acceptance checks are solid; several decisions were left implicit. This version keeps the draft as written and adds a Decisions section that settles them, so the app can be built without further questions. User decisions: support delete with confirm; write UTF-8 with BOM for Excel; posting import uses HTTP + paste fallback now, per-site adapters (e.g. Workday) as a stretch feature; recovery drafts cover new applications only.

## Draft plan (unchanged)
Everything in the original draft stands: uv-pinned Python, committed `pyproject.toml` + `uv.lock`, PyInstaller in the dev group, `--onefile --windowed`, the Workflow, Storage, and Acceptance-check sections as written. One exception: the draft's recovery file now covers new applications only; a failed edit stays open in its form (see Storage below).

## Decisions (additions)
### Tooling & structure
- Pin Python 3.12 via uv. Deps: `customtkinter`, `httpx`, `beautifulsoup4` (+ `lxml`). Dev: `pyinstaller`, `pytest`.
- Layout: `src/jobtracker/` with `core/` (models, csv_store, settings, recovery, duplicates, importer/) and `ui/` (main window, table, editor dialog). Core has no Tk imports, so it can be tested on its own.
- Spike first: build a hello-world CustomTkinter one-file EXE with `--collect-data customtkinter` and confirm themes/fonts load before building features.
- Dev mode (not frozen): install dir = project root; frozen: `Path(sys.executable).parent`. If it isn't writable, show an error and exit.

### Import
- `httpx` GET with a 15 s timeout, normal browser User-Agent, run in a background thread; UI shows a spinner and stays responsive.
- Order: JSON-LD `JobPosting` → visible HTML (main/article content) → paste dialog. "Blocked" = network error, non-2xx status, or no description text found.
- Field mapping from JSON-LD: `hiringOrganization.name`→company, `title`→role, `jobLocation.address` (city, region; "Remote" if `jobLocationType` = TELECOMMUTE; multiple joined with `; `)→location, `identifier.value`→req id. From HTML, req id only from an explicit "Req ID / Job ID / Requisition" label; otherwise blank.
- Cleanup: split the description HTML into sections at headings (h1–h4, bold-only lines, short lines ending in `:`). Drop sections whose heading matches a keyword list (compensation, salary, pay range, benefits, perks, about us, our mission, who we are, EEO, equal opportunity, accommodation, privacy, legal). Keep the rest verbatim as plain text, list items as `- ` bullets, paragraphs separated by blank lines.
- Stretch (not in v1): per-site adapters behind an `Importer` interface (e.g. Workday JSON endpoint).

### Validation & duplicates
- URL: required, `http/https` with a host. Date: required, valid `YYYY-MM-DD`, local today by default; future dates allowed with no warning.
- URL match: lowercased scheme+host, path without trailing `/`, query with `utm_*`, `gh_src`, `source`, `ref` removed.
- Company+req match: company casefolded with extra whitespace removed; both req ids non-blank and exactly equal (as strings).
- On match: dialog lists the matching row(s) with **Save anyway** / **Cancel**.

### Table
- `ttk.Treeview` styled to match the CustomTkinter theme. Visible columns: company, role, location, applied on, resume, status.
- Search: case-insensitive substring over company, role, location, req id, notes (not posting text). Filters: resume (All/Cyber/SE/blank), status (All + 4 values).
- Default order: applied on ascending, ties by file order. Sorting: first click ascending, again descending; case-insensitive; blanks last; status in pipeline order applied → in progress → offer → rejected. Header shows ▲/▼.
- Double-click opens the detail/edit dialog (all fields, multiline posting text + notes). Delete button there, with a confirm dialog.

### Storage
- Write `utf-8-sig` (BOM); read either form. `csv` module, `newline=''`, all values quoted (`QUOTE_ALL`), all values kept as strings (req ids keep leading zeros). The README warns that saving from Excel can strip leading zeros.
- Opening an existing CSV: header must match exactly; unknown status or bad row → refuse to open with a clear error (no auto-fix).
- Conflict check: SHA-256 of file bytes taken when the form/dialog opens, compared before writing. Rows are identified by position, which the check makes safe.
- Save: write `applications.csv.tmp-<random>` in target dir, `fsync`, `os.replace`; on `PermissionError` retry once after 500 ms, then treat as a failed save. Temp file is removed in `finally`.
- Delete uses the same check + atomic write; on failure nothing is changed and an error is shown (no draft needed).
- `recovery-draft.json` (new applications only): a single draft containing just the `record` the user tried to save, written atomically. A newer draft replaces an existing one only after the user approves; a failed draft write keeps the old one. On relaunch: **Reopen** always opens it as a new application with a fresh snapshot / **Discard**. It is cleared after that application saves successfully or on discard.
- Failed edits get no draft. On a write failure (e.g. file locked by Excel) the edit form stays open with the user's values so they can save again. On a conflict the table refreshes, saving that form is disabled, and the user reopens the row; the form stays open so they can copy their changes.

### Verification
- `uv run pytest`: importer against saved HTML fixtures (Greenhouse, Lever, JSON-LD-less page, compensation/benefits stripping); CSV round trip (multiline, Unicode, leading zeros, BOM read/write); duplicate normalization; conflict detection; failed replace on a new application → CSV unchanged + draft written; draft replace/discard; delete.
- `uv run --locked pyinstaller --onefile --windowed --collect-data customtkinter --name JobTracker src/jobtracker/__main__.py`, then run the original draft's acceptance checks manually on a machine/VM without Python or uv. Add: delete with confirm; open the CSV in Excel and confirm Unicode shows correctly.