"""Fast, dependency-light dashboard historical sample loader.

Avoids importing pandas or openpyxl at FastAPI boot (eliminating ~4.8s startup stall).
Reads cached stdlib CSV / JSON samples in <20 ms; converts WELFake_Dataset.xlsx
once via stdlib zipfile + ElementTree XML streaming when no CSV cache exists.
"""

from __future__ import annotations

import csv
import io
import json
import logging
import os
import random
import threading
import time
import zipfile
from typing import Dict, List
from defusedxml import ElementTree as ET

logger = logging.getLogger(__name__)

_DATA_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "data"))
_CACHE_LOCK = threading.Lock()
_CACHE_DATA: List[Dict[str, str]] = []
_CACHE_AT: float = 0.0
_CACHE_ALL: List[Dict[str, str]] = []
_CACHE_ALL_AT: float = 0.0
_REFRESHING: bool = False
_SEED_USED: bool = False


def _reset_caches() -> None:
    global _CACHE_DATA, _CACHE_AT, _CACHE_ALL, _CACHE_ALL_AT, _REFRESHING, _SEED_USED
    with _CACHE_LOCK:
        _CACHE_DATA = []
        _CACHE_AT = 0.0
        _CACHE_ALL = []
        _CACHE_ALL_AT = 0.0
        _REFRESHING = False
        _SEED_USED = False


def _normalize_label(raw: object) -> str:
    text = str(raw or "").strip().lower()
    if text in {"1", "1.0", "true", "real"}:
        return "True"
    return "False"


def _col_letters_to_index(cell_ref: str) -> int:
    idx = 0
    for ch in cell_ref:
        if "A" <= ch <= "Z":
            idx = idx * 26 + (ord(ch) - ord("A") + 1)
        elif "a" <= ch <= "z":
            idx = idx * 26 + (ord(ch) - ord("a") + 1)
        else:
            break
    return idx - 1


def _read_xlsx_stdlib(xlsx_path: str, max_rows: int = 5000) -> List[Dict[str, str]]:
    """Stream-parse an .xlsx worksheet using only Python stdlib zipfile + XML."""
    rows_out: List[Dict[str, str]] = []
    seen: set[str] = set()
    with zipfile.ZipFile(xlsx_path, "r") as zf:
        shared_strings: List[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            with zf.open("xl/sharedStrings.xml") as ss_file:
                for event, elem in ET.iterparse(ss_file, events=("end",)):
                    if elem.tag.endswith("}si") or elem.tag == "si":
                        parts = [
                            t.text or ""
                            for t in elem.iter()
                            if t.tag.endswith("}t") or t.tag == "t"
                        ]
                        shared_strings.append("".join(parts))
                        elem.clear()

        sheet_name = next(
            (n for n in zf.namelist() if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")),
            None,
        )
        if not sheet_name:
            return rows_out

        title_col: int | None = None
        label_col: int | None = None
        header_parsed = False

        with zf.open(sheet_name) as sf:
            for event, elem in ET.iterparse(sf, events=("end",)):
                if not (elem.tag.endswith("}row") or elem.tag == "row"):
                    continue
                cells: Dict[int, str] = {}
                for c_el in elem:
                    if not (c_el.tag.endswith("}c") or c_el.tag == "c"):
                        continue
                    ref = c_el.attrib.get("r", "")
                    col_idx = _col_letters_to_index(ref) if ref else len(cells)
                    c_type = c_el.attrib.get("t", "")
                    val_text = ""
                    if c_type == "inlineStr":
                        val_text = "".join(
                            t.text or ""
                            for t in c_el.iter()
                            if t.tag.endswith("}t") or t.tag == "t"
                        )
                    else:
                        v_el = next((ch for ch in c_el if ch.tag.endswith("}v") or ch.tag == "v"), None)
                        if v_el is not None and v_el.text is not None:
                            if c_type == "s":
                                try:
                                    val_text = shared_strings[int(v_el.text)]
                                except (ValueError, IndexError):
                                    val_text = ""
                            else:
                                val_text = v_el.text
                    cells[col_idx] = val_text

                elem.clear()
                if not header_parsed:
                    header_parsed = True
                    for idx, name in cells.items():
                        low = name.strip().lower()
                        if low in {"title", "claim"}:
                            title_col = idx
                        elif low == "label":
                            label_col = idx
                    continue

                if title_col is None:
                    break
                claim = (cells.get(title_col) or "").strip()
                if not claim or claim in seen:
                    continue
                seen.add(claim)
                label_raw = cells.get(label_col, "0") if label_col is not None else "0"
                rows_out.append({"claim": claim, "label": _normalize_label(label_raw)})
                if len(rows_out) >= max_rows:
                    break

    return rows_out


def _read_csv_stream(file_obj, max_rows: int = 5000) -> List[Dict[str, str]]:
    reader = csv.DictReader(file_obj)
    fieldnames = [f.strip().lower() for f in (reader.fieldnames or [])]
    title_key = next((orig for orig, low in zip(reader.fieldnames or [], fieldnames) if low in {"claim", "title"}), None)
    label_key = next((orig for orig, low in zip(reader.fieldnames or [], fieldnames) if low == "label"), None)
    if not title_key:
        return []

    scan_limit = int(os.getenv("DASHBOARD_SCAN_LIMIT", "20000"))
    reservoir: List[Dict[str, str]] = []
    seen: set[str] = set()
    total_seen = 0
    for row in reader:
        claim = (row.get(title_key) or "").strip()
        if not claim or claim in seen:
            continue
        seen.add(claim)
        total_seen += 1
        item = {"claim": claim, "label": _normalize_label(row.get(label_key, "0") if label_key else "0")}
        if len(reservoir) < max_rows:
            reservoir.append(item)
        else:
            j = random.randint(0, total_seen - 1)
            if j < max_rows:
                reservoir[j] = item
        if total_seen >= scan_limit:
            break
    return reservoir


def _read_csv_file(csv_path: str, max_rows: int = 5000) -> List[Dict[str, str]]:
    for enc in ("utf-8", "latin-1"):
        try:
            with open(csv_path, "r", encoding=enc, errors="replace", newline="") as f:
                return _read_csv_stream(f, max_rows=max_rows)
        except UnicodeDecodeError:
            continue
    return []


def _read_zip_csv(zip_path: str, max_rows: int = 5000) -> List[Dict[str, str]]:
    with zipfile.ZipFile(zip_path, "r") as zf:
        inner_csv = next((name for name in zf.namelist() if name.lower().endswith(".csv")), None)
        if not inner_csv:
            return []
        with zf.open(inner_csv) as raw:
            wrapper = io.TextIOWrapper(raw, encoding="utf-8", errors="replace", newline="")
            return _read_csv_stream(wrapper, max_rows=max_rows)


def _ensure_min_csv_cache(data_dir: str) -> str:
    min_csv = os.path.join(data_dir, "WELFake_Dataset.min.csv")
    xlsx_path = os.path.join(data_dir, "WELFake_Dataset.xlsx")
    try:
        if os.path.exists(min_csv):
            if not os.path.exists(xlsx_path) or os.path.getmtime(min_csv) >= os.path.getmtime(xlsx_path):
                return min_csv
        if os.path.exists(xlsx_path):
            rows = _read_xlsx_stdlib(xlsx_path, max_rows=5000)
            if rows:
                tmp_path = f"{min_csv}.tmp.{os.getpid()}"
                with open(tmp_path, "w", encoding="utf-8", newline="") as out:
                    writer = csv.DictWriter(out, fieldnames=["claim", "label"])
                    writer.writeheader()
                    writer.writerows(rows)
                os.replace(tmp_path, min_csv)
                return min_csv
    except Exception as e:
        logger.warning(f"[DashboardLoader] Failed building min CSV cache: {type(e).__name__}: {e}")
    return min_csv if os.path.exists(min_csv) else ""


def _load_dataset_pool(max_rows: int = 1000) -> List[Dict[str, str]]:
    data_dir = _DATA_DIR
    min_csv = _ensure_min_csv_cache(data_dir)
    if min_csv:
        return _read_csv_file(min_csv, max_rows=max_rows)

    csv_path = os.path.join(data_dir, "WELFake_Dataset.csv")
    if os.path.exists(csv_path):
        return _read_csv_file(csv_path, max_rows=max_rows)

    zip_path = os.path.join(data_dir, "WELFake_Dataset.zip")
    if os.path.exists(zip_path):
        return _read_zip_csv(zip_path, max_rows=max_rows)

    xlsx_path = os.path.join(data_dir, "WELFake_Dataset.xlsx")
    if os.path.exists(xlsx_path):
        return _read_xlsx_stdlib(xlsx_path, max_rows=max_rows)

    seed_path = os.path.join(data_dir, "dashboard_seed.json")
    if os.path.exists(seed_path):
        with open(seed_path, "r", encoding="utf-8") as f:
            seed = json.load(f)
            if isinstance(seed, list):
                return [
                    {"claim": str(item.get("claim", "")), "label": _normalize_label(item.get("label"))}
                    for item in seed
                    if isinstance(item, dict) and item.get("claim")
                ]
    return []


def load_random_dashboard_claims(n: int = 15) -> List[Dict[str, str]]:
    if n <= 0:
        return []
    pool = _load_dataset_pool(max_rows=max(n * 20, 500))
    if not pool:
        return []
    sample_n = min(n, len(pool))
    return random.sample(pool, sample_n)


def get_dashboard_claims_cached(n: int = 15, ttl_seconds: int = 60) -> List[Dict[str, str]]:
    global _CACHE_DATA, _CACHE_AT, _REFRESHING, _SEED_USED
    if n <= 0:
        return []
    now = time.time()
    with _CACHE_LOCK:
        if _CACHE_DATA and (now - _CACHE_AT) < ttl_seconds:
            return random.sample(_CACHE_DATA, min(n, len(_CACHE_DATA)))

    seed_path = os.path.join(_DATA_DIR, "dashboard_seed.json")
    if (not _SEED_USED) and os.path.exists(seed_path):
        try:
            with open(seed_path, "r", encoding="utf-8") as f:
                seed = json.load(f)
            if isinstance(seed, list) and seed:
                _SEED_USED = True
                if not _REFRESHING:
                    _REFRESHING = True
                    threading.Thread(target=_refresh_cache_sync, args=(n,), daemon=True).start()
                return random.sample(seed, min(n, len(seed)))
        except Exception as e:
            logger.warning(f"[DashboardLoader] Failed to read seed JSON: {e}")

    data = load_random_dashboard_claims(n=max(n, 50))
    with _CACHE_LOCK:
        _CACHE_DATA = data
        _CACHE_AT = now
    return random.sample(data, min(n, len(data))) if data else []


def _refresh_cache_sync(n: int = 15) -> None:
    global _CACHE_DATA, _CACHE_AT, _REFRESHING
    try:
        data = load_random_dashboard_claims(n=max(n, 50))
        with _CACHE_LOCK:
            _CACHE_DATA = data
            _CACHE_AT = time.time()
    except Exception as e:
        logger.warning(f"[DashboardLoader] Background refresh failed: {e}")
    finally:
        _REFRESHING = False


def get_dashboard_claims_rotating(n: int = 15, ttl_seconds: int = 300) -> List[Dict[str, str]]:
    """Return a random sample from a fast stdlib-cached dataset pool."""
    global _CACHE_ALL, _CACHE_ALL_AT
    if n <= 0:
        return []
    now = time.time()
    with _CACHE_LOCK:
        if _CACHE_ALL and (now - _CACHE_ALL_AT) < ttl_seconds:
            return random.sample(_CACHE_ALL, min(n, len(_CACHE_ALL)))

    try:
        pool = _load_dataset_pool(max_rows=max(n * 20, 500))
        with _CACHE_LOCK:
            _CACHE_ALL = pool
            _CACHE_ALL_AT = now
        return random.sample(pool, min(n, len(pool))) if pool else []
    except Exception as e:
        logger.warning(f"[DashboardLoader] Rotating cache refresh failed: {e}")
        return get_dashboard_claims_cached(n=n, ttl_seconds=ttl_seconds)
