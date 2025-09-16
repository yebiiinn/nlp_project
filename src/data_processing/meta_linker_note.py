# src/data_processing/meta_linker.py
from __future__ import annotations
from pathlib import Path
from typing import Dict, Any, List
import csv, re, json
from collections import Counter
from src.data_processing.html_parser_note import (
    RAW_DIR, JSONS_ROOT, STRUCT_TABLES,
    list_html_files, read_euckr, get_soup, year_from_filename
)

# === 본문, 보고서 스키마 ===
def extract_audit_firm_from_soup(soup):
    """
    - 모든 <p>에서 '회계법인'(공백 허용) 포함 줄만 후보
    - 공백 제거 후 '([가-힣]{2,10})회계법인(유한/ (유) 등)' 패턴 전부 수집
    - 가장 많이 등장한 후보 선택(동률이면 먼저 등장한 것)
    """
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


# === 주석 스키마 ===
def save_structured_outputs(
    *,
    year: int,
    structured_base_dir: Path,                # data/structured
    notes_json_path: Path,                    # data/processed/jsons/<year>/notes.json
) -> Path:
    year = int(year)

    # ── 경로 유틸(Repo 상대경로)
    # structured_base_dir = data/structured → parent = data → parent = repo root
    repo_root = structured_base_dir.parent.parent
    def to_repo_relative(p: Path) -> str:
        try:
            rel = p.relative_to(repo_root)
        except ValueError:
            rel = p
        return str(rel).replace("\\", "/")

    # processed 루트 (notes.json은 data/processed/jsons/<year>/notes.json)
    processed_root = notes_json_path.parents[2]  # → data/processed

    # notes.json 로드
    with notes_json_path.open("r", encoding="utf-8") as f:
        notes_json = json.load(f)

    # notes 트리를 돌며 표 목록 모으기
    rows: List[Dict[str, Any]] = []
    json_rel = to_repo_relative(notes_json_path)
    note_id = 1

    def extract_note_table_id_from_path(path_str: str) -> int | None:
        """
        예: 'data/processed/tables/2014/L1-2__L2-2.11__table_001.csv' -> 2
        - 경로 어딘가에 'L1-<숫자>' 패턴이 있으면 그 숫자를 반환
        - 없으면 None
        """
        m = re.search(r'(?:^|[\\/])L1-(\d+)(?:\D|$)', path_str)
        return int(m.group(1)) if m else None


    def dfs(node: Dict[str, Any]):
        nonlocal note_id
        tables = node.get("tables", []) or []
        for t in tables:
            if isinstance(t, dict):
                rel_proc = t.get("path")           # 예: "tables/2014/..."
                cur = t.get("currency") or ""
                unit = t.get("unit_label") or ""
                if (not cur) and unit:
                    cur = "KRW"
            else:
                # 구 포맷(문자열 경로만)
                rel_proc = t
                cur, unit = "", ""

            if not rel_proc:
                continue

            # notes.json에는 processed 루트 기준 경로가 들어있으므로 절대/Repo상대 변환
            abs_csv = (processed_root / rel_proc).resolve()
            table_repo_rel = to_repo_relative(abs_csv)

            rows.append({
                "report_id": year,
                "note_id": note_id,
                "note_table_id": extract_note_table_id_from_path(table_repo_rel),
                "json_path": json_rel,
                "table_path": table_repo_rel,
                "currency": cur,
                "unit_label": unit,
            })
            note_id += 1

        for child in node.get("subnotes", []) or []:
            dfs(child)

    for top in notes_json.get("notes", []) or []:
        dfs(top)

    # 출력 경로 준비 & 저장
    year_dir = structured_base_dir / str(year)
    year_dir.mkdir(parents=True, exist_ok=True)
    meta_csv = year_dir / "note_meta.csv"

    with meta_csv.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(
            f,
            fieldnames=["report_id", "note_id", "note_table_id", "json_path", "table_path", "currency", "unit_label"]
        )
        w.writeheader()
        w.writerows(rows)

    return meta_csv

# --- add to bottom of src/data_processing/meta_linker.py ---
if __name__ == "__main__":
    import argparse
    from pathlib import Path

    parser = argparse.ArgumentParser()
    parser.add_argument("--year", type=int, required=True)
    args = parser.parse_args()

    ROOT = Path(__file__).resolve().parents[2]
    DATA = ROOT / "data"
    structured_base_dir = DATA / "structured"
    processed = DATA / "processed"
    processed_tables_dir = processed / "tables" / str(args.year)
    notes_json_path = processed / "jsons" / str(args.year) / "notes.json"

    out = save_structured_outputs(
        year=args.year,
        structured_base_dir=structured_base_dir,
        notes_json_path=notes_json_path,
    )
    print(f"[structured] note_meta.csv -> {out}")

