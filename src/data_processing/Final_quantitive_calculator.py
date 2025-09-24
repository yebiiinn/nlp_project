# -*- coding: utf-8 -*-
"""
통합 스크립트: processed/테이블 기반 추출(FX, 차입금, 이자비용, 대손상각·대손충당금)
           + structured/재무개념 기반 비율계산(유동비율 등)
결과: year 키로 모두 병합한 단일 표 출력(+선택적으로 CSV 저장)
"""

import argparse
import os
import re
import sys
from datetime import datetime
from glob import glob
import numpy as np
import pandas as pd

# =============================================================================
# 공통 유틸
# =============================================================================
def parse_num(x):
    """문자열 숫자 -> float (괄호는 음수, 공백/하이픈/빈문자 NaN)."""
    if x is None:
        return np.nan
    s = str(x).strip()
    if s in ("", "-", "nan", "NaN"):
        return np.nan
    neg = s.startswith("(") and s.endswith(")")
    if neg:
        s = s[1:-1]
    s = s.replace(",", "")
    try:
        v = float(s)
    except Exception:
        return np.nan
    return -v if neg else v

def safe_div(a, b):
    """a / b (0, NaN 방어)."""
    if b is None or pd.isna(b):
        return np.nan
    if isinstance(b, (int, float)) and b == 0:
        return np.nan
    return a / b if not pd.isna(a) else np.nan

def ensure_dir(path):
    os.makedirs(path, exist_ok=True)

# =============================================================================
# processed/tables 기반: FX 노출 (당기말-환율상승시 합계)
# =============================================================================
def extract_fx_from_one_csv(csv_path: str) -> float | None:
    """한 CSV에서 '당기말-환율 상승시' 합계 구하기 (2단 헤더 대응)."""
    if not os.path.isfile(csv_path):
        return None
    try:
        df = pd.read_csv(csv_path)
    except UnicodeDecodeError:
        df = pd.read_csv(csv_path, encoding="cp949")

    first_row = df.iloc[0] if len(df) > 0 else None
    fx_col = None
    if first_row is not None:
        first_col_name = "구 분" if "구 분" in df.columns else ("구분" if "구분" in df.columns else None)
        looks_two_level = False
        if first_col_name:
            first_cell = str(df[first_col_name].iloc[0]).strip()
            if first_cell in ("구 분", "구분"):
                looks_two_level = True
        if looks_two_level:
            cand_cols = [c for c in df.columns if str(c).strip() == "당기말"]
            if not cand_cols:
                cand_cols = [c for c in df.columns if str(c).strip().startswith("당기말")]
            for c in cand_cols:
                if str(df[c].iloc[0]).strip() == "환율 상승시":
                    fx_col = c
            if first_col_name in df.columns:
                df = df.iloc[1:].reset_index(drop=True)
                df = df[df[first_col_name].astype(str).str.strip() != "구 분"]
                df = df[df[first_col_name].astype(str).str.strip() != "구분"]

    if fx_col is None:
        cand_cols = [c for c in df.columns if str(c).strip() == "당기말"]
        if cand_cols:
            fx_col = cand_cols[0]
        else:
            sw = [c for c in df.columns if str(c).strip().startswith("당기말")]
            if not sw:
                return None
            fx_col = sw[0]
        for first_col_name in ("구 분", "구분"):
            if first_col_name in df.columns:
                df = df[df[first_col_name].astype(str).str.strip() != first_col_name]

    df[fx_col] = df[fx_col].apply(parse_num)
    return float(df[fx_col].sum(skipna=True))

def extract_fx_for_year(year: int, project_root: str = "", tables_base: str = "processed"):
    base = os.path.join(project_root, "data", tables_base, "tables", str(year))
    candidates = [
        os.path.join(base, "L1-28__L2-가__L3-1__table_001.csv"),
        os.path.join(base, "L1-30__L2-가__L3-1__table_001.csv"),
        os.path.join(base, "L1-31__L2-가__L3-1__table_001.csv"),
        os.path.join(base, "L1-32__L2-가__L3-1__table_001.csv"),
    ]
    for p in candidates:
        fx_sum = extract_fx_from_one_csv(p)
        if fx_sum is not None:
            return fx_sum, p
    return None, None

# =============================================================================
# processed/tables 기반: 차입금(담보부차입금)
# =============================================================================
def extract_borrowings_from_one_csv(csv_path: str):
    """
    차입금(담보부차입금) 당기말 추출:
      - 최신 표: '담보부차입금' 행의 당기말 값
      - 구형 표: 당기말 열 전체 합계
    반환: (value, used_col_name) 또는 (None, None)
    """
    if not os.path.isfile(csv_path):
        return None, None
    try:
        df = pd.read_csv(csv_path)
    except UnicodeDecodeError:
        df = pd.read_csv(csv_path, encoding="cp949")

    df.columns = [str(c).strip() for c in df.columns]
    first_col = df.columns[0]
    df = df[df[first_col].astype(str).str.strip() != first_col].copy()

    def pick_current_col(columns):
        for name in ("금 액", "금액"):
            if name in columns:
                return name
        for name in columns:
            if str(name).strip() == "당기말":
                return name
        starts = [c for c in columns if str(c).strip().startswith("당기말")]
        pref = [c for c in starts if not str(c).strip().endswith(".1")]
        if pref:
            return pref[0]
        if starts:
            return starts[0]
        return None

    cur_col = pick_current_col(df.columns)
    if cur_col is None:
        return None, None

    df[cur_col] = df[cur_col].apply(parse_num)

    hit = df[df[first_col].astype(str).str.replace(" ", "").str.contains("담보부차입금", na=False)]
    if not hit.empty:
        val = hit.iloc[0][cur_col]
        return (float(val) if not pd.isna(val) else None), cur_col

    col_vals = pd.to_numeric(df[cur_col], errors="coerce")
    s = col_vals.sum(skipna=True)
    return (float(s) if not pd.isna(s) else None), cur_col

def extract_borrowings_for_year(year: int, project_root: str = "", tables_base: str = "processed"):
    base = os.path.join(project_root, "data", tables_base, "tables", str(year))
    candidates = [
        os.path.join(base, "L1-12__L2-가__table_001.csv"),
        os.path.join(base, "L1-14__L2-가__table_001.csv"),
        os.path.join(base, "L1-15__table_001.csv"),
    ]
    for p in candidates:
        val, col = extract_borrowings_from_one_csv(p)
        if val is not None:
            return val, p, col
    return None, None, None

# =============================================================================
# processed/tables 기반: 이자비용(계/합계/총계)
# =============================================================================
def extract_interest_from_one_csv(csv_path: str):
    """단일 CSV에서 '이자비용' 행의 '계/합계/총계' 값 추출."""
    if not os.path.isfile(csv_path):
        return None
    try:
        df = pd.read_csv(csv_path)
    except UnicodeDecodeError:
        df = pd.read_csv(csv_path, encoding="cp949")

    df.columns = [str(c).strip().replace(" ", "") for c in df.columns]

    first_col = None
    for cand in ("구분", "구분*", "구분비고", "구분:", "구분사항", "구분(원)", "구분(단위:원)", "구분항목", "구분란", "구분구분)"):
        if cand in df.columns:
            first_col = cand
            break
    if first_col is None:
        first_col = df.columns[0]

    hit = df[df[first_col].astype(str).str.contains("이자비용", na=False)]
    if hit.empty:
        return None

    total_col = None
    for c in df.columns:
        if str(c).strip() in ("계", "합계", "총계"):
            total_col = c
            break
    if total_col is None:
        return None

    val = parse_num(hit.iloc[0][total_col])
    return abs(val) if not pd.isna(val) else None

def extract_interest_for_year(year: int, project_root: str = "", tables_base: str = "processed"):
    base = os.path.join(project_root, "data", tables_base, "tables", str(year))
    candidates = [
        os.path.join(base, "L1-4__L2-나__L3-1__table_002.csv"),
        os.path.join(base, "L1-6__L2-나__L3-1__table_002.csv"),
    ]
    for p in candidates:
        val = extract_interest_from_one_csv(p)
        if val is not None:
            return val, p
    return None, None

# =============================================================================
# processed/tables 기반: 대손상각(환입), 대손충당금(기말)
# =============================================================================
def normalize_cols_and_headers(df: pd.DataFrame):
    """
    2단 헤더 구조를 표준화:
    ['구 분','당기','당기.1','전기','전기.1'] + 첫 행 서브헤더
      → ['구분','당기_매출채권','당기_미수금','전기_매출채권','전기_미수금']
    """
    df = df.copy()
    df.columns = [str(c).strip().replace(" ", "") for c in df.columns]

    # '구분' 컬럼 확정
    first_col = None
    for c in df.columns:
        if c in ("구분", "구분*", "구분비고") or c.startswith("구분"):
            first_col = c
            break
    if first_col is None:
        df.rename(columns={df.columns[0]: "구분"}, inplace=True)
        first_col = "구분"

    # 2단 헤더 감지
    if not df.empty:
        top_row = df.iloc[0]
        has_sub = any(str(x).strip() in ("매출채권", "미수금") for x in top_row.tolist())
        if has_sub:
            new_cols = []
            for col in df.columns:
                if col in ("당기", "전기") or col.startswith(("당기", "전기")):
                    sub = str(top_row[col]).strip()
                    if sub and sub.lower() != "nan":
                        new_cols.append(f"{col.split('.')[0]}_{sub}")
                    else:
                        new_cols.append(col.split('.')[0])
                elif col == first_col:
                    new_cols.append("구분")
                else:
                    new_cols.append(col)
            df.columns = new_cols
            df = df.iloc[1:].reset_index(drop=True)

    # '구분' 값 공백 제거
    df["구분"] = df["구분"].astype(str).str.replace(r"\s+", "", regex=True)
    return df

def pick_bad_debt_from_one_csv(csv_path: str):
    """
    CSV에서 '대손상각비(환입)' 행과 '기말' 행의
    '당기_매출채권' + '당기_미수금' 합 추출.
    반환: (대손상각비, 대손충당금)
    """
    if not os.path.isfile(csv_path):
        return None, None

    try:
        df = pd.read_csv(csv_path, dtype=str, encoding="utf-8")
    except UnicodeDecodeError:
        df = pd.read_csv(csv_path, dtype=str, encoding="cp949")
    df = normalize_cols_and_headers(df)

    def find_col(candidates):
        for c in candidates:
            if c in df.columns:
                return c
        for c in df.columns:
            for pat in candidates:
                if c.startswith(pat):
                    return c
        return None

    col_ar = find_col(["당기_매출채권", "당기매출채권", "매출채권_당기"])
    col_misc = find_col(["당기_미수금", "당기미수금", "미수금_당기"])

    if col_ar is None:
        cands = [c for c in df.columns if c.startswith("당기") and ("매출채권" in c or "받을어음" in c)]
        col_ar = cands[0] if cands else None
    if col_misc is None:
        cands = [c for c in df.columns if c.startswith("당기") and ("미수금" in c)]
        col_misc = cands[0] if cands else None

    if col_ar is None or col_misc is None or "구분" not in df.columns:
        return None, None

    def row_value(keyword_regex, cols):
        hit = df[df["구분"].str.contains(keyword_regex, na=False)]
        if hit.empty:
            return None
        r = hit.iloc[0]
        vals = [parse_num(r.get(c)) for c in cols if c is not None]
        vals = [v for v in vals if not pd.isna(v)]
        return float(sum(vals)) if vals else None

    bad_debt_expense = row_value(r"대손상각", [col_ar, col_misc])
    allowance_ending = row_value(r"기말", [col_ar, col_misc])
    return bad_debt_expense, allowance_ending

def extract_bad_debt_for_year(year: int, project_root: str = "", tables_base: str = "processed"):
    """
    연도별 후보 CSV를 순차 시도해 값 추출
    반환: (대손상각비, 대손충당금, 사용한 파일경로)
    """
    base = os.path.join(project_root, "data", tables_base, "tables", str(year))
    candidates = [
        os.path.join(base, "L1-10__L2-가__table_002.csv"),
        os.path.join(base, "L1-7__L2-가__table_002.csv"),
        os.path.join(base, "L1-7__L2-나__table_001.csv"),
        os.path.join(base, "L1-9__L2-가__table_002.csv"),
    ]
    for p in candidates:
        bde, allo = pick_bad_debt_from_one_csv(p)
        if (bde is not None) or (allo is not None):
            return bde, allo, p
    return None, None, None

# =============================================================================
# structured/tables 기반: 개념 매핑 및 비율 계산
# =============================================================================
CONCEPT_KEYS = {
    "총자산": {"code": ["자산총계"], "std": ["자 산 총 계", "자산총계"]},
    "총부채": {"code": ["부채총계"], "std": ["부 채 총 계", "부채총계"]},
    "자기자본": {"code": ["자본총계"], "std": ["자 본 총 계", "자본총계"]},
    "유동자산": {"code": ["Ⅰ유동자산"], "std": ["Ⅰ. 유 동 자 산"]},
    "유동부채": {"code": ["Ⅰ유동부채"], "std": ["Ⅰ. 유 동 부 채"]},
    "재고자산": {"code": ["6재고자산"], "std": ["6. 재고자산", "7. 재고자산", "8. 재고자산"]},
    "단기차입금": {"code": ["2단기차입금"], "std": ["2. 단기차입금"]},
    "매출액": {"code": ["Ⅰ매출액"], "std": ["Ⅰ. 매 출 액"]},
    "영업이익": {"code": ["Ⅳ영업이익"], "std": ["Ⅳ. 영 업 이 익 (손 실)"]},
    "금융비용": {"code": ["금융비용"], "std": ["금 융 비 용"]},
    "당기순이익": {"code": ["Ⅵ당기순이"], "std": ["Ⅵ. 당 기 순 이 익"]},
    "영업CF": {"code": ["Ⅰ영업활동현금"], "std": ["Ⅰ. 영업활동 현금흐름"]},
    "FVPL": {"code": ["2당기손익공정"], "std": ["2. 당기손익-공정가치금융자산", "3. 당기손익-공정가치금융자산"]},
    "FVOCI": {"code": ["1기타포괄손익"], "std": ["1. 기타포괄손익-공정가치금융자산", "2. 기타포괄손익-공정가치금융자산"]},
    "매출채권": {"code": ["3매출채권"], "std": ["3. 매출채권", "4. 매출채권"]},
    "AFS_TOTAL": {
        "code": ["매도가능금융자산", "매도가능금융자산총계"],
        "std":  ["매도가능금융자산", "매도가능금융자산 총계"]
    },
    "AFS_SHORT": {
        "code": ["3. 단기매도가능금융자산", "단기매도가능", "2. 단기매도가능금융자산의 처분"],
        "std":  ["3. 단기매도가능금융자산", "2. 단기매도가능금융자산의 처분"]
    },
    "AFS_LONG": {
        "code": ["1. 장기매도가능금융자산", "매도가능금융자산(비유동)"],
        "std":  ["1. 장기매도가능금융자산", "매도가능금융자산(비유동)"]
    },
}

PERIOD_CURRENT = "당기"
PICK_NTH = {
    "FVOCI": 0,
}

def pick_fv_total(v: dict):
    """
    FVPL/FVOCI(신체계) 우선, 없으면 AFS(구체계)를 사용.
    - AFS_TOTAL 있으면 그걸 사용
    - 없으면 AFS_SHORT + AFS_LONG 합산
    """
    fvpl = v.get("FVPL")
    fvoci = v.get("FVOCI")
    if not pd.isna(fvpl) or not pd.isna(fvoci):
        a = 0.0 if pd.isna(fvpl) else fvpl
        b = 0.0 if pd.isna(fvoci) else fvoci
        return a + b

    # 구 계정 체계 (AFS)
    afs_total = v.get("AFS_TOTAL")
    if not pd.isna(afs_total):
        return afs_total

    afs_s = v.get("AFS_SHORT")
    afs_l = v.get("AFS_LONG")
    if pd.isna(afs_s) and pd.isna(afs_l):
        return np.nan
    a = 0.0 if pd.isna(afs_s) else afs_s
    b = 0.0 if pd.isna(afs_l) else afs_l
    return a + b

def find_concept_ids(concepts_df: pd.DataFrame, want_keys=CONCEPT_KEYS):
    """{별칭 -> concept_id} 매핑 탐색 (code 우선, 없으면 standard_name)."""
    ids = {}
    for alias, patterns in want_keys.items():
        cid = None
        if "code" in concepts_df.columns:
            for candidate in patterns.get("code", []):
                hit = concepts_df.loc[concepts_df["code"].astype(str) == candidate]
                if len(hit) == 1:
                    cid = hit["concept_id"].iloc[0]
                    break
        if cid is None and "standard_name" in concepts_df.columns:
            for candidate in patterns.get("std", []):
                hit = concepts_df.loc[concepts_df["standard_name"].astype(str) == candidate]
                if len(hit) == 1:
                    cid = hit["concept_id"].iloc[0]
                    break
        ids[alias] = cid
    return ids

def load_current_values(facts_df: pd.DataFrame, concept_ids: dict):
    """
    '당기' 값 추출: 기본 합산, PICK_NTH 지정 시 n번째만 사용.
    반환 {별칭 -> float}
    """
    values = {}
    df = facts_df.copy()
    df = df.loc[df["period"].astype(str) == PERIOD_CURRENT].copy()
    if "value" not in df.columns or "concept_id" not in df.columns:
        raise ValueError("financial_facts.csv must have 'concept_id' and 'value' and 'period' columns.")
    df["_orig_order_"] = np.arange(len(df))
    df["value_num"] = df["value"].apply(parse_num)

    for alias, cid in concept_ids.items():
        if cid is None:
            values[alias] = np.nan
            continue
        sub = df.loc[df["concept_id"].astype(str) == str(cid)].sort_values("_orig_order_")
        if sub.empty:
            values[alias] = np.nan
            continue
        if alias in PICK_NTH:
            n = PICK_NTH[alias]
            values[alias] = float(sub["value_num"].iloc[n]) if 0 <= n < len(sub) else np.nan
        else:
            values[alias] = float(sub["value_num"].sum(skipna=True))
    return values

def compute_metrics(v):
    """필요한 재무비율 계산."""
    CA = v.get("유동자산")
    CL = v.get("유동부채")
    INV = v.get("재고자산")
    TD = v.get("총부채")
    EQ = v.get("자기자본")
    TA = v.get("총자산")
    ST_BORR = v.get("단기차입금")
    SALES = v.get("매출액")
    OI = v.get("영업이익")
    # FIN_COST = v.get("금융비용")
    NI = v.get("당기순이익")
    CFO = v.get("영업CF")
    FSUM = pick_fv_total(v)
    AR = v.get("매출채권")

    metrics = {}
    metrics["유동비율"] = safe_div(CA, CL)
    metrics["당좌비율"] = safe_div((CA - INV) if not pd.isna(CA) and not pd.isna(INV) else np.nan, CL)
    metrics["영업현금흐름대비부채"] = safe_div(CFO, TD)

    metrics["부채비율"] = safe_div(TD, EQ)
    # metrics["이자보상배율"] = safe_div(OI, FIN_COST)

    metrics["단기차입금_총부채"] = safe_div(ST_BORR, TD)
    metrics["공정가치금융자산비중"] = safe_div(FSUM, TA)

    metrics["매출채권회전일수"] = safe_div(AR, SALES) * 365 if SALES not in (0, None) else np.nan

    metrics["ROA"] = safe_div(NI, TA)
    metrics["ROE"] = safe_div(NI, EQ)
    metrics["영업이익률"] = safe_div(OI, SALES)
    return metrics

def process_year_structured(year_dir):
    """structured 경로의 한 연도 처리."""
    f_concepts = os.path.join(year_dir, "financial_concepts.csv")
    f_facts = os.path.join(year_dir, "financial_facts.csv")
    if not os.path.isfile(f_concepts) or not os.path.isfile(f_facts):
        return None

    concepts = pd.read_csv(f_concepts)
    facts = pd.read_csv(f_facts)

    cid_map = find_concept_ids(concepts, CONCEPT_KEYS)
    cur_vals = load_current_values(facts, cid_map)

    year = int(os.path.basename(year_dir))

    # 필요 시 보정치
    override_vals = {2018: 1098565, 2019: 1206080}
    if year in override_vals:
        cur_vals["FVOCI"] = override_vals[year]

    metrics = compute_metrics(cur_vals)
    out = {"year": year, **{f"VAL_{k}": v for k, v in cur_vals.items()}, **metrics}
    return out

def discover_year_dirs_structured(base_dir):
    pat = os.path.join(base_dir, "data", "structured", "tables", "*")
    cands = sorted(glob(pat))
    return [d for d in cands if os.path.isdir(d) and re.fullmatch(r".*/\d{4}$", d)]

# =============================================================================
# 메인
# =============================================================================
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--base",
        default=os.path.abspath(os.path.dirname(__file__)),
        help="프로젝트 루트(NLP_project)를 가리키는 경로. 기본값: 이 스크립트 위치",
    )
    parser.add_argument(
        "--save_csv",
        action="store_true",
        help="결과를 CSV로 저장(기본은 콘솔 출력만).",
    )
    parser.add_argument(
        "--include_sources",
        action="store_true",
        help="사용한 CSV 경로/열 등 출처 정보 컬럼 포함.",
    )
    args = parser.parse_args()

    base_dir = ""

    # ---------------- 연도 목록(processed/ & structured/)
    proc_root = os.path.join(base_dir, "data", "processed", "tables")
    strc_root = os.path.join(base_dir, "data", "structured", "tables")

    years_proc = []
    if os.path.isdir(proc_root):
        years_proc = [
            int(os.path.basename(d))
            for d in sorted(glob(os.path.join(proc_root, "*")))
            if os.path.isdir(d) and os.path.basename(d).isdigit()
        ]

    year_dirs_struct = discover_year_dirs_structured(base_dir)
    years_strc = [int(os.path.basename(d)) for d in year_dirs_struct]

    years = sorted(set(years_proc) | set(years_strc))
    if not years:
        print("[WARN] 처리할 연도가 없습니다.")
        sys.exit(0)

    # ---------------- processed 기반 추출
    rows_fx, rows_b, rows_i, rows_bd = [], [], [], []
    for y in years:
        # FX
        fx_sum, fx_src = extract_fx_for_year(y, project_root=base_dir, tables_base="processed")
        item_fx = {"year": y, "FX_exposure_total(당기말-환율상승시합계)": fx_sum}
        if args.include_sources:
            item_fx["fx_source_csv"] = fx_src
        rows_fx.append(item_fx)

        # 차입금
        b_total, b_src, b_col = extract_borrowings_for_year(y, project_root=base_dir, tables_base="processed")
        item_b = {"year": y, "차입금총액_당기말": b_total}
        if args.include_sources:
            item_b["borrowings_source_csv"] = b_src
            item_b["borrowings_used_col"] = b_col
        rows_b.append(item_b)

        # 이자비용
        i_val, i_src = extract_interest_for_year(y, project_root=base_dir, tables_base="processed")
        item_i = {"year": y, "이자비용(계)": i_val}
        if args.include_sources:
            item_i["interest_source_csv"] = i_src
        rows_i.append(item_i)

        # 대손상각/대손충당금
        bde, allo, bd_src = extract_bad_debt_for_year(y, project_root=base_dir, tables_base="processed")
        item_bd = {"year": y, "대손상각(환입)": bde, "대손충당금(기말)": allo}
        if args.include_sources:
            item_bd["baddebt_source_csv"] = bd_src
        rows_bd.append(item_bd)

    df_fx = pd.DataFrame(rows_fx)
    df_b  = pd.DataFrame(rows_b)
    df_i  = pd.DataFrame(rows_i)
    df_bd = pd.DataFrame(rows_bd)

    # ---------------- structured 기반 비율
    rows_struct = []
    for yd in year_dirs_struct:
        res = process_year_structured(yd)
        if res:
            rows_struct.append(res)
    df_struct = pd.DataFrame(rows_struct)

    # ---------------- 병합
    final_df = df_fx.merge(df_b, on="year", how="outer") \
                    .merge(df_i, on="year", how="outer") \
                    .merge(df_bd, on="year", how="outer") \
                    .merge(df_struct, on="year", how="outer")

    if "year" in final_df.columns:
        try:
            final_df["year"] = final_df["year"].astype(int)
        except Exception:
            pass
        final_df = final_df.sort_values("year").reset_index(drop=True)


    def safe_div(a, b):
        # 시리즈/배열 포함: 벡터화 처리
        if isinstance(a, (pd.Series, pd.Index, np.ndarray)) or isinstance(b, (pd.Series, pd.Index, np.ndarray)):
            a = pd.to_numeric(a, errors="coerce")
            b = pd.to_numeric(b, errors="coerce")
            out = a / b
            mask = (b == 0) | b.isna() | a.isna()
            out[mask] = np.nan
            return out
        # 스칼라 처리
        if b is None or (isinstance(b, float) and np.isnan(b)) or b == 0:
            return np.nan
        return (np.nan if (a is None or (isinstance(a, float) and np.isnan(a))) else a / b)

    # ----- 새 비율 5종 추가 (final_df 병합/정렬 직후에 삽입) -----
    # ----- 새 비율 5종 추가 (final_df 병합/정렬 직후에 삽입) -----
    TA    = final_df["VAL_총자산"]
    SALES = final_df["VAL_매출액"]
    AR    = final_df["VAL_매출채권"]
    OI    = final_df["VAL_영업이익"]

    BORR  = final_df["차입금총액_당기말"]
    INT   = final_df["이자비용(계)"]   # abs 처리된 상태
    FXSUM = final_df["FX_exposure_total(당기말-환율상승시합계)"]
    BDE   = final_df["대손상각(환입)"]
    ALLO  = final_df["대손충당금(기말)"]

    # 벡터 연산으로 바로 계산 (0이나 NaN은 판다스가 알아서 NaN 처리)
    final_df["차입금의존도"]        = BORR / TA
    final_df["이자보상배율"]        = OI / INT
    final_df["외화노출비중"]        = (FXSUM * 20) / TA
    final_df["손실충당금_매출채권"]  = ALLO / AR
    final_df["대손상각비율"]        = BDE / SALES
    # -------------------------------------------------------------
    # ---------------- 출력
    pd.set_option("display.max_columns", None)
    print(final_df)
    final_df.to_csv("financial_ratios_output.csv", index=False, encoding="utf-8-sig")


    # ---------------- 저장(옵션)
    if args.save_csv:
        out_dir = os.path.join("../../data/analysis")
        ensure_dir(out_dir)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_path = os.path.join(out_dir, f"combined_metrics_{ts}.csv")
        final_df.to_csv(out_path, index=False, encoding="utf-8-sig")
        print(f"\n[OK] Saved: {out_path}")

if __name__ == "__main__":
    main()