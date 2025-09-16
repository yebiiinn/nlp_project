# extract_sections.py
import os, json, re
from bs4.element import Tag, NavigableString

# html_parser의 공통 유틸/상수 재사용
from src.data_processing.html_parser_report import (
    RAW_DIR, JSONS_ROOT,
    list_html_files, read_euckr, get_soup, year_from_filename
)

# === 섹션 인식: h2/h3 + class="SECTION-1|2" ===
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
    if not isinstance(node, Tag):
        return False
    classes = node.get("class") or []
    return any(isinstance(c, str) and re.match(r"(?i)^section-\d+$", c.strip()) for c in classes)

def is_headerish(node) -> bool:
    """헤더처럼 보이는가? (h1~h6 또는 class=SECTION-*)  ※ Tag 타입에서만 판단"""
    return isinstance(node, Tag) and (
        node.name in ("h1","h2","h3","h4","h5","h6") or has_section_class(node)
    )

def collect_section_text(start_tag):
    """
    start_tag 이후 ~ 다음 (동레벨 이상) 섹션 전까지의 텍스트 수집
    - <table> 및 그 내부 텍스트는 전부 제외
    - 텍스트가 아직 비어 있을 때 헤더스러운 요소(h1~h6 / class=SECTION-*)를 만나면 즉시 중단
      → 재무제표처럼 표만 있는 섹션은 content=""로 유지되고, 다음 섹션 텍스트가 섞이지 않음
    """
    curr_lvl = get_section_level(start_tag) or 9
    parts = []

    for sib in start_tag.next_siblings:
        # --- 섹션 경계: 다음 h2/h3 & SECTION-1/2, level <= 현재 ---
        if isinstance(sib, Tag) and sib.name in ("h2", "h3") and is_header(sib):
            nxt_lvl = get_section_level(sib) or 9
            if nxt_lvl <= curr_lvl:
                break

        # --- 보호 경계: 아직 아무 텍스트도 없는데 헤더스러운 요소가 나오면 중단 ---
        if not parts and is_headerish(sib) and sib is not start_tag:
            break

        # --- 표는 완전히 제외 ---
        if isinstance(sib, Tag):
            if sib.name == "table" or sib.find_parent("table") is not None:
                continue
            if sib.name in ("script", "style", "noscript"):
                continue
            # sib 내부에 있는 표들도 제거
            for t in sib.find_all("table"):
                t.decompose()
            # 텍스트 추출 (개행 보존)
            txt = sib.get_text("\n", strip=False)
            if txt and txt.strip():
                parts.append(txt)
            continue

        # --- 문자열 노드 처리 ---
        if isinstance(sib, NavigableString):
            parent = sib.parent if hasattr(sib, "parent") else None
            if isinstance(parent, Tag):
                if parent.name in ("script","style","noscript"):
                    continue
                if parent.name == "table" or parent.find_parent("table") is not None:
                    continue
            s = str(sib)
            if s.strip():
                parts.append(s)

    return "\n".join(p.strip() for p in parts if p and p.strip())

# === 실행: 모든 HTML → sections.json 생성 ===
files = list_html_files(RAW_DIR)
print(f"[INFO] HTML files found: {len(files)}")
if files[:5]:
    print(" samples:", [os.path.basename(p) for p in files[:5]])

done = 0
for path in files:
    year = year_from_filename(path)
    if not year:
        continue

    html = read_euckr(path)
    soup = get_soup(html)

    # 섹션 헤더(h2/h3 & SECTION-1/2)
    headers = [t for t in soup.find_all(["h2", "h3"]) if is_header(t)]

    sections_json = []
    for h in headers:
        # 섹션 이름(한글)
        name_raw = h.get_text(" ", strip=True)
        section_name = " ".join(name_raw.split())
        # 섹션 본문 텍스트
        content = collect_section_text(h)
        sections_json.append({
            "section_id": section_name,   # JSON에는 한글 섹션 이름을 그대로 사용
            "content": content
        })

    # 연도별 JSON 저장
    year_json_dir = os.path.join(JSONS_ROOT, str(year))
    os.makedirs(year_json_dir, exist_ok=True)
    json_out = os.path.join(year_json_dir, "sections.json")
    json_payload = {"report_id": year, "sections": sections_json}

    with open(json_out, "w", encoding="utf-8") as f:
        json.dump(json_payload, f, ensure_ascii=False, indent=2)

    done += 1
    print(f" - {year}: sections.json written → {json_out}")

print(f"[DONE] Wrote {done} report(s) → JSON root: {JSONS_ROOT}")
