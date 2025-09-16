# html_parser.py
import os, re, unicodedata
from bs4 import BeautifulSoup

# === 경로 설정 (공유 상수) ===
RAW_DIR        = "./data/raw"                 # 입력: HTML
JSONS_ROOT     = "./data/processed/jsons"     # 출력: 본문 JSON (extract_sections가 사용)
STRUCT_TABLES  = "./data/structured/tables"   # 출력: 메타 CSV (meta_linker가 사용)
os.makedirs(JSONS_ROOT, exist_ok=True)
os.makedirs(STRUCT_TABLES, exist_ok=True)

# === 유틸 ===
def list_html_files(html_dir):
    files = []
    for name in os.listdir(html_dir):
        norm = unicodedata.normalize("NFC", name)
        if norm.lower().endswith((".htm", ".html")):
            files.append(os.path.join(html_dir, norm))
    return sorted(files)

def read_euckr(path):
    try:
        with open(path, "r", encoding="euc-kr") as f:
            return f.read()
    except Exception:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            return f.read()

def get_soup(html_text: str):
    for parser in ("html5lib", "lxml", "html.parser"):
        try:
            return BeautifulSoup(html_text, parser)
        except Exception:
            continue
    return BeautifulSoup(html_text, "html.parser")

def year_from_filename(path):
    m = re.search(r"(20\d{2})", os.path.basename(path))
    return int(m.group(1)) if m else None

# === 단독 실행시: 파일 개수 및 샘플만 출력 ===
files = list_html_files(RAW_DIR)
print(f"[INFO] HTML files found: {len(files)}")
if files[:5]:
    print(" samples:", [os.path.basename(p) for p in files[:5]])
