#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Main orchestrator to run HTML parsing and downstream extraction/schema steps sequentially without modifying original modules.
Steps:
 1) HTML parsing - financial (saves financial.json)
 2) Note extraction - sections.json (notes) and table CSV injection into notes.json
 3) Report extraction - sections.json
 4) Financial tables extraction - CSV from financial.json
 5) Note meta linking - note_meta.csv
 6) Report meta linking - report_meta.csv, sections_meta.csv
 7) Financial meta linking - financial.csv, financial_concepts.csv, financial_facts.csv, financial_fact_notes.csv
"""

import sys
import traceback
from pathlib import Path

# Add project root to sys.path so absolute-style imports work when executed directly
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DATA_DIR = ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
PROC_DIR = DATA_DIR / "processed"
STRUCT_DIR = DATA_DIR / "structured"


def _ensure_meta_linker_note_stub() -> None:
    """Inject a minimal stub to break circular imports without touching originals."""
    try:
        import types
        if 'src.data_processing.meta_linker_note' not in sys.modules:
            m = types.ModuleType('src.data_processing.meta_linker_note')
            def save_structured_outputs(*args, **kwargs):
                return None
            m.save_structured_outputs = save_structured_outputs
            sys.modules['src.data_processing.meta_linker_note'] = m
    except Exception:
        # Best-effort; proceed regardless
        pass


def run_financial_parser() -> None:
    try:
        from src.data_processing.html_parser_financial import HTMLParser as FinancialHTMLParser
        print("[financial] Starting HTML parsing...")
        parser = FinancialHTMLParser(raw_data_dir=str(RAW_DIR))
        results = parser.process_all_files()
        n_years = len(results) if isinstance(results, dict) else 0
        print(f"[financial] Done. Years: {n_years}")
    except Exception as e:
        print("[financial] Error:", e)
        traceback.print_exc()


def run_note_sections_extraction() -> None:
    try:
        _ensure_meta_linker_note_stub()
        # Use extract_sections_note.save_notes_json for all years detected in RAW_DIR
        from src.data_processing.extract_sections_note import save_notes_json
        print("[note] Extracting sections to notes.json...")
        years = sorted({int(p.stem.split('_')[-1]) for p in RAW_DIR.iterdir() if p.suffix.lower() in (".htm", ".html") and p.stem.split('_')[-1].isdigit()})
        done = 0
        for y in years:
            try:
                out = save_notes_json(y)
                print(f"[note] {y}: notes.json -> {out}")
                done += 1
            except Exception:
                traceback.print_exc()
                continue
        print(f"[note] Done. Years processed: {done}")
    except ModuleNotFoundError:
        print("[note] Skipped sections: module not found.")
    except Exception as e:
        print("[note] Error (sections):", e)
        traceback.print_exc()


def run_note_tables_injection() -> None:
    try:
        _ensure_meta_linker_note_stub()
        # Use extract_tables_note.save_tables_and_update_json per year
        from src.data_processing.extract_tables_note import save_tables_and_update_json
        print("[note] Extracting tables and updating notes.json...")
        years = sorted({d.name for d in (PROC_DIR / "jsons").iterdir() if d.is_dir() and d.name.isdigit()}) if (PROC_DIR / "jsons").exists() else []
        total_saved = 0
        for y in years:
            try:
                n_saved, out_json = save_tables_and_update_json(int(y))
                print(f"[note] {y}: saved {n_saved} CSV(s), updated -> {out_json}")
                total_saved += int(n_saved)
            except AssertionError as ae:
                print(f"[note] {y}: skipped (notes.json missing): {ae}")
            except Exception:
                traceback.print_exc()
                continue
        print(f"[note] Done. Total CSV saved: {total_saved}")
    except ModuleNotFoundError:
        print("[note] Skipped tables: module not found.")
    except Exception as e:
        print("[note] Error (tables):", e)
        traceback.print_exc()


def run_report_sections_extraction() -> None:
    try:
        # extract_sections_report runs on import; wrap logic to call as a function-like behavior is not exposed.
        print("[report] Extracting report sections to sections.json...")
        # Re-implement tiny driver using its utilities
        from src.data_processing.html_parser_report import (
            RAW_DIR as R_RAW, JSONS_ROOT, list_html_files, read_euckr, get_soup, year_from_filename
        )
        import os, json
        from bs4.element import Tag, NavigableString  # type: ignore
        import re

        def get_section_level(tag):
            for c in (tag.get("class") or []):
                m = re.match(r"(?i)section-(\d+)$", str(c).strip())
                if m:
                    return int(m.group(1))
            return None

        def is_header(tag):
            if tag.name not in ("h2", "h3"):
                return False
            lvl = get_section_level(tag)
            return lvl in (1, 2)

        def has_section_class(node) -> bool:
            if not hasattr(node, 'get'):
                return False
            classes = node.get("class") or []
            return any(isinstance(c, str) and re.match(r"(?i)^section-\d+$", c.strip()) for c in classes)

        def is_headerish(node) -> bool:
            """헤더처럼 보이는가? (h1~h6 또는 class=SECTION-*)  ※ Tag 타입에서만 판단"""
            from bs4 import Tag
            return isinstance(node, Tag) and (
                node.name in ("h1","h2","h3","h4","h5","h6") or has_section_class(node)
            )

        def collect_section_text(start_tag):
            curr_lvl = get_section_level(start_tag) or 9
            parts = []
            for sib in start_tag.next_siblings:
                if getattr(sib, 'name', None) in ("h2", "h3") and is_header(sib):
                    nxt_lvl = get_section_level(sib) or 9
                    if nxt_lvl <= curr_lvl:
                        break
                # 첫 번째 sibling이 SECTION- 클래스를 가진 <p>라면 내용으로 포함 (제목과 내용이 같은 <p>에 있음)
                if not parts and is_headerish(sib) and sib is not start_tag:
                    # <p class="SECTION-X">인 경우는 내용으로 포함
                    if getattr(sib, 'name', None) == 'p' and has_section_class(sib):
                        pass  # 계속 처리
                    else:
                        break
                if getattr(sib, 'name', None):
                    if sib.name == "table" or (getattr(sib, 'find_parent', lambda *_: None)("table") is not None):
                        continue
                    if sib.name in ("script", "style", "noscript"):
                        continue
                    for t in getattr(sib, 'find_all', lambda *_: [])("table"):
                        t.decompose()
                    txt = sib.get_text("\n", strip=False)
                    if txt and txt.strip():
                        parts.append(txt)
                    continue
                if isinstance(sib, NavigableString):
                    parent = sib.parent if hasattr(sib, "parent") else None
                    if getattr(parent, 'name', None) in ("script","style","noscript"):
                        continue
                    if getattr(parent, 'name', None) == "table" or (getattr(parent, 'find_parent', lambda *_: None)("table") is not None):
                        continue
                    s = str(sib)
                    if s.strip():
                        parts.append(s)
            return "\n".join(p.strip() for p in parts if p and p.strip())

        files = list_html_files(R_RAW)
        done = 0
        for path in files:
            year = year_from_filename(path)
            if not year:
                continue
            html = read_euckr(path)
            soup = get_soup(html)
            headers = [t for t in soup.find_all(["h2", "h3"]) if is_header(t)]
            sections_json = []
            for h in headers:
                # H2/H3 태그는 비어있으므로, 다음 sibling <p> 태그에서 제목 추출
                next_p = None
                for sib in h.next_siblings:
                    if hasattr(sib, 'name') and sib.name == 'p':
                        next_p = sib
                        break
                
                if next_p:
                    # <p> 태그에서 제목 추출 (첫 번째 줄이나 특정 패턴)
                    p_text = next_p.get_text(" ", strip=True)
                    # 제목은 첫 번째 문장이나 줄로 추정
                    section_name = p_text.split('.')[0].split('\n')[0].strip()
                    if len(section_name) > 100:  # 너무 길면 첫 50자만
                        section_name = section_name[:50] + "..."
                else:
                    section_name = f"Section {headers.index(h) + 1}"
                
                content = collect_section_text(h)
                sections_json.append({"section_id": section_name, "content": content})
            year_json_dir = Path(JSONS_ROOT) / str(year)
            year_json_dir.mkdir(parents=True, exist_ok=True)
            json_out = year_json_dir / "sections.json"
            with open(json_out, "w", encoding="utf-8") as f:
                json.dump({"report_id": year, "sections": sections_json}, f, ensure_ascii=False, indent=2)
            done += 1
            print(f"[report] {year}: sections.json -> {json_out}")
        print(f"[report] Done. Reports processed: {done}")
    except ModuleNotFoundError:
        print("[report] Skipped sections: module not found.")
    except Exception as e:
        print("[report] Error (sections):", e)
        traceback.print_exc()


def run_financial_tables_extractor() -> None:
    try:
        from src.data_processing.table_extractor_financial import TableExtractor
        import json
        print("[financial] Extracting tables to CSV...")
        extractor = TableExtractor(processed_dir=str(PROC_DIR))
        years = sorted({d.name for d in (PROC_DIR / "jsons").iterdir() if d.is_dir() and d.name.isdigit()}) if (PROC_DIR / "jsons").exists() else []
        total_saved = 0
        for y in years:
            json_file = PROC_DIR / "jsons" / y / "financial.json"
            if not json_file.exists():
                continue
            try:
                with open(json_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                content = data.get("content", {}) if isinstance(data, dict) else {}
                statements = (
                    content.get("financial_statements")
                    or data.get("financial_statements")
                    or {}
                )
                if not isinstance(statements, dict) or not statements:
                    print(f"[financial] {y}: no statements found in financial.json")
                    continue
                for statement_type, statement_data in statements.items():
                    table_data = statement_data.get("table_data", []) if isinstance(statement_data, dict) else []
                    df = extractor.process_table_data_to_dataframe(table_data, int(y))
                    if df is not None and not df.empty:
                        extractor.save_table_to_csv(df, y, statement_type)
                        total_saved += 1
                    else:
                        print(f"[financial] {y}: skipped empty {statement_type}")
            except Exception:
                traceback.print_exc()
                continue
        print(f"[financial] Tables extraction done. CSV files saved: {total_saved}")
    except ModuleNotFoundError:
        print("[financial] Skipped tables extractor: module not found.")
    except Exception as e:
        print("[financial] Error (tables extractor):", e)
        traceback.print_exc()


def run_note_meta_linker() -> None:
    def _generate_note_meta_fallback() -> None:
        try:
            import csv, re, json, os
            years = sorted({d.name for d in (PROC_DIR / "jsons").iterdir() if d.is_dir() and d.name.isdigit()}) if (PROC_DIR / "jsons").exists() else []
            for y in years:
                notes_json_path = PROC_DIR / "jsons" / y / "notes.json"
                if not notes_json_path.exists():
                    continue
                with notes_json_path.open("r", encoding="utf-8") as f:
                    notes_json = json.load(f)
                rows = []
                note_id = 1
                repo_root = ROOT
                def to_repo_relative(p: Path) -> str:
                    try:
                        rel = p.relative_to(repo_root)
                    except Exception:
                        rel = p
                    return str(rel).replace("\\", "/")
                def extract_note_table_id_from_path(path_str: str):
                    m = re.search(r'(?:^|[\\/])L1-(\d+)(?:\D|$)', path_str)
                    return int(m.group(1)) if m else None
                def dfs(node: dict):
                    nonlocal note_id
                    tables = node.get("tables", []) or []
                    for t in tables:
                        if isinstance(t, dict):
                            rel_proc = t.get("path")
                            cur = t.get("currency") or ""
                            unit = t.get("unit_label") or ""
                            if (not cur) and unit:
                                cur = "KRW"
                        else:
                            rel_proc = t
                            cur, unit = "", ""
                        if not rel_proc:
                            continue
                        abs_csv = (PROC_DIR / rel_proc).resolve()
                        table_repo_rel = to_repo_relative(abs_csv)
                        rows.append({
                            "report_id": int(y),
                            "note_id": note_id,
                            "note_table_id": extract_note_table_id_from_path(table_repo_rel),
                            "json_path": to_repo_relative(notes_json_path),
                            "table_path": table_repo_rel,
                            "currency": cur,
                            "unit_label": unit,
                        })
                        note_id += 1
                    for child in node.get("subnotes", []) or []:
                        dfs(child)
                for top in notes_json.get("notes", []) or []:
                    dfs(top)
                year_dir = STRUCT_DIR / "tables" / y
                year_dir.mkdir(parents=True, exist_ok=True)
                out_csv = year_dir / "note_meta.csv"
                with out_csv.open("w", encoding="utf-8", newline="") as f:
                    w = csv.DictWriter(f, fieldnames=["report_id","note_id","note_table_id","json_path","table_path","currency","unit_label"])
                    w.writeheader()
                    w.writerows(rows)
                print(f"[note] {y}: note_meta.csv -> {out_csv}")
        except Exception:
            traceback.print_exc()

    try:
        from src.data_processing.meta_linker import save_structured_outputs  # type: ignore
        print("[note] Generating note_meta.csv...")
        years = sorted({d.name for d in (PROC_DIR / "jsons").iterdir() if d.is_dir() and d.name.isdigit()}) if (PROC_DIR / "jsons").exists() else []
        if not years:
            print("[note] No years found for notes.json. Skipping.")
            return
        used_fallback = False
        for y in years:
            try:
                out = save_structured_outputs(year=int(y), structured_base_dir=STRUCT_DIR, notes_json_path=PROC_DIR / "jsons" / y / "notes.json")
                print(f"[note] {y}: note_meta.csv -> {out}")
            except Exception:
                used_fallback = True
                break
        if used_fallback:
            print("[note] Falling back to built-in note_meta generator...")
            _generate_note_meta_fallback()
        else:
            print("[note] Note meta linking done.")
    except ModuleNotFoundError:
        print("[note] Module not found, using built-in note_meta generator...")
        _generate_note_meta_fallback()
    except Exception as e:
        print("[note] Error (meta linker), using built-in generator:", e)
        traceback.print_exc()
        _generate_note_meta_fallback()


def run_report_meta_linker() -> None:
    try:
        # meta_linker_report executes top-level; replicate minimal behavior here using its module functions
        print("[report] Generating report_meta.csv and sections_meta.csv...")
        from src.data_processing.html_parser_report import (
            RAW_DIR as R_RAW, JSONS_ROOT, STRUCT_TABLES, list_html_files, read_euckr, get_soup, year_from_filename
        )
        import os
        import pandas as pd
        import json
        import re
        from collections import Counter

        def extract_audit_firm_from_soup(soup):
            candidates = []
            for p in soup.find_all("p"):
                raw = p.get_text(" ", strip=True)
                if not re.search(r"회\s*계\s*법\s*인", raw):
                    continue
                norm = re.sub(r"\s+", "", raw)
                for m in re.finditer(r"([가-힣]{2,10})회계법인(?:유한|\(유\))?", norm):
                    base = m.group(1) + "회계법인"
                    candidates.append(base)
            if not candidates:
                return None
            counts = Counter(candidates)
            order, seen = [], set()
            for c in candidates:
                if c not in seen:
                    seen.add(c); order.append(c)
            return sorted(order, key=lambda x: (-counts[x], order.index(x)))[0]

        files = list_html_files(R_RAW)
        done = 0
        for path in files:
            year = year_from_filename(path)
            if not year:
                continue
            json_path = Path(JSONS_ROOT) / str(year) / "sections.json"
            if not json_path.exists():
                print(f"[report] {year}: skip, sections.json not found")
                continue
            with open(json_path, "r", encoding="utf-8") as f:
                payload = json.load(f)
            sections = payload.get("sections", [])
            sections_meta_rows = []
            for i, sec in enumerate(sections, 1):
                section_numeric_id = int(f"{year}{i:03d}")
                section_name = sec.get("section_id", "")
                sections_meta_rows.append({
                    "report_id": year,
                    "section_id": section_numeric_id,
                    "section_name": section_name,
                    "json_path": str(json_path)
                })
            html = read_euckr(path)
            soup = get_soup(html)
            audit_firm = extract_audit_firm_from_soup(soup)
            report_meta_row = {"report_id": year, "source_path": path, "audit_firm": audit_firm}
            year_struct_dir = Path(STRUCT_TABLES) / str(year)
            year_struct_dir.mkdir(parents=True, exist_ok=True)
            import pandas as pd
            pd.DataFrame([report_meta_row]).to_csv(year_struct_dir / "report_meta.csv", index=False, encoding="utf-8-sig")
            pd.DataFrame(sections_meta_rows).to_csv(year_struct_dir / "sections_meta.csv", index=False, encoding="utf-8-sig")
            print(f"[report] {year}: report_meta.csv, sections_meta.csv -> {year_struct_dir}")
            done += 1
        print(f"[report] Done. Reports processed: {done}")
    except ModuleNotFoundError:
        print("[report] Skipped meta linker: module not found.")
    except Exception as e:
        print("[report] Error (meta linker):", e)
        traceback.print_exc()


def run_financial_meta_linker() -> None:
    try:
        from src.data_processing.meta_linker_financial import MetaLinker
        print("[financial] Generating financial schema CSVs...")
        linker = MetaLinker(processed_dir=str(PROC_DIR), structured_dir=str(STRUCT_DIR))
        # Process all detected years under processed/tables
        years = sorted({d.name for d in (PROC_DIR / "tables").iterdir() if d.is_dir() and d.name.isdigit()}) if (PROC_DIR / "tables").exists() else []
        if not years:
            print("[financial] No tables found under processed/tables. Skipping.")
            return
        results = linker.process_all_years(years)
        print(f"[financial] Financial meta linking done. Years: {len(results)}")
    except ModuleNotFoundError:
        print("[financial] Skipped financial meta linker: module not found.")
    except Exception as e:
        print("[financial] Error (meta linker):", e)
        traceback.print_exc()


def main() -> None:
    print("=== Orchestrator ===")
    # 1) Financial HTML parse → financial.json
    run_financial_parser()
    # 2) Note sections → notes.json
    run_note_sections_extraction()
    # 3) Note tables → CSV and inject into notes.json
    run_note_tables_injection()
    # 4) Report sections → sections.json
    run_report_sections_extraction()
    # 5) Financial tables → CSV from financial.json
    run_financial_tables_extractor()
    # 6) Note meta → note_meta.csv
    run_note_meta_linker()
    # 7) Report meta → report_meta.csv, sections_meta.csv
    run_report_meta_linker()
    # 8) Financial meta → financial schema CSVs
    run_financial_meta_linker()
    print("=== All steps finished ===")


if __name__ == "__main__":
    main()
