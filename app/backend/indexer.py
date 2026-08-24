from __future__ import annotations

import datetime as dt
import json
import logging
import os
import re
from pathlib import Path
from typing import Any, Callable

from app.config.settings import AppConfig
from app.database.connection import DatabaseManager


EXCEL_EXTENSIONS = (".xls", ".xlsx", ".xlsm")
WORKBOOK_EXCLUDED_DIRECTORY_KEYWORDS = ("archive", "old", "draft")
DOCUMENT_TYPES = {"packaging", "workbook", "process", "ipn_setup"}


class ScanCancelled(Exception):
    pass


def raise_if_cancelled(should_cancel: Callable[[], bool] | None) -> None:
    if should_cancel and should_cancel():
        raise ScanCancelled()


def get_pi_variants(ipn: str) -> list[str]:
    if not ipn or not isinstance(ipn, str):
        return []
    if re.fullmatch(r"\d{5}", ipn):
        return [ipn]
    match = re.fullmatch(r"(\d{5})-(\d+)", ipn)
    if match:
        base_ipn, suffix = match.groups()
        variants = [base_ipn]
        if len(base_ipn) >= len(suffix):
            variants.append(base_ipn[: -len(suffix)] + suffix)
        return variants
    return [ipn]


def iter_directories(root: str | Path, should_cancel: Callable[[], bool] | None = None):
    stack = [str(root)]
    while stack:
        raise_if_cancelled(should_cancel)
        path = stack.pop()
        try:
            with os.scandir(path) as entries:
                for entry in entries:
                    raise_if_cancelled(should_cancel)
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                            yield entry
                    except OSError:
                        logging.exception("Could not inspect directory entry %s", entry.path)
        except OSError:
            logging.exception("Could not scan directory %s", path)


def directory_contains_file(
    root: str | Path,
    should_cancel: Callable[[], bool] | None = None,
) -> bool:
    stack = [str(root)]
    while stack:
        raise_if_cancelled(should_cancel)
        path = stack.pop()
        try:
            with os.scandir(path) as entries:
                for entry in entries:
                    raise_if_cancelled(should_cancel)
                    try:
                        if entry.is_file(follow_symlinks=False):
                            return True
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                    except OSError:
                        logging.exception("Could not inspect packaging directory entry %s", entry.path)
        except OSError:
            logging.exception("Could not inspect packaging directory %s", path)
    return False


def is_excluded_workbook_directory(name: str) -> bool:
    lowered = name.casefold()
    return any(keyword in lowered for keyword in WORKBOOK_EXCLUDED_DIRECTORY_KEYWORDS)


def newest_workbook(paths: list[Path]) -> Path | None:
    if not paths:
        return None

    def sort_key(path: Path) -> tuple[float, str]:
        try:
            modified = path.stat().st_mtime
        except OSError:
            modified = 0.0
        return modified, str(path).casefold()

    return max(paths, key=sort_key)


def scan_packaging_folder(folder_path: str, should_cancel: Callable[[], bool] | None = None) -> dict[str, str]:
    found_files = {"folder": folder_path}
    try:
        with os.scandir(folder_path) as entries:
            for entry in entries:
                raise_if_cancelled(should_cancel)
                if not entry.is_file(follow_symlinks=False):
                    continue
                filename_lower = entry.name.lower()
                if not filename_lower.endswith(".pdf"):
                    continue
                if "standard pack" in filename_lower and "standard" not in found_files:
                    found_files["standard"] = entry.path
                elif "expendable pack" in filename_lower and "expendable" not in found_files:
                    found_files["expendable"] = entry.path
    except OSError:
        logging.exception("Could not inspect packaging folder %s", folder_path)
    return found_files


def find_packaging_files(
    ipn: str,
    root: str,
    should_cancel: Callable[[], bool] | None = None,
) -> dict[str, dict[str, str]]:
    if not ipn or not root:
        return {}
    raise_if_cancelled(should_cancel)
    pi_path = Path(root)
    if not pi_path.exists():
        return {}

    all_found_files: dict[str, dict[str, str]] = {}
    empty_candidates: dict[str, dict[str, str]] = {}
    remaining = {variant for variant in get_pi_variants(ipn) if re.fullmatch(r"\d{5}", variant)}
    if not remaining:
        return {}

    for item in iter_directories(pi_path, should_cancel):
        if item.name in remaining:
            candidate = scan_packaging_folder(item.path, should_cancel)
            if directory_contains_file(item.path, should_cancel):
                all_found_files[item.name] = candidate
                remaining.remove(item.name)
            else:
                empty_candidates.setdefault(item.name, candidate)
            if not remaining:
                break
    for variant in remaining:
        if variant in empty_candidates:
            all_found_files[variant] = empty_candidates[variant]
    return all_found_files


def find_process_documents(
    current_folder_path: str,
    should_cancel: Callable[[], bool] | None = None,
) -> dict[str, str | None]:
    found_docs: dict[str, str | None] = {"pfmea": None, "flow": None}
    if not current_folder_path or not os.path.isdir(current_folder_path):
        return found_docs

    stack = [current_folder_path]
    while stack:
        raise_if_cancelled(should_cancel)
        folder = stack.pop()
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    raise_if_cancelled(should_cancel)
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                            continue
                        if not entry.is_file(follow_symlinks=False):
                            continue
                        filename_lower = entry.name.lower()
                        if not filename_lower.endswith(EXCEL_EXTENSIONS):
                            continue
                        if not found_docs["pfmea"] and "fmea" in filename_lower:
                            found_docs["pfmea"] = entry.path
                        if not found_docs["flow"] and "flow" in filename_lower:
                            found_docs["flow"] = entry.path
                        if found_docs["pfmea"] and found_docs["flow"]:
                            return found_docs
                    except OSError:
                        logging.exception("Could not inspect process document entry %s", entry.path)
        except OSError:
            logging.exception("Could not scan process document folder %s", folder)
    return found_docs


def find_ipn_setup_documents(
    ipn: str,
    folder_roots: list[str],
    should_cancel: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    found_docs: dict[str, Any] = {"folder": None, "sheet": None, "count": -1}
    if not ipn:
        return found_docs
    raise_if_cancelled(should_cancel)
    ipn_prefix = ipn[:5]
    if not (len(ipn_prefix) == 5 and ipn_prefix.isdigit()):
        return found_docs

    for setup_root in folder_roots:
        setup_path = Path(setup_root)
        if not setup_path.is_dir():
            continue
        target_folder = None
        try:
            for item in iter_directories(setup_path, should_cancel):
                if item.name.startswith(ipn_prefix):
                    target_folder = Path(item.path)
                    found_docs["folder"] = item.path
                    break
        except Exception:
            logging.exception("Error scanning IPN setup root %s", setup_path)
            continue

        if target_folder:
            excel_files = []
            for file in target_folder.iterdir():
                raise_if_cancelled(should_cancel)
                if (
                    file.is_file()
                    and not file.name.startswith("~")
                    and file.suffix.lower() in EXCEL_EXTENSIONS
                ):
                    excel_files.append(file)
            found_docs["count"] = len(excel_files)
            if excel_files:
                found_docs["sheet"] = str(max(excel_files, key=lambda file: file.stat().st_mtime))
            return found_docs
    return found_docs


class IndexingService:
    def __init__(self, config: AppConfig, database: DatabaseManager):
        self.config = config
        self.database = database

    def scan_cad_roots(
        self,
        progress_callback=None,
        should_cancel: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        results: dict[str, Any] = {
            "cad_parts_found": 0,
            "cad_parts_added": 0,
            "cad_parts_updated": 0,
            "cad_parts_deleted": 0,
            "inaccessible_dirs": 0,
            "prune_skipped": False,
            "doc_parts_scanned": 0,
            "doc_parts_updated": 0,
            "cancelled": False,
            "errors": [],
        }
        total_roots = len(self.config.scan_paths)
        for root_index, root in enumerate(self.config.scan_paths, start=1):
            if should_cancel and should_cancel():
                results["cancelled"] = True
                break

            def root_progress(payload: dict[str, Any]) -> None:
                if progress_callback:
                    progress_callback(
                        {
                            "phase": "Scanning configured folders",
                            "current": root_index,
                            "total": total_roots,
                            "item": payload.get("item") or root,
                            "status": (
                                f"Found {payload.get('found', 0)}, added {payload.get('added', 0)}, "
                                f"updated {payload.get('updated', 0)}"
                            ),
                            "phase_fraction": (root_index - 1) / max(total_roots, 1),
                        }
                    )

            if progress_callback:
                progress_callback(
                    {
                        "phase": "Scanning configured folders",
                        "current": root_index,
                        "total": total_roots,
                        "item": root,
                        "status": f"Scanning root {root_index} of {total_roots}",
                        "phase_fraction": (root_index - 1) / max(total_roots, 1),
                    }
                )
            scan_result = self.database.scan_directory(
                root,
                progress_callback=root_progress,
                should_cancel=should_cancel,
            )
            if scan_result.get("cancelled"):
                results["cancelled"] = True
                results["cad_parts_found"] += scan_result.get("parts_found", 0)
                results["cad_parts_added"] += scan_result.get("parts_added", 0)
                results["cad_parts_updated"] += scan_result.get("parts_updated", 0)
                results["inaccessible_dirs"] += scan_result.get("inaccessible_dirs", 0)
                results["prune_skipped"] = True
                break
            if "error" in scan_result:
                results["errors"].append(scan_result["error"])
                continue
            results["cad_parts_found"] += scan_result.get("parts_found", 0)
            results["cad_parts_added"] += scan_result.get("parts_added", 0)
            results["cad_parts_updated"] += scan_result.get("parts_updated", 0)
            results["cad_parts_deleted"] += scan_result.get("parts_deleted", 0)
            results["inaccessible_dirs"] += scan_result.get("inaccessible_dirs", 0)
            results["prune_skipped"] = results["prune_skipped"] or scan_result.get("prune_skipped", False)
            if progress_callback:
                progress_callback(
                    {
                        "phase": "Scanning configured folders",
                        "current": root_index,
                        "total": total_roots,
                        "item": root,
                        "status": f"Completed root {root_index} of {total_roots}",
                        "phase_fraction": root_index / max(total_roots, 1),
                    }
                )

        return results

    def scan_all(
        self,
        progress_callback=None,
        should_cancel: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        def phase_progress(phase_index: int):
            def emit(payload: dict[str, Any]) -> None:
                if not progress_callback:
                    return
                normalized = dict(payload)
                phase_fraction = max(0.0, min(1.0, float(payload.get("phase_fraction", 0.0))))
                normalized["overall"] = int((((phase_index - 1) + phase_fraction) / 2) * 100)
                normalized["phase_index"] = phase_index
                normalized["phase_count"] = 2
                progress_callback(normalized)

            return emit

        results = self.scan_cad_roots(
            progress_callback=phase_progress(1),
            should_cancel=should_cancel,
        )
        if results.get("cancelled"):
            return results

        doc_result = self.update_document_links(
            progress_callback=phase_progress(2),
            should_cancel=should_cancel,
        )
        results["doc_parts_scanned"] = doc_result["scanned"]
        results["doc_parts_updated"] = doc_result["updated"]
        results["errors"].extend(doc_result["errors"])
        results["cancelled"] = bool(doc_result.get("cancelled"))
        return results

    def update_document_links_for_part(
        self,
        part_id: int,
        document_types: set[str] | None = None,
        progress_callback=None,
        should_cancel: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        document_types = document_types or DOCUMENT_TYPES
        part = self.database.get_part_by_id(part_id)
        if not part:
            return {"scanned": 0, "updated": 0, "part": None, "errors": ["Part was not found."]}

        if progress_callback:
            progress_callback({"phase": "Scanning related documents", "current": 0, "total": 1, "updated": 0})

        errors: list[str] = []
        updated = 0
        try:
            raise_if_cancelled(should_cancel)
            updates = self._document_updates(part, document_types, should_cancel=should_cancel)
            if updates and self.database.update_part(part["id"], updates):
                updated = 1
        except ScanCancelled:
            return {"scanned": 0, "updated": 0, "part": part, "cancelled": True, "errors": []}
        except Exception as exc:
            logging.exception("Document link scan failed for part %s", part_id)
            errors.append(str(exc))

        refreshed = self.database.get_part_by_id(part_id)
        if progress_callback:
            progress_callback({"phase": "Scanning related documents", "current": 1, "total": 1, "updated": updated})
        return {"scanned": 1, "updated": updated, "part": refreshed, "errors": errors}

    def update_document_links(
        self,
        progress_callback=None,
        should_cancel: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        start = dt.datetime.now()
        parts = self.database.search_parts(limit=-1)
        document_types = DOCUMENT_TYPES
        updated = 0
        scanned = 0
        errors: list[str] = []

        try:
            raise_if_cancelled(should_cancel)
            if progress_callback:
                progress_callback(
                    {
                        "phase": "Scanning related documents",
                        "item": "Packaging Instructions",
                        "status": "Indexing packaging folders",
                        "phase_fraction": 0.02,
                    }
                )
            packaging_root = self.config.packaging_instructions_path.strip()
            packaging_authoritative = bool(packaging_root and Path(packaging_root).is_dir())
            if packaging_root and not packaging_authoritative:
                errors.append(f"Packaging Instructions root is not accessible: {packaging_root}")
            packaging_map = (
                self._build_packaging_map(parts, progress_callback, should_cancel)
                if packaging_authoritative
                else {}
            )
            if progress_callback:
                progress_callback(
                    {
                        "phase": "Scanning related documents",
                        "item": "Workbook Path",
                        "status": "Matching workbooks to exact IPNs",
                        "phase_fraction": 0.20,
                    }
                )
            workbook_map, workbook_errors, workbook_authoritative = self._build_workbook_map(
                parts,
                progress_callback,
                should_cancel,
            )
            errors.extend(workbook_errors)
            ipn_prefixes = {
                match.group(1)
                for part in parts
                if (match := re.match(r"(\d{5})", part.get("ipn", "") or ""))
            }
            if progress_callback:
                progress_callback(
                    {
                        "phase": "Scanning related documents",
                        "item": "IPN Setup Documents",
                        "status": "Indexing IPN setup folders",
                        "phase_fraction": 0.35,
                    }
                )
            configured_ipn_roots = [root for root in self.config.ipn_setup_folder_roots if root]
            ipn_authoritative = bool(configured_ipn_roots) and all(
                Path(root).is_dir() for root in configured_ipn_roots
            )
            for root in configured_ipn_roots:
                if not Path(root).is_dir():
                    errors.append(f"IPN Setup root is not accessible: {root}")
            ipn_map = self._build_ipn_setup_map(ipn_prefixes, progress_callback, should_cancel)
        except ScanCancelled:
            return {
                "scanned": scanned,
                "updated": updated,
                "duration": (dt.datetime.now() - start).total_seconds(),
                "cancelled": True,
                "errors": errors,
            }

        for index, part in enumerate(parts, start=1):
            try:
                raise_if_cancelled(should_cancel)
                updates = self._document_updates(
                    part,
                    document_types,
                    packaging_map=packaging_map,
                    packaging_authoritative=packaging_authoritative,
                    workbook_map=workbook_map,
                    workbook_authoritative=workbook_authoritative,
                    ipn_setup_map=ipn_map,
                    ipn_setup_authoritative=ipn_authoritative,
                    should_cancel=should_cancel,
                )

                if updates and self.database.update_part(part["id"], updates):
                    updated += 1
                scanned = index

                if progress_callback:
                    progress_callback(
                        {
                            "phase": "Scanning related documents",
                            "current": index,
                            "total": len(parts),
                            "item": part.get("part_number") or part.get("ipn") or f"Part {part.get('id')}",
                            "status": f"Updated {updated} part records",
                            "updated": updated,
                            "phase_fraction": 0.50 + (0.50 * index / max(len(parts), 1)),
                        }
                    )
            except ScanCancelled:
                return {
                    "scanned": scanned,
                    "updated": updated,
                    "duration": (dt.datetime.now() - start).total_seconds(),
                    "cancelled": True,
                    "errors": errors,
                }
            except Exception as exc:
                logging.exception("Document link update failed for part %s", part.get("id"))
                errors.append(str(exc))

        return {
            "scanned": len(parts),
            "updated": updated,
            "duration": (dt.datetime.now() - start).total_seconds(),
            "cancelled": False,
            "errors": errors,
        }

    def _document_updates(
        self,
        part: dict[str, Any],
        document_types: set[str],
        packaging_map: dict[int, dict[str, dict[str, str]]] | None = None,
        packaging_authoritative: bool | None = None,
        workbook_map: dict[str, str] | None = None,
        workbook_authoritative: bool = True,
        ipn_setup_map: dict[str, dict[str, str | None]] | None = None,
        ipn_setup_authoritative: bool | None = None,
        should_cancel: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        updates: dict[str, Any] = {}

        if "packaging" in document_types and self.config.packaging_instructions_path:
            raise_if_cancelled(should_cancel)
            pi_files = {}
            if packaging_map is not None:
                pi_files = packaging_map.get(int(part["id"]), {})
                authoritative = bool(packaging_authoritative)
            else:
                authoritative = Path(self.config.packaging_instructions_path).is_dir()
            if packaging_map is None and authoritative:
                pi_files = find_packaging_files(
                    part.get("ipn", ""),
                    self.config.packaging_instructions_path,
                    should_cancel=should_cancel,
                )
            pi_json = json.dumps(pi_files, sort_keys=True) if pi_files else None
            if authoritative and pi_json != part.get("packaging_instruction"):
                updates["packaging_instruction"] = pi_json

        if "workbook" in document_types and workbook_map is not None:
            raise_if_cancelled(should_cancel)
            ipn_key = str(part.get("ipn") or "").casefold()
            workbook_path = workbook_map.get(ipn_key)
            if workbook_path is not None or workbook_authoritative:
                if workbook_path != part.get("workbook_path"):
                    updates["workbook_path"] = workbook_path

        if "process" in document_types:
            raise_if_cancelled(should_cancel)
            current_folder = part.get("folder_path", "")
            if current_folder and Path(current_folder).is_dir():
                proc_docs = find_process_documents(current_folder, should_cancel=should_cancel)
                if proc_docs.get("pfmea") != part.get("pfmea_path"):
                    updates["pfmea_path"] = proc_docs.get("pfmea")
                if proc_docs.get("flow") != part.get("flow_path"):
                    updates["flow_path"] = proc_docs.get("flow")

        if "ipn_setup" in document_types and self.config.ipn_setup_folder_roots:
            raise_if_cancelled(should_cancel)
            base_ipn_match = re.match(r"(\d{5})", part.get("ipn", "") or "")
            ipn_doc: dict[str, str | None] = {"sheet": None, "folder": None}
            authoritative = (
                bool(ipn_setup_authoritative)
                if ipn_setup_map is not None
                else any(Path(root).is_dir() for root in self.config.ipn_setup_folder_roots)
            )
            if base_ipn_match:
                if ipn_setup_map is not None:
                    ipn_doc = ipn_setup_map.get(base_ipn_match.group(1), ipn_doc)
                else:
                    ipn_doc = find_ipn_setup_documents(
                        part.get("ipn", ""),
                        self.config.ipn_setup_folder_roots,
                        should_cancel=should_cancel,
                    )
            if (ipn_doc.get("sheet") is not None or authoritative) and ipn_doc.get("sheet") != part.get("ipn_setup_sheet_path"):
                updates["ipn_setup_sheet_path"] = ipn_doc.get("sheet")
            if (ipn_doc.get("folder") is not None or authoritative) and ipn_doc.get("folder") != part.get("ipn_setup_folder_path"):
                updates["ipn_setup_folder_path"] = ipn_doc.get("folder")

        return updates

    def _build_packaging_map(
        self,
        parts: list[dict[str, Any]],
        progress_callback=None,
        should_cancel: Callable[[], bool] | None = None,
    ) -> dict[int, dict[str, dict[str, str]]]:
        root = self.config.packaging_instructions_path
        if not root or not Path(root).is_dir():
            return {}

        variant_to_parts: dict[str, list[int]] = {}
        part_variants: dict[int, list[str]] = {}
        for part in parts:
            variants = [variant for variant in get_pi_variants(part.get("ipn", "")) if re.fullmatch(r"\d{5}", variant)]
            if not variants:
                continue
            part_id = int(part["id"])
            part_variants[part_id] = variants
            for variant in variants:
                variant_to_parts.setdefault(variant, []).append(part_id)

        if not variant_to_parts:
            return {}

        found_by_variant: dict[str, dict[str, str]] = {}
        empty_candidates: dict[str, dict[str, str]] = {}
        folders_seen = 0
        for item in iter_directories(root, should_cancel):
            folders_seen += 1
            if item.name in variant_to_parts and item.name not in found_by_variant:
                candidate = scan_packaging_folder(item.path, should_cancel)
                if directory_contains_file(item.path, should_cancel):
                    found_by_variant[item.name] = candidate
                else:
                    empty_candidates.setdefault(item.name, candidate)
            if progress_callback and folders_seen % 250 == 0:
                progress_callback(
                    {
                        "phase": "Scanning related documents",
                        "current": len(found_by_variant),
                        "total": len(variant_to_parts),
                        "item": item.path,
                        "status": "Searching packaging folders",
                        "phase_fraction": 0.10,
                    }
                )
            if len(found_by_variant) == len(variant_to_parts):
                break

        for variant, candidate in empty_candidates.items():
            found_by_variant.setdefault(variant, candidate)

        result: dict[int, dict[str, dict[str, str]]] = {}
        for part_id, variants in part_variants.items():
            found = {variant: found_by_variant[variant] for variant in variants if variant in found_by_variant}
            if found:
                result[part_id] = found
        return result

    def _build_workbook_map(
        self,
        parts: list[dict[str, Any]],
        progress_callback=None,
        should_cancel: Callable[[], bool] | None = None,
    ) -> tuple[dict[str, str], list[str], bool]:
        root = self.config.workbook_path.strip()
        if not root:
            return {}, [], True

        root_path = Path(root)
        if not root_path.is_dir():
            return {}, [f"Workbook Path is not accessible: {root}"], False

        needed_ipns = {
            str(part.get("ipn") or "").casefold()
            for part in parts
            if str(part.get("ipn") or "").strip()
        }
        candidates: dict[str, list[Path]] = {}
        errors: list[str] = []
        complete = True
        stack = [str(root_path)]
        files_seen = 0

        while stack:
            raise_if_cancelled(should_cancel)
            folder = stack.pop()
            try:
                with os.scandir(folder) as entries:
                    for entry in entries:
                        raise_if_cancelled(should_cancel)
                        try:
                            if entry.is_dir(follow_symlinks=False):
                                if not is_excluded_workbook_directory(entry.name):
                                    stack.append(entry.path)
                                continue
                            if not entry.is_file(follow_symlinks=False) or entry.name.startswith("~"):
                                continue
                            file_path = Path(entry.path)
                            if file_path.suffix.casefold() not in EXCEL_EXTENSIONS:
                                continue
                            files_seen += 1
                            ipn_key = file_path.stem.casefold()
                            if ipn_key in needed_ipns:
                                candidates.setdefault(ipn_key, []).append(file_path)
                            if progress_callback and files_seen % 100 == 0:
                                progress_callback(
                                    {
                                        "phase": "Scanning related documents",
                                        "item": entry.path,
                                        "status": f"Checked {files_seen} workbook files",
                                        "phase_fraction": 0.28,
                                    }
                                )
                        except OSError as exc:
                            complete = False
                            errors.append(f"Workbook entry is inaccessible: {entry.path} ({exc})")
            except OSError as exc:
                complete = False
                errors.append(f"Workbook folder is inaccessible: {folder} ({exc})")

        matches: dict[str, str] = {}
        for ipn_key, paths in candidates.items():
            accessible_paths: list[Path] = []
            for path in paths:
                try:
                    path.stat()
                    accessible_paths.append(path)
                except OSError as exc:
                    complete = False
                    errors.append(f"Workbook file is inaccessible: {path} ({exc})")
            selected = newest_workbook(accessible_paths)
            if selected:
                matches[ipn_key] = str(selected)

        return matches, errors, complete

    def _build_ipn_setup_map(
        self,
        needed_prefixes: set[str] | None = None,
        progress_callback=None,
        should_cancel: Callable[[], bool] | None = None,
    ) -> dict[str, dict[str, str | None]]:
        exclusion_keywords = ["archive", "old", "draft"]
        all_candidates: dict[str, list[tuple[Path, str]]] = {}
        folders_seen = 0

        for root in self.config.ipn_setup_folder_roots:
            root_path = Path(root)
            if not root_path.is_dir():
                continue
            for item in iter_directories(root_path, should_cancel):
                folders_seen += 1
                if any(keyword in item.path.lower() for keyword in exclusion_keywords):
                    continue
                match = re.match(r"(\d{5})", item.name)
                if not match:
                    continue
                ipn_prefix = match.group(1)
                if needed_prefixes is not None and ipn_prefix not in needed_prefixes:
                    continue
                excel_files = self._excel_files_in_folder(item.path, should_cancel)
                if excel_files:
                    all_candidates.setdefault(ipn_prefix, []).extend((file, item.path) for file in excel_files)
                if progress_callback and folders_seen % 250 == 0:
                    progress_callback(
                        {
                            "phase": "Scanning related documents",
                            "current": len(all_candidates),
                            "total": len(needed_prefixes or all_candidates),
                            "item": item.path,
                            "status": "Searching IPN setup folders",
                            "phase_fraction": 0.42,
                        }
                    )

        result: dict[str, dict[str, str | None]] = {}
        for ipn_prefix, candidates in all_candidates.items():
            if not candidates:
                continue
            newest_file, folder = max(candidates, key=lambda candidate: self._safe_mtime(candidate[0]))
            result[ipn_prefix] = {"sheet": str(newest_file), "folder": folder}
        return result

    @staticmethod
    def _excel_files_in_folder(
        folder_path: str,
        should_cancel: Callable[[], bool] | None = None,
    ) -> list[Path]:
        files: list[Path] = []
        try:
            with os.scandir(folder_path) as entries:
                for entry in entries:
                    raise_if_cancelled(should_cancel)
                    if (
                        entry.is_file(follow_symlinks=False)
                        and not entry.name.startswith("~")
                        and entry.name.lower().endswith(EXCEL_EXTENSIONS)
                    ):
                        files.append(Path(entry.path))
        except OSError:
            logging.exception("Could not inspect IPN setup folder %s", folder_path)
        return files

    @staticmethod
    def _safe_mtime(path: Path) -> float:
        try:
            return path.stat().st_mtime
        except OSError:
            return 0.0
