# meta_linker.py
import os, json
import pandas as pd
from collections import Counter
import re

# html_parser의 공통 유틸/상수 재사용
from src.data_processing.html_parser_report import (
    RAW_DIR, JSONS_ROOT, STRUCT_TABLES,
    list_html_files, read_euckr, get_soup, year_from_filename
)

# === 감사법인 자동 추출(띄어쓰기 견고) ===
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

# === 실행: sections.json → CSV 메타 생성 ===
files = list_html_files(RAW_DIR)
print(f"[INFO] HTML files found: {len(files)}")
if files[:5]:
    print(" samples:", [os.path.basename(p) for p in files[:5]])

done = 0
for path in files:
    year = year_from_filename(path)
    if not year:
        continue

    # JSON 경로
    json_path = os.path.join(JSONS_ROOT, str(year), "sections.json")
    if not os.path.exists(json_path):
        print(f" ! Skip {year}: sections.json not found at {json_path}")
        continue

    # sections.json 로드
    with open(json_path, "r", encoding="utf-8") as f:
        payload = json.load(f)

    sections = payload.get("sections", [])
    # sections_meta.csv 로우 구성 (연도 + 3자리 인덱스, JSON 경로는 연도별 sections.json)
    sections_meta_rows = []
    for i, sec in enumerate(sections, 1):
        section_numeric_id = int(f"{year}{i:03d}")
        section_name = sec.get("section_id", "")
        sections_meta_rows.append({
            "report_id": year,
            "section_id": section_numeric_id,
            "section_name": section_name,
            "json_path": json_path
        })

    # report_meta.csv (감사법인 포함)
    html = read_euckr(path)
    soup = get_soup(html)
    audit_firm = extract_audit_firm_from_soup(soup)
    report_meta_row = {
        "report_id": year,
        "source_path": path,
        "audit_firm": audit_firm
    }

    # 연도별 폴더에 쓰기
    year_struct_dir = os.path.join(STRUCT_TABLES, str(year))
    os.makedirs(year_struct_dir, exist_ok=True)

    pd.DataFrame([report_meta_row]).to_csv(
        os.path.join(year_struct_dir, "report_meta.csv"),
        index=False, encoding="utf-8-sig"
    )
    pd.DataFrame(sections_meta_rows).to_csv(
        os.path.join(year_struct_dir, "sections_meta.csv"),
        index=False, encoding="utf-8-sig"
    )

    done += 1
    print(f" - {year}: CSV written → {year_struct_dir}")

print(f"[DONE] Wrote {done} report(s) → CSV root: {STRUCT_TABLES}")
