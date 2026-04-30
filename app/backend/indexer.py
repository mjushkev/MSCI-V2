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


DOCUMENT_TYPES = {"packaging", "process", "ipn_setup"}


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
    remaining = {variant for variant in get_pi_variants(ipn) if re.fullmatch(r"\d{5}", variant)}
    if not remaining:
        return {}

    for item in iter_directories(pi_path, should_cancel):
        if item.name in remaining:
            all_found_files[item.name] = scan_packaging_folder(item.path, should_cancel)
            remaining.remove(item.name)
            if not remaining:
                break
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
                        if not filename_lower.endswith((".xls", ".xlsx", ".xlsm")):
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
                    and file.suffix.lower() in [".xls", ".xlsx", ".xlsm"]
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

    def scan_cad_roots(self, progress_callback=None) -> dict[str, Any]:
        results: dict[str, Any] = {
            "cad_parts_found": 0,
            "cad_parts_added": 0,
            "cad_parts_updated": 0,
            "cad_parts_deleted": 0,
            "inaccessible_dirs": 0,
            "prune_skipped": False,
            "doc_parts_scanned": 0,
            "doc_parts_updated": 0,
            "errors": [],
        }
        for root in self.config.scan_paths:
            scan_result = self.database.scan_directory(root, progress_callback=progress_callback)
            if "error" in scan_result:
                results["errors"].append(scan_result["error"])
                continue
            results["cad_parts_found"] += scan_result.get("parts_found", 0)
            results["cad_parts_added"] += scan_result.get("parts_added", 0)
            results["cad_parts_updated"] += scan_result.get("parts_updated", 0)
            results["cad_parts_deleted"] += scan_result.get("parts_deleted", 0)
            results["inaccessible_dirs"] += scan_result.get("inaccessible_dirs", 0)
            results["prune_skipped"] = results["prune_skipped"] or scan_result.get("prune_skipped", False)

        return results

    def scan_all(self, progress_callback=None) -> dict[str, Any]:
        results = self.scan_cad_roots(progress_callback=progress_callback)

        doc_result = self.update_document_links(progress_callback=progress_callback)
        results["doc_parts_scanned"] = doc_result["scanned"]
        results["doc_parts_updated"] = doc_result["updated"]
        results["errors"].extend(doc_result["errors"])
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

    def update_document_links(self, progress_callback=None) -> dict[str, Any]:
        start = dt.datetime.now()
        parts = self.database.search_parts(limit=-1)
        document_types = DOCUMENT_TYPES
        packaging_map = self._build_packaging_map(parts, progress_callback) if self.config.packaging_instructions_path else {}
        ipn_prefixes = {
            match.group(1)
            for part in parts
            if (match := re.match(r"(\d{5})", part.get("ipn", "") or ""))
        }
        ipn_map = self._build_ipn_setup_map(ipn_prefixes, progress_callback)
        updated = 0
        errors: list[str] = []

        for index, part in enumerate(parts, start=1):
            try:
                updates = self._document_updates(
                    part,
                    document_types,
                    packaging_map=packaging_map,
                    ipn_setup_map=ipn_map,
                )

                if updates and self.database.update_part(part["id"], updates):
                    updated += 1

                if progress_callback:
                    progress_callback(
                        {
                            "phase": "Updating document index",
                            "current": index,
                            "total": len(parts),
                            "updated": updated,
                        }
                    )
            except Exception as exc:
                logging.exception("Document link update failed for part %s", part.get("id"))
                errors.append(str(exc))

        return {
            "scanned": len(parts),
            "updated": updated,
            "duration": (dt.datetime.now() - start).total_seconds(),
            "errors": errors,
        }

    def _document_updates(
        self,
        part: dict[str, Any],
        document_types: set[str],
        packaging_map: dict[int, dict[str, dict[str, str]]] | None = None,
        ipn_setup_map: dict[str, dict[str, str | None]] | None = None,
        should_cancel: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        updates: dict[str, Any] = {}

        if "packaging" in document_types and self.config.packaging_instructions_path:
            raise_if_cancelled(should_cancel)
            pi_files = {}
            if packaging_map is not None:
                pi_files = packaging_map.get(int(part["id"]), {})
            elif self.config.packaging_instructions_path:
                pi_files = find_packaging_files(
                    part.get("ipn", ""),
                    self.config.packaging_instructions_path,
                    should_cancel=should_cancel,
                )
            pi_json = json.dumps(pi_files, sort_keys=True) if pi_files else None
            if pi_json != part.get("packaging_instruction"):
                updates["packaging_instruction"] = pi_json

        if "process" in document_types:
            raise_if_cancelled(should_cancel)
            proc_docs = find_process_documents(part.get("folder_path", ""), should_cancel=should_cancel)
            if proc_docs.get("pfmea") != part.get("pfmea_path"):
                updates["pfmea_path"] = proc_docs.get("pfmea")
            if proc_docs.get("flow") != part.get("flow_path"):
                updates["flow_path"] = proc_docs.get("flow")

        if "ipn_setup" in document_types and self.config.ipn_setup_folder_roots:
            raise_if_cancelled(should_cancel)
            base_ipn_match = re.match(r"(\d{5})", part.get("ipn", "") or "")
            ipn_doc: dict[str, str | None] = {"sheet": None, "folder": None}
            if base_ipn_match:
                if ipn_setup_map is not None:
                    ipn_doc = ipn_setup_map.get(base_ipn_match.group(1), ipn_doc)
                else:
                    ipn_doc = find_ipn_setup_documents(
                        part.get("ipn", ""),
                        self.config.ipn_setup_folder_roots,
                        should_cancel=should_cancel,
                    )
            if ipn_doc.get("sheet") != part.get("ipn_setup_sheet_path"):
                updates["ipn_setup_sheet_path"] = ipn_doc.get("sheet")
            if ipn_doc.get("folder") != part.get("ipn_setup_folder_path"):
                updates["ipn_setup_folder_path"] = ipn_doc.get("folder")

        return updates

    def _build_packaging_map(
        self,
        parts: list[dict[str, Any]],
        progress_callback=None,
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
        folders_seen = 0
        for item in iter_directories(root):
            folders_seen += 1
            if item.name in variant_to_parts and item.name not in found_by_variant:
                found_by_variant[item.name] = scan_packaging_folder(item.path)
            if progress_callback and folders_seen % 250 == 0:
                progress_callback(
                    {
                        "phase": "Scanning packaging folders",
                        "current": len(found_by_variant),
                        "total": len(variant_to_parts),
                        "updated": 0,
                    }
                )
            if len(found_by_variant) == len(variant_to_parts):
                break

        result: dict[int, dict[str, dict[str, str]]] = {}
        for part_id, variants in part_variants.items():
            found = {variant: found_by_variant[variant] for variant in variants if variant in found_by_variant}
            if found:
                result[part_id] = found
        return result

    def _build_ipn_setup_map(
        self,
        needed_prefixes: set[str] | None = None,
        progress_callback=None,
    ) -> dict[str, dict[str, str | None]]:
        exclusion_keywords = ["archive", "old", "draft"]
        all_candidates: dict[str, list[tuple[Path, str]]] = {}
        folders_seen = 0

        for root in self.config.ipn_setup_folder_roots:
            root_path = Path(root)
            if not root_path.is_dir():
                continue
            for item in iter_directories(root_path):
                folders_seen += 1
                if any(keyword in item.path.lower() for keyword in exclusion_keywords):
                    continue
                match = re.match(r"(\d{5})", item.name)
                if not match:
                    continue
                ipn_prefix = match.group(1)
                if needed_prefixes is not None and ipn_prefix not in needed_prefixes:
                    continue
                excel_files = self._excel_files_in_folder(item.path)
                if excel_files:
                    all_candidates.setdefault(ipn_prefix, []).extend((file, item.path) for file in excel_files)
                if progress_callback and folders_seen % 250 == 0:
                    progress_callback(
                        {
                            "phase": "Scanning IPN setup folders",
                            "current": len(all_candidates),
                            "total": len(needed_prefixes or all_candidates),
                            "updated": 0,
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
    def _excel_files_in_folder(folder_path: str) -> list[Path]:
        files: list[Path] = []
        try:
            with os.scandir(folder_path) as entries:
                for entry in entries:
                    if (
                        entry.is_file(follow_symlinks=False)
                        and not entry.name.startswith("~")
                        and entry.name.lower().endswith((".xls", ".xlsx", ".xlsm"))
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
