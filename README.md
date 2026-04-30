# MSCI Portable App

This folder is self-contained for Windows. It includes:

- App source code
- Local SQLite data/log/config folders
- Local Python runtime in `vendor/python`
- Local Python packages in `vendor` including PySide6 and openpyxl

## Run On This Or Another Windows Computer

Double-click:

```text
Launch_MSCI.bat
```

For troubleshooting with a visible console, run:

```text
Launch_MSCI_Debug.bat
```

No Python install, pip install, PATH changes, or internet access should be required after this folder is moved.

## App File Safety

The application scans configured search roots read-only. It does not modify, delete, or move CAD/document/system files. It only writes inside this app folder: `config.json`, `data/msci_index.db`, and files under `logs/`.