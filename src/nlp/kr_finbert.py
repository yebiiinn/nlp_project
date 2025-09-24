# src/nlp/kr_finbert.py
'''
FinBERT로 문장 감정 점수 산출 → 라벨별(종류별) 롱포맷으로 확장
최종 컬럼: year, label(위험 라벨), sentence, pred_label(감정), pred_conf(확률)
- 한 문장이 라벨을 여러 개 갖는 경우 라벨 수만큼 행이 생김
'''
from __future__ import annotations
import json, re
from pathlib import Path
from typing import Any, Dict, List
import numpy as np
import pandas as pd
from tqdm import tqdm
from transformers import pipeline

# -----------------------------
# Config
# -----------------------------
THIS_FILE  = Path(__file__).resolve()
REPO_ROOT  = THIS_FILE.parents[2]
DATA_DIR   = REPO_ROOT / "data"
JSON_DIR   = DATA_DIR / "structured" / "jsons"   # {year}_risk.json 위치
YEARS      = list(range(2014, 2025))             # 2014~2024
MODEL_NAME = "snunlp/KR-FinBert-SC"
DEVICE     = 0    # GPU/MPS: 0,  CPU: -1
BATCH_SIZE = 32
MAX_LEN    = 256  # 트렁케이션 길이
OUT_DIR    = REPO_ROOT / "outputs" / "finbert"
OUT_DIR.mkdir(parents=True, exist_ok=True)

# 사용할 위험 라벨 목록(필요 시 수정)
CATS = ["레버리지", "수익성", "시장", "신용", "유동성"]

# -----------------------------
# Utilities
# -----------------------------
def _load_json(path: Path) -> Dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)

def _extract_year_from_name(path: Path) -> int | None:
    m = re.search(r"(\d{4})_risk\.json$", path.name)
    return int(m.group(1)) if m else None

def _norm_label_list(labels_raw: Any) -> List[str]:
    """
    labels 필드를 일관된 list[str]로 정규화.
    - None / 'none' / ['none'] 등은 빈 리스트로 처리
    - 공백/대소문자 정리
    """
    if labels_raw is None:
        return []
    if isinstance(labels_raw, str):
        lab = labels_raw.strip()
        if not lab or lab.lower() == "none":
            return []
        return [lab]
    if isinstance(labels_raw, list):
        labs = []
        for l in labels_raw:
            s = str(l).strip()
            if s and s.lower() != "none":
                labs.append(s)
        return labs
    return []

def build_all_sentences_df() -> pd.DataFrame:
    """
    {year}_risk.json들을 모아 문장 단위 DF 생성.
    labels는 list[str]로 정규화하여 보관.
    """
    rows = []
    for y in YEARS:
        f = JSON_DIR / f"{y}_risk.json"
        if not f.exists():
            print(f"[WARN] not found: {f}")
            continue
        data  = _load_json(f)
        year  = data.get("year") or _extract_year_from_name(f) or y
        items = data.get("items", [])
        for it in items:
            sent = (it.get("sentence") or "").strip()
            if not sent:
                continue
            labels = _norm_label_list(it.get("labels"))
            rows.append({
                "year": int(year),
                "sentence": sent,
                "labels": labels,                         # list[str]
                "section_index": it.get("section_index"),
                "sent_index": it.get("sent_index"),
            })
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    # 정렬(선택)
    df = df.sort_values(["year","section_index","sent_index"], ignore_index=True)
    return df

def get_finbert_pipeline():
    return pipeline(
        "text-classification",
        model=MODEL_NAME,
        tokenizer=MODEL_NAME,
        device=DEVICE,       # -1: CPU, 0: GPU/MPS
        top_k=None,          # 전체 라벨 확률 반환
        padding=True,
        truncation=True,
        max_length=MAX_LEN,
    )

def scores_to_dict(one_result: List[Dict[str, float]]) -> Dict[str, float]:
    """
    top_k=None일 때 한 문장에 대한 [{label, score}, ...] -> {'negative':..,'neutral':..,'positive':..}
    """
    out = {"negative": 0.0, "neutral": 0.0, "positive": 0.0}
    for r in one_result:
        lab = r.get("label", "").lower()
        if lab in out:
            out[lab] = float(r.get("score", 0.0))
    return out

def explode_labels(df_scored: pd.DataFrame, cats: List[str]) -> pd.DataFrame:
    """
    labels(list[str])를 label 단일 컬럼으로 행 확장.
    - cats에 포함된 라벨만 사용
    - 최종 컬럼만 선택
    """
    # 라벨 없는 문장은 제외(문장당 0개 라벨이면 결과에서 빠짐)
    tmp = df_scored.copy()
    tmp["labels"] = tmp["labels"].apply(lambda x: [l for l in (x or []) if l in cats])

    # explode로 라벨별 행 생성
    tmp = tmp[tmp["labels"].map(len) > 0].explode("labels")

    # 컬럼 리네이밍 및 선택
    tmp = tmp.rename(columns={"labels": "label"})
    out = tmp[["year", "label", "sentence", "pred_label", "pred_conf"]].reset_index(drop=True)
    return out

# -----------------------------
# Main
# -----------------------------
def main():
    df = build_all_sentences_df()
    if df.empty:
        print("[ERROR] No sentences loaded. Check JSON_DIR / files.")
        return

    clf = get_finbert_pipeline()
    texts = df["sentence"].tolist()
    negs, neus, poss = [], [], []

    print(f"[INFO] scoring {len(texts)} sentences with {MODEL_NAME} (device={DEVICE})")
    for i in tqdm(range(0, len(texts), BATCH_SIZE), desc="FinBERT scoring"):
        batch = texts[i:i+BATCH_SIZE]
        out = clf(batch)  # list of list[{label,score}]
        for res in out:
            d = scores_to_dict(res)
            negs.append(d["negative"]); neus.append(d["neutral"]); poss.append(d["positive"])

    df["negative"] = negs
    df["neutral"]  = neus
    df["positive"] = poss

    # 예측 라벨/신뢰도
    probs = df[["negative","neutral","positive"]].to_numpy()
    idx   = probs.argmax(axis=1)
    id2lab = np.array(["negative","neutral","positive"])
    df["pred_label"] = id2lab[idx]
    df["pred_conf"]  = probs.max(axis=1)

    # ---- 여기서 labels를 라벨별 행으로 확장 ----
    df_long = explode_labels(df, cats=CATS)

    df_long["label"] = pd.Categorical(df_long["label"], categories=CATS, ordered=True)
    df_long = df_long.sort_values(
        ["label", "year", "pred_label", "pred_conf"],
        ascending=[True, True, True, False],
        ignore_index=True
    )

    # 저장
    out_csv = OUT_DIR / "sentences_finbert_long.csv"
    df_long.to_csv(out_csv, index=False, encoding="utf-8-sig")
    print(f"[SAVE] CSV  → {out_csv}")

    # parquet도 저장
    try:
        out_pq = OUT_DIR / "sentences_finbert_long.parquet"
        df_long.to_parquet(out_pq, index=False)
        print(f"[SAVE] PARQ → {out_pq}")
    except Exception as e:
        print(f"[WARN] parquet save skipped: {e}")

    # 미리보기
    print("\n[PREVIEW] sample rows")
    print(df_long.head(10).to_string(index=False))

if __name__ == "__main__":
    main()
