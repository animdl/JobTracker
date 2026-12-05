# Job Tracker

Build a portable Windows desktop tracker with Python and CustomTkinter. Use uv to pin Python and manage dependencies. Commit pyproject.toml and uv.lock, add PyInstaller to the development dependency group, and build on Windows with uv run --locked and PyInstaller’s --onefile --windowed options. Ship a single JobTracker.exe. CustomTkinter packaging guide (→ customtkinter.tomschimansky.com) · uv locking and syncing (→ docs.astral.sh)

## Workflow

- Paste a public employer posting URL to open an editable draft. Read JobPosting metadata first, then try the visible page. Offer a paste fallback for blocked or expired pages. Leave uncertain fields blank.
- Preserve the employer’s wording for the role overview, responsibilities, and qualifications. Omit clearly labeled compensation, benefits, mission, and policy sections. Let the user edit the result before saving.
- Default the application date to today and status to applied. Leave resume blank until the user selects Cyber or SE. Allow partial records with a valid URL and date. Warn on a matching URL or matching company and requisition ID, with an explicit override.
- Show applications oldest first in a searchable table with resume and status filters. Clicking Company, Location, Applied Date, or Status sorts by that column. Clicking it again reverses the order. Open a row to view its full posting text or edit its fields, including optional multiline notes.

## Storage

- Install directory. Resolve it from the actual path of JobTracker.exe. Store the selected target folder in settings.json beside the executable. Offer a folder picker on first use and a Change CSV Folder control. The install directory must be writable.
- Target directory. Open an existing applications.csv, or create a header-only CSV when the folder is selected. Use UTF-8, YYYY-MM-DD dates, and these columns in order: req id, company, role, location, applied on, resume, status, posting url, posting text, notes. Status values are applied, in progress, rejected, and offer.
- Save and recovery. Check whether the CSV changed since the form opened. Stage the replacement in a temporary file in the target directory, replace applications.csv, and clean up the temporary file. On a conflict or failed save, preserve the existing CSV and save the unsaved application as recovery-draft.json beside the EXE. Offer to reopen the draft on the next launch and clear it after a successful save or explicit discard. Assume one device writes at a time and sync finishes before switching devices.

## Acceptance checks

- Run the standalone EXE on Windows without Python or uv. Verify that first use creates the expected CSV, the folder persists across launches, and switching folders opens an existing CSV without overwriting it.
- Import a public posting and a pasted posting. Verify cleanup, review, duplicate warnings, search, filters, edits, and sorting in both directions on all four sortable columns.
- Verify that multiline posting text and notes, Unicode, and requisition IDs with leading zeros survive saving and reopening. Simulate a failed save and an external CSV change, then confirm that the existing CSV is preserved and the draft can be recovered after relaunch.