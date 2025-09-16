# -*- coding: utf-8 -*-
from __future__ import annotations
import json
from pathlib import Path
from typing import Dict, Any

from src.data_processing.html_parser_note import AuditReportParser

# 기본값 (인자 미지정 시 사용)
DEFAULT_YEAR = 2014

# 프로젝트 루트 기준 경로(고정)
ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
PROC_DIR = DATA_DIR / "processed"

def _ensure_tables_field(node: Dict[str, Any]) -> None:
    node.setdefault("tables", [])
    node.setdefault("subnotes", [])
    for child in node["subnotes"]:
        _ensure_tables_field(child)

def _augment_meta(meta: Dict[str, Any]) -> Dict[str, Any]:
    m = dict(meta) if meta else {}
    m["parser_version"] = "0.3.0"
    return m

def _load_html_path(year: int) -> Path:
    p = RAW_DIR / f"감사보고서_{year}.html"
    if p.exists(): return p
    p = RAW_DIR / f"감사보고서_{year}.htm"
    if p.exists(): return p
    raise FileNotFoundError(f"RAW not found: {RAW_DIR}/감사보고서_{year}.html(.htm)")

def save_notes_json(year: int = DEFAULT_YEAR) -> Path:
    """파싱 → JSON 구조 생성 → 파일 저장. 저장된 경로 반환."""
    html_path = _load_html_path(year)

    parser = AuditReportParser()
    soup = parser.parse_html(html_path)
    sections = parser.extract_sections(soup)

    meta = _augment_meta(sections.get("meta", {}))
    notes = sections.get("notes", [])
    for n in notes:
        _ensure_tables_field(n)

    jsons_dir = PROC_DIR / "jsons" / str(year)
    out_json = jsons_dir / "notes.json"
    jsons_dir.mkdir(parents=True, exist_ok=True)

    payload = {"meta": meta, "notes": notes}
    with out_json.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    return out_json

if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--year", type=int, default=DEFAULT_YEAR, help="예: 2024")
    args = ap.parse_args()

    out = save_notes_json(args.year)
    print(f"[processed] notes.json -> {out}")

