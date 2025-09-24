# -*- coding: utf-8 -*-
"""
risk_sentence_mapper.py  (sections 전용 / 중복 보존)

- 입력: data/processed/jsons/<year>/sections.json
- 사전: cluster_risk.xlsx (카테고리별 열형/2열형 모두 지원)
- 출력: src/risk_sentence_mapping 2/<year>_risk.json

규칙 요약:
- notes.json 사용 안 함 (sections만 사용)
- 중복 문장 보존(같은 텍스트라도 등장할 때마다 별도 아이템으로 저장)
- 줄바꿈(\n) 전부 제거(공백 1개로 정리)
- 문장 경계: '.', '?', '!', '…'
  - 단, '.' 은 숫자 사이의 점(예: 2., 2.1, 10.5, 2024. 12. 31.)은 경계로 보지 않음 → (?<!\d)\.(?!\d)
- 추가 경계: 공백-대시( - / – / — )-공백  → 대시는 문장에 포함하지 않음(경계로만 사용)
- 라벨 없으면 labels=["None"] 저장

메타:
- section_index : 섹션 번호(0부터)
- sent_index    : 섹션 내 문장 번호(0부터)
"""
from __future__ import annotations

import os
import re
import json
import unicodedata
from typing import Dict, List, Tuple, Any, Optional

# ===============================
# 전역 옵션
# ===============================
# 구두점만 있는 문장(예: ".", "..", "…", ".)")을 유지할지 여부
KEEP_PUNCT_ONLY = False
# "실질 텍스트" 존재 여부 판별(한글/영문/숫자)
_CONTENT_CHARS_RE = re.compile(r'[0-9A-Za-z가-힣]')

# Heading pattern: "숫자. 단어 :" → always non-risk
_HEADING_COLON_RE = re.compile(r'^\s*\d{1,3}\.\s*[^:]{1,200}:?\s*$')

# Pattern: "(숫자) 단어" 형태이며 마지막이 '.'(+닫힘부호)로 끝나지 않는 경우 → label None
_PAREN_NUM_PHRASE_RE = re.compile(r'^\s*\(\d{1,3}\)\s+.+$')

# Non-informative phrases → label None
_NONE_PHRASES = [
    "다음과 같습니다",
    "의미합니다",
    "평가합니다",
    "검토하고 있습니다",
    "작성하였습니다",
    "책임이 있",
    "관리하고 있습니다",
    "구성됩니다",
]

# ===============================
# 1) 리스크 사전 로딩
# ===============================
def load_risk_dict(dict_path: str) -> Dict[str, List[str]]:
    import pandas as pd
    df = pd.read_excel(dict_path)
    df.columns = [str(c).strip() for c in df.columns]

    kw_cols = {"keyword", "term", "단어", "키워드"}
    cat_cols = {"category", "risk", "리스크", "분류", "카테고리"}

    risk_map: Dict[str, List[str]] = {}

    has_kw = any(c in df.columns for c in kw_cols)
    has_cat = any(c in df.columns for c in cat_cols)

    if has_kw and has_cat:
        kw_col = next(c for c in df.columns if c in kw_cols)
        cat_col = next(c for c in df.columns if c in cat_cols)
        for _, row in df.iterrows():
            kw = str(row.get(kw_col, "")).strip()
            cat = str(row.get(cat_col, "")).strip()
            if kw and cat:
                risk_map.setdefault(cat, []).append(kw)
    else:
        for col in df.columns:
            cat = str(col).strip()
            values = [v.strip() for v in df[col].dropna().astype(str).tolist() if str(v).strip()]
            if values:
                risk_map[cat] = values

    canonical = {"레버리지", "수익성", "시장", "신용", "유동성"}
    alias = {
        "leverage": "레버리지",
        "profitability": "수익성",
        "market": "시장",
        "credit": "신용",
        "liquidity": "유동성",
    }

    normalized: Dict[str, List[str]] = {k: [] for k in canonical}
    for k, kws in risk_map.items():
        k_norm = alias.get(str(k).lower(), k)
        if k_norm in canonical:
            normalized[k_norm].extend(kws)

    # 키워드 중복 제거(사전 내부만)
    seen_map = {k: set() for k in normalized}
    for k in list(normalized.keys()):
        uniq = []
        for w in normalized[k]:
            wn = _normalize_token(w)
            if wn and wn not in seen_map[k]:
                seen_map[k].add(wn)
                uniq.append(w.strip())
        normalized[k] = uniq
    return normalized

def _normalize_token(s: str) -> str:
    return unicodedata.normalize("NFC", s).strip().lower()


# ===============================
# 2) JSON 로드
# ===============================
def read_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


# ===============================
# 3) sections 문장 추출 (중복 보존)
#    - 줄바꿈 제거 + 경계 분할(., ?, !, …, 공백-대시-공백)
#    - 숫자 점 예외 유지
# ===============================
# 경계 탐지용 정규식(슬라이스 방식, split 사용 안 함):
#  - punc: (숫자사이X) 마침표/느낌표/물음표/줄임표가 1개 이상 연속 + 닫힘부호
#  - dash: 공백-대시-공백 (대시는 문장에 포함하지 않음)

# 변경(숫자. 패턴 경계 추가)
_BOUNDARY_RE = re.compile(
    r'(?:(?P<punc>(?:(?<!\d)\.(?!\d)|[!?…])+)(?P<closers>[\)\]"}»”’』」】]*))'
    r'|(?P<dash>\s+[-–—]{1,2}\s+)'     
    r'|(?P<numdot>\s+(?=\d{1,3}\.\s+))'
    r'|(?P<paren_num>\s+(?=\(\d{1,3}\)\s+))'
    r'|(?P<kor_bullet>\s+(?=(?:\(|\[)?(?:가|나|다|라|마|바|사|아|자)\.\s+))'
)

def split_sentences_from_sections_content(content: str) -> List[str]:
    """
    1) NFC 정규화 → 줄바꿈 제거(공백 1개로) → 앞뒤 공백 트림
    2) '.', '?', '!', '…' 를 문장 경계로 사용(연속 구두점과 닫힘부호 포함)
       - 단, 숫자 사이의 '.'(예: 2., 2.1, 10.5, 2024. 12. 31.)은 경계 제외
    3) 공백-대시-공백 등 '경계 전용' 트리거는 결과 문장에 포함하지 않음
    4) 한글 불릿(가./나./…/자.)은 다음 문장 **앞머리에 붙여** 출력
    """
    if not content:
        return []
    t = unicodedata.normalize("NFC", content)
    t = t.replace("\n", " ")
    t = re.sub(r"\s+", " ", t).strip()
    if not t:
        return []

    out: List[str] = []
    last = 0

    # 불릿(가./나./…/자.)을 다음 문장 앞머리에 붙이기 위한 임시 버퍼
    prefix_buf = ""

    for m in _BOUNDARY_RE.finditer(t):
        start, end = m.start(), m.end()

        # 경계 이전 세그먼트 추출
        seg_raw = t[last:start]
        # 직전 단계에서 불릿을 만났다면 다음 세그먼트 앞에 붙임
        if prefix_buf:
            seg_raw = prefix_buf + seg_raw
            prefix_buf = ""
        seg = seg_raw.strip()

        # --- 문장에 포함하지 않는 '경계 전용' 트리거들 ---
        # 공백-대시-공백, 공백 뒤 '숫자. ' 시작(numdot),
        # 공백 뒤 '(숫자) ' 시작(paren_num), 공백 뒤 한글 불릿 '가./…/자.' 시작(kor_bullet)
        if (
            m.group("dash")
            or m.group("paren_num")
            or m.group("numdot")
            or m.group("kor_bullet")
        ):
            if seg:
                if KEEP_PUNCT_ONLY or _CONTENT_CHARS_RE.search(seg):
                    out.append(seg)
            last = end
            continue

        # --- 구두점 경계(., ?, !, …): 기본적으로 이전 문장 끝에 붙임 ---
        punc = m.group("punc") or ""
        closers = m.group("closers") or ""

        # ★ 불릿 단독 분리 방지:
        # 현재 세그먼트가 '가|나|다|라|마|바|사|아|자' (선택괄호 포함)이고
        # 이번 경계가 마침표(.) 계열이라면 '라.' 등을 다음 문장 앞머리에 붙이기 위해 버퍼에 저장
        if punc and re.fullmatch(r'(?:\(|\[)?(?:가|나|다|라|마|바|사|아|자)\s*', seg_raw.strip()):
            prefix_buf = (seg_raw.strip() + punc + closers + " ")
            last = end
            continue

        # 일반 케이스: 현재 세그먼트 + 구두점(+닫힘부호)을 현재 문장으로 출력
        sentence = (seg + punc + closers).strip()
        if sentence:
            if KEEP_PUNCT_ONLY or _CONTENT_CHARS_RE.search(sentence):
                out.append(sentence)
        last = end

    # --- 꼬리 처리 ---
    tail_raw = t[last:]
    if prefix_buf:
        tail_raw = prefix_buf + tail_raw
        prefix_buf = ""
    tail = tail_raw.strip()
    if tail:
        if KEEP_PUNCT_ONLY or _CONTENT_CHARS_RE.search(tail):
            out.append(tail)

    return out

def extract_sentences_from_sections(sections_obj: Any) -> List[Dict[str, Any]]:
    """
    반환: [{sentence, section_index, sent_index}, ...]
    ※ 중복 제거하지 않음. (같은 문장도 등장할 때마다 별도 엔트리)
    """
    out: List[Dict[str, Any]] = []
    for si, sec in enumerate(sections_obj.get("sections", [])):
        content = sec.get("content", "")
        sents = split_sentences_from_sections_content(content)
        for sj, sent in enumerate(sents):
            out.append({
                "sentence": sent,
                "section_index": si,
                "sent_index": sj,
            })
    return out


# ===============================
# 4) 매칭 로직
# ===============================
def build_category_matchers(risk_dict: Dict[str, List[str]]) -> Dict[str, Dict[str, re.Pattern]]:
    cat2pat: Dict[str, Dict[str, re.Pattern]] = {}
    for cat, words in risk_dict.items():
        w2pat: Dict[str, re.Pattern] = {}
        for w in words:
            wn = _normalize_token(w)
            if not wn:
                continue
            if re.search(r"[A-Za-z0-9]", wn):
                pat = re.compile(rf"(?i)\b{re.escape(wn)}\b")
            else:
                pat = re.compile(rf"{re.escape(wn)}")
            w2pat[w] = pat
        cat2pat[cat] = w2pat
    return cat2pat

def classify_sentence(sent: str, cat_matchers: Dict[str, Dict[str, re.Pattern]]
                      ) -> Tuple[List[str], Dict[str, List[str]]]:
    hits_by_cat: Dict[str, List[str]] = {}
    norm_sent = _normalize_token(sent)
    for cat, w2pat in cat_matchers.items():
        hits = []
        for orig_w, pat in w2pat.items():
            if pat.search(norm_sent):
                hits.append(orig_w)
        if hits:
            hits_by_cat[cat] = sorted(set(hits))
    cats = sorted(hits_by_cat.keys())
    return cats, hits_by_cat


# ===============================
# 5) 저장 & 실행 (중복 보존)
# ===============================
def save_items(out_path: str, year: int, items: List[Dict[str, Any]]) -> None:
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(
            {"year": year, "source": "sections", "items": items},
            f, ensure_ascii=False, indent=2
        )

def run_for_single_year(year: int, base_dir: str, dict_path: str, out_dir: str) -> None:
    sections_path = os.path.join(base_dir, str(year), "sections.json")

    risk_dict = load_risk_dict(dict_path)
    cat_matchers = build_category_matchers(risk_dict)

    items: List[Dict[str, Any]] = []

    if os.path.exists(sections_path):
        sections_obj = read_json(sections_path)
        for rec in extract_sentences_from_sections(sections_obj):
            s = rec["sentence"]
            s_norm = _normalize_token(s)
            # Rule 1: '주식회사' 포함 문장은 None
            if "주식회사" in s_norm:
                labels, matched = ["None"], {}
            # Rule 2: '숫자. 단어(: 선택)' 헤더는 None
            elif _HEADING_COLON_RE.match(s.strip()):
                labels, matched = ["None"], {}
            # Rule 2-2: '(숫자) 단어' 헤더는 None
            elif _PAREN_NUM_PHRASE_RE.match(s.strip()):
                labels, matched = ["None"], {}
            # Rule 3: 특정 비정보성 문구 포함 시 None
            elif any(p in s for p in _NONE_PHRASES):
                labels, matched = ["None"], {}
            else:
                labels, matched = classify_sentence(s, cat_matchers)
            if not labels:
                labels, matched = ["None"], {}
            items.append({
                "sentence": s,
                "labels": labels,
                "matched": matched,
                "sources": ["sections"],
                "section_index": rec["section_index"],
                "sent_index": rec["sent_index"],
            })

    out_path = os.path.join(out_dir, f"{year}_risk.json")
    save_items(out_path, year, items)

def run_for_all_years(base_dir: str, dict_path: str, out_dir: str) -> None:
    if not os.path.isdir(base_dir):
        raise FileNotFoundError(f"base_dir not found: {base_dir}")
    years = sorted(int(name) for name in os.listdir(base_dir) if name.isdigit())
    for y in years:
        run_for_single_year(y, base_dir, dict_path, out_dir)

def run_for_files(sections_json: Optional[str], dict_path: str,
                  out_dir: str, year: int = 0) -> None:
    risk_dict = load_risk_dict(dict_path)
    cat_matchers = build_category_matchers(risk_dict)

    items: List[Dict[str, Any]] = []
    if sections_json and os.path.exists(sections_json):
        sections_obj = read_json(sections_json)
        for rec in extract_sentences_from_sections(sections_obj):
            s = rec["sentence"]
            s_norm = _normalize_token(s)
            # Rule 1: '주식회사' 포함 문장은 None
            if "주식회사" in s_norm:
                labels, matched = ["None"], {}
            # Rule 2: '숫자. 단어(: 선택)' 헤더는 None
            elif _HEADING_COLON_RE.match(s.strip()):
                labels, matched = ["None"], {}
            # Rule 2-2: '(숫자) 단어' 헤더는 None
            elif _PAREN_NUM_PHRASE_RE.match(s.strip()):
                labels, matched = ["None"], {}
            # Rule 3: 특정 비정보성 문구 포함 시 None
            elif any(p in s for p in _NONE_PHRASES):
                labels, matched = ["None"], {}
            else:
                labels, matched = classify_sentence(s, cat_matchers)
            if not labels:
                labels, matched = ["None"], {}
            items.append({
                "sentence": s,
                "labels": labels,
                "matched": matched,
                "sources": ["sections"],
                "section_index": rec["section_index"],
                "sent_index": rec["sent_index"],
            })

    out_path = os.path.join(out_dir, f"{year}_risk.json")
    save_items(out_path, year, items)


# ===============================
# Entry point
# ===============================
if __name__ == "__main__":
    run_for_all_years(
        base_dir="data/processed/jsons",
        dict_path="cluster_risk.xlsx",
        out_dir="risk_sentence_mapping"
    )
