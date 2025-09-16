# -*- coding: utf-8 -*-
from __future__ import annotations
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pandas as pd
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.append(str(ROOT))
from src.data_processing.html_parser_note import AuditReportParser

# 고정 경로(프로젝트 루트 기준)
DATA_DIR = ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
PROC_DIR = DATA_DIR / "processed"

# ------------------------
# 공용 유틸
# ------------------------
def _load_html_path(year: int) -> Path:
    p = RAW_DIR / f"감사보고서_{year}.html"
    if p.exists(): return p
    p = RAW_DIR / f"감사보고서_{year}.htm"
    if p.exists(): return p
    raise FileNotFoundError(f"RAW not found: {RAW_DIR}/감사보고서_{year}.html(.htm)")

def _sanitize_token(token: str) -> str:
    s = (token or "").strip()
    s = re.sub(r'\s+', '', s)
    s = s.replace('/', '_').replace('\\', '_').replace(':', '_')
    s = s.replace('*', '_').replace('?', '_').replace('"', '')
    s = s.replace('<', '_').replace('>', '_').replace('|', '_')
    s = re.sub(r'[()]+', '', s)  # (1) -> 1
    return s

def chain_key(chain: List[str]) -> str:
    """
    문자열 체인 그대로 받아 레벨도 같이 encode.
    예: ["12","가","(1)","1)"] → "L1-12__L2-가__L3-1__L4-1"
    """
    parts = []
    for idx, token in enumerate(chain, start=1):
        tok = _sanitize_token(token)
        parts.append(f"L{idx}-{tok}")
    return '__'.join(parts)

def table_tag_to_dfs(table_tag) -> List[pd.DataFrame]:
    try:
        dfs = pd.read_html(str(table_tag), flavor="lxml", header=0)
        if isinstance(dfs, list) and dfs: return dfs
        return []
    except Exception:
        try:
            dfs = pd.read_html(str(table_tag), flavor="lxml", header=None)
            return dfs if isinstance(dfs, list) else []
        except Exception:
            return []

def pick_best_df(dfs: List[pd.DataFrame]) -> pd.DataFrame | None:
    if not dfs: return None
    return max(dfs, key=lambda d: (d.shape[0] * d.shape[1], d.shape[0], d.shape[1]))

# ---------- 체인 맵 구축 (dst: notes.json) ----------
def build_chain_map(notes_json: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """notes.json 트리의 각 노드에 대해 체인 키 → 노드 객체 매핑."""
    mapping: Dict[str, Dict[str, Any]] = {}
    def dfs(node: Dict[str, Any], chain: List[str]):
        cur_chain = chain + [node.get("note_no")]
        key = chain_key(cur_chain)
        mapping[key] = node
        for child in node.get("subnotes", []) or []:
            dfs(child, cur_chain)
    for top in notes_json.get("notes", []):
        dfs(top, [])
    return mapping

# ---------- src(표 트리) 순회하여 CSV 저장 + 주입 ----------
def save_tables_and_update_json(year: int) -> Tuple[int, Path]:
    """
    year별:
      - data/raw/감사보고서_{year}.html(.htm) 읽기
      - html_parser.AuditReportParser.extract_tables()로 표 트리 추출
      - 각 표를 data/processed/tables/{year}/... 에 CSV 저장
      - data/processed/jsons/{year}/notes.json 에 tables 정보를 주입
    """
    html_path = _load_html_path(year)

    # 연도별 경로 계산 (여기서 year 값으로 계산!)
    jsons_dir = PROC_DIR / "jsons" / str(year)
    notes_json_path = jsons_dir / "notes.json"
    tables_dir = PROC_DIR / "tables" / str(year)

    assert notes_json_path.exists(), f"notes.json not found. Run extract_sections.py first: {notes_json_path}"

    parser = AuditReportParser()
    soup = parser.parse_html(html_path)
    tables_tree = parser.extract_tables(soup)

    # notes.json 로드 & 체인맵
    with notes_json_path.open("r", encoding="utf-8") as f:
        notes_json = json.load(f)
    chain_map = build_chain_map(notes_json)

    tables_dir.mkdir(parents=True, exist_ok=True)

    saved = 0

    def dfs_src(node: Dict[str, Any], chain: List[str]):
        nonlocal saved
        cur_chain = chain + [node.get("note_no")]
        key = chain_key(cur_chain)

        # CSV 저장
        table_items = node.get("tables", []) or []
        tables_for_this_node: List[Dict[str, Any]] = []

        for idx, t in enumerate(table_items, start=1):
            # ① 포맷 분기: dict({_el, currency, unit_label}) 또는 Tag 그대로
            if isinstance(t, dict):
                el = t.get("_el")
                cur = t.get("currency")
                unit = t.get("unit_label")
                if (not cur) and unit:
                    cur = "KRW"
            else:
                el = t
                cur = None
                unit = None

            if el is None:
                continue

            # ② CSV로 변환
            dfs = table_tag_to_dfs(el)
            df = pick_best_df(dfs)
            if df is None:
                continue

            csv_name = f"{key}__table_{idx:03}.csv"
            csv_path = tables_dir / csv_name
            df.to_csv(csv_path, index=False)

            # 프로젝트 내 processed 기준 상대경로 (예: "tables/2024/...")
            rel = str(csv_path.relative_to(PROC_DIR)).replace("\\", "/")

            # ③ notes.json에 들어갈 엔트리(경로 + 메타)
            tables_for_this_node.append({
                "path": rel,
                "currency": cur,      # 없으면 null
                "unit_label": unit    # 없으면 null
            })
            saved += 1

        # dst 노드 찾아 tables 주입(확장)
        dst = chain_map.get(key)
        if dst is not None and tables_for_this_node:
            dst.setdefault("tables", [])
            dst["tables"].extend(tables_for_this_node)

        # 하위 재귀
        for child in node.get("subnotes", []) or []:
            dfs_src(child, cur_chain)

    for top in tables_tree.get("notes", []):
        dfs_src(top, [])

    # notes.json 저장
    with notes_json_path.open("w", encoding="utf-8") as f:
        json.dump(notes_json, f, ensure_ascii=False, indent=2)

    return saved, notes_json_path

# -------------- CLI --------------
if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--year", type=int, required=True, help="예: 2024")
    args = ap.parse_args()

    n_saved, out_json = save_tables_and_update_json(args.year)
    print(f"[OK] Saved {n_saved} CSV(s)")
    print(f"[OK] Updated → {out_json}")