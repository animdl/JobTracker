# JobTracker

A portable tracker for job applications, shipped as a single
`JobTracker.exe`. Applications are stored in one `applications.csv`.

## Portable use

Copy `JobTracker.exe` to any writable folder and run it. On first launch, 
choose a CSV folder. An existing `applications.csv` there is opened unchanged; 
otherwise a header-only one is created. Use **Change CSV Folder** to switch.

| File | Location |
| --- | --- |
| `settings.json` (remembers the CSV folder) | Beside `JobTracker.exe` |
| `recovery-draft.json` (a new application that failed to save) | Beside `JobTracker.exe` |
| `applications.csv` | The folder you choose |

If a new application can't be saved (the CSV is locked or changed since the
form opened), the CSV is left untouched and the application is kept as a
recovery draft, offered again on the next launch.

**One device at a time.** Only one device should write the CSV at a time. If
the folder is synced (OneDrive, Dropbox, Syncthing), close JobTracker and wait
for sync to finish before opening it on another device.

> [!WARNING]
> Saving the CSV from Excel can strip leading zeros from requisition IDs
> (`000123` becomes `123`). View it in Excel, but make changes in JobTracker.

## Development

```powershell
uv sync
```

```powershell
uv run python -m jobtracker
```

```powershell
uv run pytest
```

## Building the release

```powershell
uv run --locked pyinstaller --onefile --windowed --collect-data customtkinter --name JobTracker src/jobtracker/__main__.py
```

The output is `dist\JobTracker.exe`.
