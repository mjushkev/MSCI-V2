# MSCI V2

THIS WAS CREATED FOR USE DURING MY CO-OP TERM AT MAGNA INTERNATIONAL. THIS REPO SERVES NO PURPOSE OTHER THAN A PROJECT SHOWCASE.

MSCI V2 is a portable Windows desktop application for indexing CAD part folders and locating related manufacturing documents. It gives engineering users a fast, searchable view of parts spread across local and network drives without modifying the source files.

The application is written in Python with PySide6, stores its local index in SQLite, and exports filtered results with openpyxl.

## Application tour

### Parts and primary actions

![Parts page with Update Database and Export to Excel](docs/screenshots/parts-page.png)

The Parts page is the operational home of the application. Users can search by part number, full IPN, or customer part number and narrow results by customer and project. `Update Database` and `Export to Excel` are available in the top-right action area. A compact note shows the date of the last completed update and displays an update reminder when the index is 14 days old.

### Two-phase database update

![Two-phase database update progress](docs/screenshots/database-update-progress.png)

Database updates run sequentially:

1. Scan configured CAD roots.
2. Scan and associate related documents.

The progress panel reports the current phase, overall percentage, current item, status, cancellation, warnings, and final outcome. A scan-session guard prevents overlapping scans and disables conflicting settings/export actions while work is active. When the worker finishes, the progress panel resets and hides so the normal Parts actions are restored.

### Workbook-aware process-document fallback

![Part Details showing PFMEA and Process Flow fallback actions](docs/screenshots/part-details-workbook.png)

When an exact workbook match is accessible, Part Details displays `Open Workbook` and hides the PFMEA/Process Flow section. The screenshot shows the fallback state: when no accessible workbook exists, the indexed PFMEA and Process Flow actions remain available.

### Configurable Workbook Path

![Settings showing Workbook Path](docs/screenshots/settings-workbook-path.png)

Settings contains configuration and appearance controls. Reset Database remains under the Data section with destructive-action confirmation.

## Core features

- Search indexed parts by part number, IPN, or customer part number.
- Filter results by customer and project.
- Discover parts from recursive CAD folder structures containing `current` directories.
- Associate Packaging Instructions, exact-IPN workbooks, PFMEA, Process Flow, and IPN Setup documents.
- Open associated files and folders with an update prompt when a saved path is unavailable.
- Run one guarded, cancellable, two-phase database update.
- Show the last database-update date and recommend a refresh once it is 14 days old.
- Export the current filtered result set to a formatted Excel workbook.
- Add and edit manual part records without allowing normal scans to prune them.
- Customize dark/light appearance, colors, and font size.
- Maintain scan history and an audit log in the local database.

## File matching rules

### CAD parts

Each configured CAD root is expected to contain customer directories. The scanner recursively finds directories named `current` and derives the project and part number from their relative path.

For a part folder named `12345-6 - CUSTOMER-100`, the literal delimiter `" - "` separates:

- IPN: `12345-6`
- Customer PN: `CUSTOMER-100`

Hyphens inside the IPN are preserved.

### Workbooks

Workbook discovery follows these rules:

- Supported extensions: `.xls`, `.xlsx`, and `.xlsm`.
- Matching uses the complete filename stem, never a hyphen-split prefix.
- Stem comparison is case-insensitive.
- `12345-6.xlsx` matches only IPN `12345-6`; it does not match `12345` or `12345-6-extra`.
- Workbook Path is scanned recursively.
- Directory trees whose names contain `archive`, `old`, or `draft` are skipped case-insensitively.
- If several supported files have the same IPN stem, the newest modification time wins.
- A temporary or partial access failure preserves the last known association.
- A successful, complete scan of an accessible root clears associations that are confirmed missing.

### Packaging Instructions

Packaging folders are matched by the existing five-digit IPN variant rules. Standard and Expendable Pack PDFs are detected by filename.

When a matching IPN folder contains no files anywhere beneath it, scanning continues for another folder with the same IPN name elsewhere in the configured root. If every duplicate is empty, the first empty folder remains available as the folder association.

### PFMEA and Process Flow

Supported Excel files beneath the part's current CAD folder are inspected for `fmea` and `flow` in their filenames. These links remain indexed even when hidden by an accessible exact-IPN workbook.

### IPN Setup documents

IPN Setup folders use the first five IPN digits, exclude archive/old/draft paths, and select the newest supported Excel candidate.

## Unavailable paths

Every path-backed open action validates the stored location when clicked. If the location cannot be opened, the app asks:

> Path Unavailable. Would you like to update the database?

Selecting Yes starts the full two-phase update. If another scan is already running, the overlap guard reports that state instead of starting another worker.

## Architecture

```text
run.py
  └─ app/main.py
      ├─ AppConfig ─────────────── config.json
      ├─ DatabaseManager ───────── data/msci_index.db
      └─ MainWindow
          ├─ PartTableModel
          ├─ PartDetailsDialog
          ├─ IndexingService
          │   ├─ CAD root scan
          │   ├─ Packaging scan
          │   ├─ Workbook scan
          │   ├─ PFMEA/Flow scan
          │   └─ IPN Setup scan
          └─ Excel exporter
```

Important modules:

| Module | Responsibility |
| --- | --- |
| `app/config/settings.py` | JSON-backed configuration and theme settings |
| `app/database/connection.py` | SQLite schema, migration, queries, audit, and CAD folder indexing |
| `app/backend/indexer.py` | Related-document discovery and two-phase orchestration |
| `app/backend/excel_exporter.py` | Filtered `.xlsx` export |
| `app/frontend/main_window.py` | Parts, Settings, dialogs, scan lifecycle, and progress UX |
| `app/frontend/part_table_model.py` | Qt table model and sorting |
| `app/frontend/widgets.py` | Safe local-path opening helpers |

## Local data model

The main `parts` table includes:

- Customer, project, part number, IPN, and customer PN
- CAD folder and description
- Packaging Instructions JSON
- Exact-IPN workbook path
- PFMEA and Process Flow fallback paths
- IPN Setup sheet and folder paths
- Manual-entry flag, creation/modification metadata, and audit user fields

The uniqueness constraint is `(customer, project, part_number)`. Separate `scan_history` and `audit_log` tables record operational history.

Schema version 1 adds the nullable `workbook_path` column. The migration is additive and preserves all existing PFMEA, Process Flow, Packaging, IPN Setup, part, audit, and scan-history data.

## Configuration

Copy `config.example.json` to `config.json`, or launch the application once and configure paths through Settings.

| Setting | Purpose |
| --- | --- |
| `database_relative_path` | SQLite database location, relative to the app unless absolute |
| `scan_paths` | One or more CAD search roots |
| `packaging_instructions_path` | Packaging Instructions root |
| `ipn_setup_folder_roots` | One or more IPN Setup roots |
| `workbook_path` | Recursive exact-IPN workbook root |
| `theme_mode`, `theme`, `font_*` | Appearance settings |
| `window_width`, `window_height` | Last normal window size |

`config.json`, the live SQLite database, and logs are intentionally excluded from source control because they can contain local paths or business data.

## Running the application

### Portable distribution

The internal portable distribution includes Python and dependencies under `vendor/`.

- `Launch_MSCI.bat` starts the windowed application.
- `Launch_MSCI_Debug.bat` starts it with a console for diagnostics.

### Development environment

Python 3.12 is recommended.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item config.example.json config.json
python run.py
```

## Building the Windows installer

The build first compiles a standalone `MSCI_V2.exe` with PyInstaller, then wraps it in a per-user Inno Setup package. The installer does not request administrator privileges: it installs to `%LOCALAPPDATA%\Programs\MSCI V2`, uses per-user Start Menu/Desktop shortcuts, and does not write to protected system locations.

Install Inno Setup 6 for the current user, then build from the repository root:

```powershell
winget install --id JRSoftware.InnoSetup --exact --scope user
.\installer\build_installer.ps1
```

The build script installs its pinned PyInstaller dependency into the ignored `.build-tools` directory. The resulting installer is written to `dist\installer\MSCI_V2_Setup_2.0.2.exe`. Pass a four-part or three-part version when needed:

```powershell
.\installer\build_installer.ps1 -Version 2.0.2
```

The installer seeds a fresh installation with the approved `M:` drive search paths and the validated database supplied at build time. Both files use install-if-missing rules: upgrades never overwrite an existing `config.json` or database, and uninstall preserves config, database, and logs.

The seed database is intentionally ignored by Git. Place it at `installer\assets\msci_index.db`, or provide another path while building:

```powershell
.\installer\build_installer.ps1 -DatabasePath "C:\path\to\msci_index.db"
```

Run the isolated installer lifecycle smoke test with:

```powershell
.\installer\smoke_test_installer.ps1
```

## Tests

The test suite uses Python's standard `unittest` framework and temporary databases/directories.

```powershell
$env:PYTHONPATH = "$PWD\vendor;$PWD"
.\vendor\python\python.exe -m unittest discover -s tests -v
```

Coverage includes:

- Additive database migration and preservation of unrelated document data
- Exact and case-insensitive workbook stem matching
- Hyphenated IPNs such as `12345-6`
- `.xls`, `.xlsx`, and `.xlsm` duplicates with newest-file selection
- Archive/old/draft exclusion
- Missing and inaccessible workbook states
- Empty duplicate Packaging Instruction folders
- Combined scan order, recoverable failure behavior, and cancellation
- Workbook-found, workbook-missing, and stale-workbook Part Details states
- Unavailable-path update prompting

## Generating documentation screenshots

Screenshots are generated from a temporary, fictional dataset. The generator never uses the live database or personal configuration.

```powershell
$env:QT_QPA_PLATFORM = "windows"
$env:PYTHONPATH = "$PWD\vendor;$PWD"
.\vendor\python\python.exe .\tools\generate_screenshots.py .\docs\screenshots
```

## Safety and privacy

- Source CAD and document files are opened read-only through the operating system.
- Scanning indexes paths; it does not move, edit, or delete source documents.
- Database reset affects only the local index and scan history.
- Incomplete scans avoid pruning or clearing associations where access failures make absence uncertain.
- The repository excludes the bundled runtime, live database, logs, personal configuration, exports, and generated bytecode.

## Troubleshooting

### No CAD parts are found

Confirm that each configured root contains customer folders and that part trees include directories named `current`.

### Workbook is not associated

Confirm that the extension is supported and that the complete filename stem exactly matches the stored IPN. Check that the file is not under an archive, old, or draft directory.

### A path is unavailable

Select Yes in the update prompt. If the root is temporarily offline, the previous association is retained and the update completes with warnings.

### Index cleanup is skipped

Cleanup is intentionally skipped when the CAD scan encounters inaccessible directories. This protects unrelated indexed rows during network or permission failures.

### Logs

Runtime diagnostics are written to `logs/msci_cad_index.log` with rotation.

## Project history

MSCI V2 supersedes an earlier Tkinter monolith. The legacy source is archived outside the active application and is not part of the maintained runtime.

Created by mjushkev.
