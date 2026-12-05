# Job Tracker implementation assignments

Copy one complete numbered assignment to an agent at a time. Review its diff and any new files before committing it and starting the next assignment. Use `git status --short` alongside `git diff` because plain `git diff` omits untracked files. If the workspace still has no Git repository, initialize one before Step 1 so you can review and commit each change.

The assignments incorporate `OriginalDraft.md` and the decisions in `Plan.md`. Recovery drafts cover new applications only; a failed edit stays open in its form (Steps 4 and 7). Each assignment is self-contained; where it differs from the planning documents, the assignment wins.

Steps 2–5 build the Tk-free core. Step 5 needs only Steps 1–2, so it can run earlier if storage work stalls. Step 9 ends with a manual acceptance checklist that you run yourself on a clean Windows machine.

## 1. Scaffold the project and prove one-file packaging

**Prerequisite** — Start from the workspace with the planning documents. Read `Plan.md` and `OriginalDraft.md` for context. Perform the build on Windows.

**Implement**

- Scaffold a portable Windows application under `src/jobtracker/`. Set up `__main__.py`, `core/`, and `ui/`. Keep Tk and CustomTkinter imports out of `core/` so it can be tested without opening a window.
- Pin Python 3.12 with uv. Declare `customtkinter`, `httpx`, `beautifulsoup4`, and `lxml` as runtime dependencies and `pyinstaller` and `pytest` in the development dependency group. Include `pyproject.toml`, `uv.lock`, and the Python pin in the diff.
- Add a `.gitignore` for the local environment, generated build artifacts (`build/`, `dist/`, `*.spec`), and the runtime files that development runs write to the project root: `settings.json`, `recovery-draft.json`, and `applications.csv.tmp-*`.
- Add a minimal CustomTkinter hello-world window with themed widgets and text. Set up the package and entry point so the command below works from the project root. This step ends at the packaging spike.

**Verify**

- From the project root, run `uv run --locked python -m jobtracker` and confirm the window opens and closes normally.
- On Windows, run `uv run --locked pyinstaller --onefile --windowed --collect-data customtkinter --name JobTracker src/jobtracker/__main__.py`. Launch `dist\JobTracker.exe` and verify that the theme and fonts render and the window opens and closes without a console. Record whether you actually launched the EXE.
- Confirm `git status` does not list the virtual environment, `build/`, `dist/`, or a `.spec` file.

**Handoff**

- Implement only Step 1. Leave the changes in the working tree for manual review. The user will inspect the diff and commit it. Do not stage or commit changes.
- Return four items: **Proposed commit subject**, **Commit body** as bullets suitable for Git, **What changed** as bullets for review, and **Checks and results** as bullets. Name each command or manual procedure and mark it Passed, Failed, or Skipped. Give reasons for skipped checks and flag any issue that affects review. Under **What changed**, list any new files shown by `git status --short` so the user can review them alongside `git diff`.

## 2. Define application records, validation, and duplicate detection

**Prerequisite** — Step 1 provides the uv project and importable `jobtracker` package. Read `Plan.md` for context. Work in the Tk-free core.

**Implement**

- Define the record and shared schema. Use these exact CSV headers in order: `req id`, `company`, `role`, `location`, `applied on`, `resume`, `status`, `posting url`, `posting text`, `notes`. Use strings for every field. Preserve requisition IDs such as `0042`, Unicode, and multiline text.
- Default a new record to the local date in `YYYY-MM-DD` format, status `applied`, and a blank resume. Resume choices are blank, `Cyber`, and `SE`. Status values are `applied`, `in progress`, `offer`, and `rejected`. Require an HTTP or HTTPS posting URL with a host and a real date in exact `YYYY-MM-DD` format. Allow dates in the future without warning and allow the optional fields to be blank.
- Return all matching rows with their CSV positions so the editor can present a duplicate warning. Match on either the normalized URL or normalized company plus requisition ID. For URLs, lowercase the scheme and host, strip trailing `/` from the path, and remove the `utm_*`, `gh_src`, `source`, and `ref` query parameters while retaining other URL components. Use normalization for comparison only. For company, casefold and collapse surrounding and repeated whitespace. Compare both nonblank requisition IDs exactly as strings. Allow callers to exclude the position of the row being edited.

**Verify**

- Run `uv run pytest` with tests for defaults, partial records, exact date format, leap dates, future dates, valid and invalid URLs, and the allowed choices.
- Verify that normalized URLs match despite the listed differences, meaningful query parameters still distinguish URLs, company whitespace and case normalize, blank requisition IDs never match by company, and `0042` and `42` remain distinct. Cover multiple matches and excluding the edited row.

**Handoff**

- Implement only Step 2. Leave the changes in the working tree for manual review. The user will inspect the diff and commit it. Do not stage or commit changes.
- Return four items: **Proposed commit subject**, **Commit body** as bullets suitable for Git, **What changed** as bullets for review, and **Checks and results** as bullets. Name each command or manual procedure and mark it Passed, Failed, or Skipped. Give reasons for skipped checks and flag any issue that affects review. Under **What changed**, list any new files shown by `git status --short` so the user can review them alongside `git diff`.

## 3. Implement portable settings and CSV storage

**Prerequisite** — Step 2 provides the shared string-based record, header, and validation. Read `Plan.md` for context. Keep storage and settings in the Tk-free core.

**Implement**

- Resolve the install directory to the project root during development and `Path(sys.executable).parent` when frozen. Let callers and tests override it. Provide a startup check that reports an unwritable install directory to the UI. Read and persist the selected target folder in `settings.json` in the install directory. Let the UI prepare a candidate folder and persist it only after opening or initializing its CSV successfully.
- For a selected target folder, open `applications.csv` if it exists or create a header-only file if it is missing. An existing file must remain untouched on open, including if validation fails. Require the exact header in the established order, a well-formed CSV with the exact field count per row, and valid required fields and choices from Step 2. Return a clear error for malformed input or an unknown status. Use the `csv` module with `newline=''`, read UTF-8 with or without BOM, and write `utf-8-sig` using `QUOTE_ALL` for headers and values.
- Expose a snapshot with the CSV path, ordered rows, and SHA-256 of the same file bytes that were parsed. Support append, edit by position, and delete by position. Require the snapshot captured when the form opened and compare its hash to the current file before replacing it. Treat a changed or missing file as a conflict. Use the original CSV positions with the snapshot, even if a UI view has reordered the rows.
- Stage the complete replacement as `applications.csv.tmp-<random>` in the target directory. Flush and `fsync` it before calling `os.replace`. On a `PermissionError` from replacement, wait 500 ms and retry once. Check the file hash again before the retry so an external change during the wait is preserved. Remove the temporary file in `finally`. Expose conflicts and write failures as distinct results so the UI can keep a failed edit open and Step 4 can preserve a failed new application. A failed delete leaves the CSV intact and needs no draft. The app assumes one device writes at a time and that any sync finishes before switching devices.

**Verify**

- Run `uv run pytest` for development and frozen path resolution, settings persistence, first-use creation, and opening an existing CSV without rewriting it. Tests must use temporary install and target directories and never write `settings.json` or a CSV into the project root.
- Test BOM and plain UTF-8 reads, quoted BOM writes, and round trips with multiline content, Unicode, and leading-zero IDs. Check refusal and byte preservation for an incorrect header, a malformed row, and an unknown status.
- Test append, edit, delete, conflicts after the snapshot, successful retry, and exhausted retry. Inject a replacement failure and verify that the original bytes remain intact and no staging file remains. Also verify that a file change during the retry delay prevents replacement.

**Handoff**

- Implement only Step 3. Leave the changes in the working tree for manual review. The user will inspect the diff and commit it. Do not stage or commit changes.
- Return four items: **Proposed commit subject**, **Commit body** as bullets suitable for Git, **What changed** as bullets for review, and **Checks and results** as bullets. Name each command or manual procedure and mark it Passed, Failed, or Skipped. Give reasons for skipped checks and flag any issue that affects review. Under **What changed**, list any new files shown by `git status --short` so the user can review them alongside `git diff`.

## 4. Implement recovery drafts for new applications

**Prerequisite** — Step 3 provides CSV snapshots, observable conflict and write failures, and an overridable install directory. Read `Plan.md` for context. Implement recovery in the Tk-free core for Step 7 to wire into the UI.

**Implement**

- Keep this step free of dialogs and prompts. The core reports state and performs operations; Step 7 asks the user and calls them. Expose: whether a draft exists, save a draft when none exists, replace an existing draft (called only after the UI has the user's approval), load, and discard.
- Drafts cover new applications only. A failed edit or delete gets no draft; Step 7 keeps the edit form open with the user's values instead.
- Store one `recovery-draft.json` in the install directory containing the `record` the user tried to save. Never overwrite an existing draft through the save operation; only the replace operation may do that. Write a new or replacement draft atomically so a failed write preserves any existing draft. Report draft-write failures to the caller so the UI can keep the form values.
- A stored draft always reopens as a new application. The reopened form takes a fresh CSV snapshot, so later external changes still cause a conflict and the normal duplicate check runs on save.
- Keep the draft on disk when it is reopened or the form is closed. Provide a way to clear the draft after the form that reopened it saves successfully, and keep it when an unrelated form saves.

**Verify**

- Run `uv run pytest` and test a failed replacement and an external-change conflict for an append end to end at the core boundary. Verify the CSV bytes stay intact and the submitted values are recoverable after loading the draft from disk. Tests must use temporary install and target directories.
- Check that save refuses to overwrite an existing draft, that replace works, that a draft-write failure preserves the old draft, discard, and that only the associated draft is cleared after a successful save.

**Handoff**

- Implement only Step 4. Leave the changes in the working tree for manual review. The user will inspect the diff and commit it. Do not stage or commit changes.
- Return four items: **Proposed commit subject**, **Commit body** as bullets suitable for Git, **What changed** as bullets for review, and **Checks and results** as bullets. Name each command or manual procedure and mark it Passed, Failed, or Skipped. Give reasons for skipped checks and flag any issue that affects review. Under **What changed**, list any new files shown by `git status --short` so the user can review them alongside `git diff`.

## 5. Implement posting import and cleanup

**Prerequisite** — Steps 1–2 provide the runtime dependencies, record model, and URL validation. Read `Plan.md` for context. This step delivers the Tk-free importer used by the editor in Step 8.

**Implement**

- Fetch a validated public employer posting URL with `httpx` GET, a normal browser User-Agent, and a 15-second timeout. Return a result the UI can use to open the paste fallback when a network error occurs, a response is non-2xx, or neither extraction path finds description text. This includes blocked or expired postings.
- Try JSON-LD `JobPosting` first, including postings in lists or `@graph`. Map `hiringOrganization.name` to company, `title` to role, `jobLocation.address` to city and region, and `identifier.value` to requisition ID. Use `Remote` when `jobLocationType` is `TELECOMMUTE` and join multiple locations with `; `. Preserve string IDs as given. If structured data is missing, unusable, or lacks a description, try visible content in `main` or `article`. Use a visible HTML requisition ID only when an explicit `Req ID`, `Job ID`, or `Requisition` label identifies it. Leave uncertain fields blank.
- Clean extracted descriptions and pasted posting text for an editable draft. Detect section headings from h1–h4, bold-only lines, and short lines ending in `:`. Drop sections with headings that match compensation, salary, pay range, benefits, perks, about us, our mission, who we are, EEO, equal opportunity, accommodation, privacy, or legal. Preserve employer wording in the retained plain text, including role overview, responsibilities, and qualifications. Format list items as `- ` bullets and separate paragraphs by blank lines. Apply the same section rules to heading cues available in pasted plain text. Per-site adapters are outside v1.

**Verify**

- Run `uv run pytest` with local saved Greenhouse, Lever, and JSON-LD-less HTML fixtures. Cover structured field mapping, remote and multiple locations, explicit visible IDs, uncertain fields, fallback when structured data is unusable, and section stripping without changing the retained wording.
- Use simulated HTTP responses and errors to verify the GET configuration and paste fallback on network failure, timeout, non-2xx status, and missing descriptions. Test pasted text with both kept and removed sections. Keep automated tests independent of live sites.

**Handoff**

- Implement only Step 5. Leave the changes in the working tree for manual review. The user will inspect the diff and commit it. Do not stage or commit changes.
- Return four items: **Proposed commit subject**, **Commit body** as bullets suitable for Git, **What changed** as bullets for review, and **Checks and results** as bullets. Name each command or manual procedure and mark it Passed, Failed, or Skipped. Give reasons for skipped checks and flag any issue that affects review. Under **What changed**, list any new files shown by `git status --short` so the user can review them alongside `git diff`.

## 6. Build the main window and applications table

**Prerequisite** — Steps 1–3 provide the application entry point, records, CSV storage, and settings. Read `Plan.md` for context.

**Implement**

- Put search, filtering, sorting, and the mapping from displayed rows to original CSV positions in a Tk-free module such as `core/view.py`, so they can be tested without a window. The UI only renders the result and forwards clicks.
- Replace the hello-world window with the CustomTkinter main window. Check install-directory writability on startup and show an error and exit if it fails. On first use, prompt for a target directory and open or initialize its CSV. On later launches, reopen the saved folder. Add **Change CSV Folder** and update the active view and settings only after the candidate opens successfully. Show clear storage errors. Keep the current folder and rows if switching is canceled or the candidate fails validation. If there is no active folder, leave the folder picker accessible.
- Show a themed `ttk.Treeview` with Company, Role, Location, Applied Date, Resume, and Status. Search by case-insensitive substring across company, role, location, requisition ID, and notes. Exclude posting text from the search corpus. Combine search with a resume filter (All, Cyber, SE, blank) and a status filter (All, applied, in progress, offer, rejected).
- Default to oldest application first and break ties by CSV file order. Make Company, Location, Applied Date, and Status sortable. The first click on a column sorts ascending, and repeated clicks toggle direction. Compare text case-insensitively, put blanks last in both directions, and show `▲` or `▼` on the active heading. Use the status order `applied` → `in progress` → `offer` → `rejected` for ascending. Preserve file order within ties.
- Preserve each displayed row's original CSV position through filtering and sorting. Expose that position on double-click for Step 7's editor. This assignment ends at the table and its editor connection point.

**Verify**

- Run `uv run pytest` against the Tk-free view module and check sorting, status order, blanks, tie order, search and filter combinations, and row positions after the view changes.
- Launch the app and check first-use folder selection, persistence across launches, opening another existing CSV without rewriting it, and error handling for an invalid candidate. Manually verify the visible columns, filters, search, and both directions and header arrows on all four sortable columns.

**Handoff**

- Implement only Step 6. Leave the changes in the working tree for manual review. The user will inspect the diff and commit it. Do not stage or commit changes.
- Return four items: **Proposed commit subject**, **Commit body** as bullets suitable for Git, **What changed** as bullets for review, and **Checks and results** as bullets. Name each command or manual procedure and mark it Passed, Failed, or Skipped. Give reasons for skipped checks and flag any issue that affects review. Under **What changed**, list any new files shown by `git status --short` so the user can review them alongside `git diff`.

## 7. Build the editor, saving, deletion, and recovery prompts

**Prerequisite** — Steps 1–4 and 6 provide the main window, row-position callback, records, validation and duplicate detection, CSV snapshots and writes, and recovery drafts. Read `Plan.md` for context. Reuse those core interfaces. Step 8 adds URL import.

**Implement**

- Add **New Application** once a folder is active. It opens the editor with every field typed by hand. Capture the CSV snapshot when the form opens. Default new forms to local today, status `applied`, and a blank resume. Include all application fields and multiline controls for posting text and notes. Leave a clear place in the form for Step 8 to attach the import action.
- Reuse the dialog for a row opened by double-click. Open against a current CSV snapshot. If the displayed snapshot is stale, refresh the table and have the user select the row again instead of opening a potentially different row at the same position. Bind the edit to the original row position and that snapshot.
- Disable **Change CSV Folder** while any application editor is open, including new, edit, and recovered drafts. Re-enable it when the last editor closes.
- On save, apply the shared validation and present every matching duplicate with **Save anyway** and **Cancel**. Exclude the currently edited row from duplicate checking. An override still uses the original form snapshot for the conflict check. After a successful write, refresh the table from disk and clear the associated recovery draft.
- On conflict or write failure for a new application, show the error and run the recovery flow using the Step 4 operations. When no draft exists, store one. When another draft exists, ask before replacing it. If the user declines or draft persistence fails, keep the submitted values in the form.
- On a write failure for an edit, show the error and keep the form open with the user's values so they can save again once the file is free. On a conflict for an edit, refresh the table and tell the user the file changed; keep the form open so they can copy their changes, but disable saving it, and have them reopen the row. Edits never write a recovery draft.
- In the edit dialog, put **Delete** behind a confirmation. Use the same snapshot conflict check and atomic write. Refresh the table after success and show an error on failure. Leave the existing CSV and any unrelated recovery draft intact on failure.
- After a target CSV opens at launch, offer **Reopen** or **Discard** for any stored draft. **Reopen** opens it as a new application. Keep the draft until that application is saved successfully or the user explicitly discards it.

**Verify**

- Run `uv run pytest`. Launch the app and add an application by hand, then edit it. Check defaults, duplicate cancellation and override, edits after sorting or filtering, multiline content, future dates, and delete cancellation and confirmation.
- Verify that **Change CSV Folder** is disabled with a new, edit, or recovered form open and works again after the form closes.
- For a new application, simulate a failed save and an external CSV edit, then restart to verify draft reopening and discard. Check that a second failure asks before replacing the existing draft.
- For an edit, verify that a write failure keeps the form and its values and that saving again succeeds once the file is free. Verify that a conflict refreshes the table, disables saving that form, and writes no draft.

**Handoff**

- Implement only Step 7. Leave the changes in the working tree for manual review. The user will inspect the diff and commit it. Do not stage or commit changes.
- Return four items: **Proposed commit subject**, **Commit body** as bullets suitable for Git, **What changed** as bullets for review, and **Checks and results** as bullets. Name each command or manual procedure and mark it Passed, Failed, or Skipped. Give reasons for skipped checks and flag any issue that affects review. Under **What changed**, list any new files shown by `git status --short` so the user can review them alongside `git diff`.

## 8. Connect posting import to the editor

**Prerequisite** — Step 5 provides the Tk-free importer. Step 7 provides the editor and its import attachment point. Read `Plan.md` for context.

**Implement**

- Start a new application from a posting URL. Validate the URL first. Capture the CSV snapshot when the form opens, before import starts.
- Run the HTTP import in a background thread and show a spinner while it runs. Disable Company, Role, Location, Requisition ID, and Posting Text while the import is running. On the Tk thread, apply the result and re-enable those fields when the import finishes, including when it ends in a paste fallback. Drop results for a closed form without affecting other forms. Keep the window responsive.
- If the importer reports a blocked, expired, or empty posting, offer a paste dialog, clean the pasted text with the importer's cleanup, and apply it to the draft. Keep the posting URL, leave uncertain values blank, and let users review and edit every imported field before saving. Saving then follows Step 7's flow unchanged.

**Verify**

- Run `uv run pytest`. Launch the app and import a public posting, then edit the draft before saving. Use a blocked or expired URL and complete the paste fallback.
- During a slow import, confirm the window stays responsive and the five fields the importer fills are disabled. Confirm they become editable again after a successful import and after a failed import triggers the paste fallback. Verify that closing the form during import leaves other forms unaffected.

**Handoff**

- Implement only Step 8. Leave the changes in the working tree for manual review. The user will inspect the diff and commit it. Do not stage or commit changes.
- Return four items: **Proposed commit subject**, **Commit body** as bullets suitable for Git, **What changed** as bullets for review, and **Checks and results** as bullets. Name each command or manual procedure and mark it Passed, Failed, or Skipped. Give reasons for skipped checks and flag any issue that affects review. Under **What changed**, list any new files shown by `git status --short` so the user can review them alongside `git diff`.

## 9. Build the release and document it

**Prerequisite** — Steps 1–8 provide the complete app. Read `Plan.md` and `OriginalDraft.md` for context. Build on Windows.

**Implement**

- Run `uv run pytest` and build with `uv run --locked pyinstaller --onefile --windowed --collect-data customtkinter --name JobTracker src/jobtracker/__main__.py`. The release artifact is `dist\JobTracker.exe`; give its location in the handoff. Keep generated build files out of the source diff.
- Document the build and portable use in the README. Explain that `settings.json` and any recovery draft live beside the executable, and that the CSV lives in the folder chosen by the user. Document the single-writer assumption and waiting for sync before switching devices. Warn that saving from Excel can strip leading zeros from requisition IDs.
- Add the manual acceptance checklist below to the README, or as `ACCEPTANCE.md`, so it can be run and ticked off.

**Verify (agent)**

- Confirm the automated suite covers saved import fixtures and section stripping, CSV round trips and BOM reads and writes, duplicate normalization, conflict detection, failed replacement with draft preservation, and deletion. List any gap.
- Launch the built EXE on the build machine and confirm the window, theme, and fonts load.

**Manual acceptance (run by the user)**

These need Windows without Python or uv, Excel, and a second process holding a file open. The agent marks any it could not perform as Skipped.

- On Windows without Python or uv, copy just `JobTracker.exe` to a writable directory and launch it. Confirm the window, theme, and fonts load. Select a new CSV folder and confirm that it creates a header-only UTF-8 CSV with a BOM and these columns in order: `req id`, `company`, `role`, `location`, `applied on`, `resume`, `status`, `posting url`, `posting text`, `notes`. Restart and confirm the folder persists, then switch to a folder containing an existing CSV and verify its contents are unchanged on open.
- Import a public posting, then exercise the paste fallback with a blocked or expired posting. Confirm that relevant employer wording survives cleanup and the draft remains editable. Check defaults, duplicate warning, cancellation, and **Save anyway**. Check search, both filters, edits, and both sort directions for Company, Location, Applied Date, and Status. Check delete cancellation and confirmed deletion.
- Save an application with Unicode, a leading-zero requisition ID, and multiline posting text and notes. Restart and confirm the values survived. Open the CSV in Excel and confirm the Unicode displays correctly.
- On disposable test data, cause a write failure by holding `applications.csv` open in a second Windows process with read sharing only, so the app can read it and replacement is blocked. Keep the handle open through the retry, then release it. Separately, change the CSV after a new-application form has opened to trigger a conflict. For each test, compare the CSV bytes from immediately before and after the failed save and recover the draft after relaunch. Verify that saving a recovered application or explicitly discarding the draft clears it. Repeat the write failure while editing an existing row and confirm the form keeps its values, the CSV bytes are unchanged, and saving succeeds after the handle is released.

**Handoff**

- Implement only Step 9. Leave the changes in the working tree for manual review. The user will inspect the diff and commit it. Do not stage or commit changes.
- Return four items: **Proposed commit subject**, **Commit body** as bullets suitable for Git, **What changed** as bullets for review, and **Checks and results** as bullets. Name each command or manual procedure and mark it Passed, Failed, or Skipped. Give reasons for skipped checks, including if Windows without Python or uv or Excel was unavailable. Flag any issue that affects review. Under **What changed**, list any new files shown by `git status --short` so the user can review them alongside `git diff`.
