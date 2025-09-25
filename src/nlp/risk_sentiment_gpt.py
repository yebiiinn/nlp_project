#%%
# pip install --upgrade openai pandas
from openai import OpenAI
import pandas as pd
import numpy as np
import json
from typing import Dict, List, Tuple
from pathlib import Path
import os
client = OpenAI(api_key='Your API Key')

# ===== Structured Outputs 스키마 =====
SCHEMA = {
    "name": "FinanceSentimentBatch",
    "schema": {
        "type": "array",
        "items": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "idx": {"type": "integer", "minimum": 0},
                "domain_label": {"type": "string"},
                "probs": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "positive": {"type": "number", "minimum": 0},
                        "neutral":  {"type": "number", "minimum": 0},
                        "negative": {"type": "number", "minimum": 0}
                    },
                    "required": ["positive", "neutral", "negative"]
                },
                "sentiment": {"type": "string", "enum": ["positive", "neutral", "negative"]},
                "risk_orientation": {"type": "string", "enum": ["positive", "neutral", "negative"]},
                "rationale": {"type": "string"}
            },
            "required": ["idx", "domain_label", "probs", "sentiment", "risk_orientation"]
        }
    },
    "strict": True
}

SYSTEM_MSG = (
    "You are a financial sentiment and risk rater. "
    "For each input item (text with a domain_label), do:\n"
    "1) Produce sentiment probabilities for {positive, neutral, negative} as real numbers in [0,1] that roughly sum to 1.\n"
    "2) sentiment = argmax(probs).\n"
    "3) risk_orientation from the domain perspective:\n"
    "   - positive: information likely REDUCES risk for that domain (mitigation, improvement, buffers, hedges, stronger liquidity/profit/credit metrics, etc.)\n"
    "   - negative: information likely INCREASES risk (deterioration, leverage up, liquidity squeeze, covenant risk, credit events, volatility exposure, etc.)\n"
    "   - neutral: unclear/mixed/no material risk implication.\n"
    "Return only JSON following the provided schema."
)

USER_TEMPLATE = """Batch items:
{items}

Guidelines:
- Keep 'rationale' concise (<= 2 sentences).
- If text is purely factual without directionality, prefer 'neutral' with balanced probs.
- Use decimals (e.g., 0.73) not percentages.
"""

# ===== 유틸 =====
def _normalize_probs(p: Dict[str, float]) -> Dict[str, float]:
    arr = np.array([
        max(float(p.get("positive", 0)), 0.0),
        max(float(p.get("neutral",  0)), 0.0),
        max(float(p.get("negative", 0)), 0.0)
    ], dtype=float)
    s = float(arr.sum())
    if not np.isfinite(s) or s <= 0:
        arr[:] = 1.0/3.0
    else:
        arr /= s
    return {"positive": float(arr[0]), "neutral": float(arr[1]), "negative": float(arr[2])}

def _to_items_from_domain_dict(data: Dict[str, List[str]]) -> Tuple[List[Dict], List[Tuple[int, str, str]]]:
    """
    Dict[str, List[str]] -> (items_for_prompt, idx_map)
    idx_map: [(idx, domain_label, text)]
    """
    items, idx_map = [], []
    idx = 0
    for domain_label, texts in data.items():
        for t in texts:
            t = (t or "").strip()
            # 빈 문자열은 제외하여 모델 응답 누락 가능성 축소
            if not t:
                continue
            items.append({"idx": idx, "domain_label": str(domain_label), "text": t})
            idx_map.append((idx, str(domain_label), t))
            idx += 1
    return items, idx_map

def _chunk(seq, size):
    for i in range(0, len(seq), size):
        yield seq[i:i+size]

# ===== 평탄화 유틸 =====
def _flatten_domain_texts(data: Dict[str, List[str]]) -> List[Tuple[str, str]]:
    """
    Preserve the same iteration order used by _to_items_from_domain_dict.
    Returns a flat list of (domain_label, text).
    """
    flat: List[Tuple[str, str]] = []
    for domain_label, texts in data.items():
        for t in texts:
            flat.append((str(domain_label), (t or "").strip()))
    return flat

# ===== 메인 함수 =====
def classify_finance_sentiment_by_domain(
    domain_texts: Dict[str, List[str]],
    model: str = "gpt-4o-mini",
    temperature: float = 0.0,
    batch_size: int = 100,
    scope: str = "text"
) -> pd.DataFrame:
    """
    입력: {'시장': ['...','...'], '유동성': [...], '레버리지': [...], '수익성': [...], '신용': [...], 'None': [...]}
    출력: DataFrame
        columns = ["idx","domain_label","text","p_positive","p_neutral","p_negative","sentiment","risk_orientation","rationale"]
    """
    items_all, idx_map_all = _to_items_from_domain_dict(domain_texts)
    if not items_all:
        return pd.DataFrame(columns=[
            "idx","domain_label","text","p_positive","p_neutral","p_negative","sentiment","risk_orientation","rationale"
        ])

    rows = []
    # 배치 호출
    for batch_items in _chunk(items_all, batch_size):
        formatted = json.dumps(batch_items, ensure_ascii=False, indent=2)
        user_prompt = USER_TEMPLATE.format(items=formatted) + f"""

STRICT REQUIREMENTS:
- Return a JSON array with EXACTLY {len(batch_items)} objects.
- Each object MUST include the same 'idx' you received (no reordering, no skipping).
- Do NOT merge, drop, or create extra items. Length must match 1:1.
"""

        if scope == "domain":
            system_msg = (
                "You are a financial sentiment and risk rater. "
                "For each input item (text with a domain_label), produce probabilities for {positive, neutral, negative} "
                "WITH RESPECT TO THE GIVEN DOMAIN (domain_label). Interpret 'positive' as information that likely REDUCES risk in that domain, "
                "'negative' as information that likely INCREASES risk in that domain, and 'neutral' as unclear/mixed/no material implication. "
                "Return JSON for the provided schema; probs must be real numbers in [0,1] and roughly sum to 1. "
                "Also include risk_orientation consistent with the domain-based interpretation."
            )
        else:
            system_msg = (
                "You are a financial sentiment and risk rater. "
                "For each input item (text with a domain_label), produce sentiment probabilities for {positive, neutral, negative} "
                "based on the TEXT'S GENERAL SENTIMENT (use the domain label only as context, not the evaluation target). "
                "Return JSON for the provided schema; probs must be real numbers in [0,1] and roughly sum to 1. "
                "Additionally provide risk_orientation from the domain perspective."
            )

        completion = client.chat.completions.create(
            model=model,
            temperature=temperature,
            messages=[
                {"role": "system", "content": system_msg},
                {"role": "user", "content": user_prompt}
            ],
            # Older SDKs support only {"type":"json_object"} here, not JSON Schema.
            response_format={"type": "json_object"},
        )

        # 파싱
        raw = (completion.choices[0].message.content or "").strip()
        try:
            parsed = json.loads(raw)
            # The model may return either a list (desired) or an object with a single top-level key.
            # Normalize to a list for downstream processing.
            if isinstance(parsed, dict):
                first_array = next((v for v in parsed.values() if isinstance(v, list)), [])
                parsed = first_array
            assert isinstance(parsed, list)
        except Exception:
            parsed = []

        # === 누락 보정: 입력 idx를 기준으로 결과를 강제 정렬/보정 ===
        expected_idxs = [it["idx"] for it in batch_items]
        records_by_idx = {}

        # 유효 응답만 취합
        for it in (parsed if isinstance(parsed, list) else []):
            idx = it.get("idx")
            if idx in expected_idxs:
                probs_norm = _normalize_probs(it.get("probs", {}))
                arr = np.array([probs_norm["positive"], probs_norm["neutral"], probs_norm["negative"]], dtype=float)
                sentiment_norm = ["positive","neutral","negative"][int(np.argmax(arr))]
                records_by_idx[idx] = {
                    "idx": idx,
                    "domain_label": it.get("domain_label", "None"),
                    "probs": probs_norm,
                    "sentiment": sentiment_norm,
                    "risk_orientation": it.get("risk_orientation", "neutral"),
                    "rationale": (it.get("rationale") or "").strip()
                }

        # 누락된 idx는 중립 placeholder로 채움
        for idx_item in expected_idxs:
            if idx_item not in records_by_idx:
                dom = next((x["domain_label"] for x in batch_items if x["idx"] == idx_item), "None")
                records_by_idx[idx_item] = {
                    "idx": idx_item,
                    "domain_label": dom,
                    "probs": {"positive": 1/3, "neutral": 1/3, "negative": 1/3},
                    "sentiment": "neutral",
                    "risk_orientation": "neutral",
                    "rationale": "Auto-filled due to model response gap."
                }

        # rows 추가는 expected_idxs 순서대로 수행하여 안정적 정렬 보장
        for idx_item in expected_idxs:
            r = records_by_idx[idx_item]
            text = ""
            if isinstance(idx_item, int) and 0 <= idx_item < len(items_all):
                text = items_all[idx_item]["text"]

            rows.append({
                "idx": idx_item,
                "domain_label": r["domain_label"],
                "text": text,
                "p_positive": r["probs"]["positive"],
                "p_neutral":  r["probs"]["neutral"],
                "p_negative": r["probs"]["negative"],
                "sentiment": r["sentiment"],
                "risk_orientation": r["risk_orientation"],
                "rationale": r["rationale"]
            })

    df = pd.DataFrame(rows).sort_values("idx").reset_index(drop=True)

    # 수치 검증(합=1 보정; 부동소수점 오차 보완)
    if not df.empty:
        s = df[["p_positive","p_neutral","p_negative"]].sum(axis=1).replace(0, np.nan)
        df[["p_positive","p_neutral","p_negative"]] = df[["p_positive","p_neutral","p_negative"]].div(s, axis=0).fillna(1/3)

    return df

# ===== Bilingual 감성 분석 =====
def classify_finance_sentiment_bilingual(
    kor_domain_texts: Dict[str, List[str]],
    eng_domain_texts: Dict[str, List[str]],
    model: str = "gpt-4o-mini",
    temperature: float = 0.0,
    batch_size: int = 100,
    scope: str = "domain"
) -> pd.DataFrame:
    """
    한국어/영어 동일 구조의 dict를 받아 감성분석은 영어 텍스트로 수행하고,
    최종 결과는 다음 컬럼으로 반환:
    ['도메인','한국어','영어','긍정확률','부정확률','중립확률','최종감성']
    """
    # 키셋 동일성 체크 (느슨 검증)
    if set(kor_domain_texts.keys()) != set(eng_domain_texts.keys()):
        raise ValueError("kor_domain_texts와 eng_domain_texts의 도메인 키가 다릅니다.")

    # 평탄화하여 순서 동기화 (dict 보존 순서 기준)
    kor_flat = _flatten_domain_texts(kor_domain_texts)
    eng_flat = _flatten_domain_texts(eng_domain_texts)
    if len(kor_flat) != len(eng_flat):
        raise ValueError("한국어/영어 문장 수가 일치하지 않습니다. 각 도메인별 항목 개수를 확인하세요.")

    # 영어 텍스트 기준 감성 분석
    df_eng = classify_finance_sentiment_by_domain(
        eng_domain_texts, model=model, temperature=temperature, batch_size=batch_size, scope=scope
    )
    # 안전장치: 길이와 idx 정렬 보장
    df_eng = df_eng.sort_values("idx").reset_index(drop=True)

    # 최종 DF 구성
    domain_labels = [d for d, _ in kor_flat]
    kor_texts = [t for _, t in kor_flat]
    eng_texts = [t for _, t in eng_flat]
    if len(df_eng) != len(eng_texts):
        raise RuntimeError("분석 결과 수와 입력 문장 수가 일치하지 않습니다.")

    # 한국어 컬럼명으로 매핑 및 최종 감성 산출
    out = pd.DataFrame({
        "도메인": domain_labels,
        "한국어": kor_texts,
        "영어": eng_texts,
        "긍정확률": df_eng["p_positive"].astype(float),
        "부정확률": df_eng["p_negative"].astype(float),
        "중립확률": df_eng["p_neutral"].astype(float),
    })
    # 최종 감성: 세 확률 중 최대값의 레이블 (한국어)
    # 주의: 비교 순서는 '긍정, 중립, 부정'으로 지정
    probs = out[["긍정확률","중립확률","부정확률"]].to_numpy(dtype=float)
    argmax_idx = np.argmax(probs, axis=1)
    label_map = {0: "긍정", 1: "중립", 2: "부정"}
    out["최종감성"] = [label_map[i] for i in argmax_idx]

    return out

# ===== Bilingual (Dual) 감성 분석: 한/영 모두 분석 =====
def classify_finance_sentiment_bilingual_dual(
    kor_domain_texts: Dict[str, List[str]],
    eng_domain_texts: Dict[str, List[str]],
    model: str = "gpt-4o-mini",
    temperature: float = 0.0,
    batch_size: int = 100,
    scope: str = "domain"
) -> pd.DataFrame:
    """
    한국어와 영어 텍스트 모두에 대해 감성분석을 수행하고 병렬 비교 결과를 반환합니다.
    반환 컬럼:
    ['도메인','한국어','영어',
     '한국어_긍정','한국어_부정','한국어_중립','한국어_최종감성',
     '영어_긍정','영어_부정','영어_중립','영어_최종감성']
    """
    # 구조 동등성(키셋) 검사
    if set(kor_domain_texts.keys()) != set(eng_domain_texts.keys()):
        raise ValueError("kor_domain_texts와 eng_domain_texts의 도메인 키가 다릅니다.")

    # 각각 감성분석 실행
    df_kor = classify_finance_sentiment_by_domain(
        kor_domain_texts, model=model, temperature=temperature, batch_size=batch_size, scope=scope
    ).sort_values("idx").reset_index(drop=True)
    df_eng = classify_finance_sentiment_by_domain(
        eng_domain_texts, model=model, temperature=temperature, batch_size=batch_size, scope=scope
    ).sort_values("idx").reset_index(drop=True)

    if len(df_kor) != len(df_eng):
        raise RuntimeError("한글/영문 분석 결과 길이가 일치하지 않습니다.")

    # idx 기준 병합 (동일한 구조/순서를 가정)
    merged = pd.merge(df_kor, df_eng, on="idx", suffixes=("_kor", "_eng"))

    # 최종 병렬 비교 DF 구성
    out = pd.DataFrame({
        "도메인": merged["domain_label_kor"],
        "한국어": merged["text_kor"],
        "영어": merged["text_eng"],
        "한국어_긍정": merged["p_positive_kor"].astype(float),
        "한국어_부정": merged["p_negative_kor"].astype(float),
        "한국어_중립": merged["p_neutral_kor"].astype(float),
        "한국어_최종감성": merged["sentiment_kor"],
        "영어_긍정": merged["p_positive_eng"].astype(float),
        "영어_부정": merged["p_negative_eng"].astype(float),
        "영어_중립": merged["p_neutral_eng"].astype(float),
        "영어_최종감성": merged["sentiment_eng"],
    })
    return out

#%%
# ===== 사용 예시 (bilingual) =====
if __name__ == "__main__":
    save_path = '../../data/domain_sentiment_prob'
    folder_path = '../../data/translate_gpt_final'
    if not os.path.exists(save_path):
        os.makedirs(save_path)
    for YEAR in range(2019, 2024):
        print('-'*20, YEAR, '-'*20)
        ENG_PATH = Path(f'{folder_path}/{YEAR}_riskmap_eng.json')
        KOR_PATH = Path(f'{folder_path}/{YEAR}_riskmap_kor.json')

        eng_data = json.loads(ENG_PATH.read_text(encoding='utf-8'))
        kor_data = json.loads(KOR_PATH.read_text(encoding='utf-8'))

        # 한/영 모두 감성 분석
        df = classify_finance_sentiment_bilingual_dual(
            kor_domain_texts=kor_data,
            eng_domain_texts=eng_data,
            model="gpt-4o-mini",
            temperature=0.0,
            batch_size=100,
            scope="domain"
        )
        label_ls = []
        for key, value in kor_data.items():
            label_ = [key] * len(value)
            label_ls.extend(label_)
        test_df = df.copy()
        test_df['도메인'] = label_ls
        
        # 보기 좋게
        with pd.option_context("display.max_colwidth", 120):
            print(test_df.head(20).to_string(index=False))

        test_df.to_csv(f'{save_path}/{YEAR}_domain_sentiment_prob.csv', index=False)

