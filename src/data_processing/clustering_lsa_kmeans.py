'''
토픽이 더 또렷해지도록 고빈도 상투어 억제
n-gram 활성화, SVD 차원 살짝↑, KMeans 안정화
'''

# %%
import os, re, json, glob, unicodedata
from collections import Counter, defaultdict
from typing import List, Dict, Any, Tuple

import numpy as np
import pandas as pd

# 기본 경로
BASE_DIR = "data/processed/jsons/2024"
OUT_DIR = "clustering/clusters_lsa"
os.makedirs(OUT_DIR, exist_ok=True)

# %%
# 간단 토큰화 
TOKEN_PATTERN = re.compile(r"[가-힣A-Za-z0-9]{2,}") # 2글자 이상 연속된 문자열을 단어로 간주 
KOREAN_STOPWORDS = set("""
있습니다 회사는 또는 대해 등의 등을 통해 회사의 회사가 것입니다 같습니다 현재 보고기간종료일 
다음과 따라 있으며 따른 경우 등으로 하고 그리고 등이 대부분 그러한 이며 다음 것이 참조 이때 
이로 감사 회계 보고서 기준 의견 단락 데에는 하는 예로 등에 비롯해 또한 모두 위해 대부분의 
동안 모든 인하여 추가로 있고 하지만 위하여 에게 위한 역사적 이에 중에 등과 이는 하기 수준에서 
있어 보다 대해서는 계속 다만 한다는 점을 제공하고 년입니다 그에 기타사항 곱한 요약 경과 것을 
기타의 대해서만 이미 가지므로 다시 상당히 인한 시의 의한 
""".split())

def simple_tokenize(text: str) -> List[str]:
    toks = TOKEN_PATTERN.findall(text or "")
    toks = [t.lower() for t in toks]
    toks = [t for t in toks if t not in KOREAN_STOPWORDS and not t.isdigit()]
    return toks

# JSON 로딩 / 텍스트 추출
def _read_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)

def _extract_text_from_notes_json(obj: Dict[str, Any]) -> List[str]:
    out = []
    def walk(note):
        for b in note.get("blocks", []):
            if isinstance(b, dict) and b.get("type") == "paragraph":
                t = b.get("text", "")
                if t: out.append(t)
        for sn in note.get("subnotes", []):
            walk(sn)
    for note in obj.get("notes", []):
        walk(note)
    return out

def _extract_text_from_sections_json(obj: Dict[str, Any]) -> List[str]:
    texts = []
    for s in obj.get("sections", []):
        c = s.get("content", "")
        if c: texts.append(c)
    return texts

def load_corpus_from_dir(base_dir: str) -> List[str]:
    docs = []
    for jp in sorted(glob.glob(os.path.join(base_dir, "*.json"))):
        try:
            data = _read_json(jp)
        except Exception as e:
            print(f"[WARN] JSON 읽기 실패: {jp} ({e})"); continue
        if "notes" in data:    docs.extend(_extract_text_from_notes_json(data))
        if "sections" in data: docs.extend(_extract_text_from_sections_json(data))
    out = []
    for d in docs:
        d = unicodedata.normalize("NFC", d)
        d = re.sub(r"\s+", " ", d).strip()
        if d: out.append(d)
    return out

# %%
# === LSA(TruncatedSVD) + K-Means ===
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.decomposition import TruncatedSVD
from sklearn.preprocessing import normalize
from sklearn.cluster import KMeans
from sklearn.metrics import silhouette_score
import numpy as np
from collections import Counter

def cluster_lsa_kmeans(
    docs: List[str],
    # --- TF-IDF ---
    min_df: int = 3,
    max_df: float = 0.20,          # (옵션 A 권장 기본) 상투어 억제
    ngram_range: Tuple[int,int] = (1,2),
    top_terms: int = 20000,
    sublinear_tf: bool = True,
    # --- LSA ---
    n_components: int | None = None,     # None이면 설명분산으로 자동 선택
    svd_explain: float = 0.85,           # 누적설명분산 목표
    svd_power_iter: int = 5,
    sigma_power: float = 0.5,            # Σ^α
    # --- KMeans ---
    n_clusters: int = 20,
    auto_k: bool = True,
    k_min: int = 8,
    k_max: int = 40,
    n_init: int = 40,
    max_iter: int = 1000,
    random_state: int = 42,
    min_cluster_size: int = 3,
    # --- Refine ---
    refine: bool = True,
    outlier_cosine_thresh: float = 0.35,  # 중심과 코사인 유사도 임계치
):
    # 1) TF-IDF
    vectorizer = TfidfVectorizer(
        tokenizer=simple_tokenize,
        preprocessor=None,
        token_pattern=None,
        min_df=min_df,
        max_df=max_df,
        max_features=max(5000, top_terms),
        ngram_range=ngram_range,
        norm="l2",
        sublinear_tf=sublinear_tf,
    )
    X = vectorizer.fit_transform(docs)  # (n_docs, n_terms)
    terms_all = np.array(vectorizer.get_feature_names_out())
    # 빈도 상위 top_terms로 줄이기(이미 max_features로 줄었지만 안전차)
    df = np.asarray((X > 0).sum(axis=0)).ravel()
    order = np.argsort(-df)
    keep = order[:min(top_terms, len(terms_all))]
    X = X[:, keep]
    terms = terms_all[keep]
    df_sel = df[keep]

    # 2) LSA (문서×단어)
    max_k = max(2, min(X.shape[0]-1, X.shape[1]-1, 500))
    if n_components is None:
        # 설명분산 비율 기반 자동 선택
        svd_probe = TruncatedSVD(n_components=min(256, max_k), random_state=random_state, n_iter=svd_power_iter)
        X_proj = svd_probe.fit_transform(X)
        csum = np.cumsum(svd_probe.explained_variance_ratio_)
        k_auto = int(np.searchsorted(csum, svd_explain)) + 1
        n_comp = min(max(50, k_auto), max_k)  # 하한 50, 상한 max_k
    else:
        n_comp = min(max(2, n_components), max_k)

    svd = TruncatedSVD(n_components=n_comp, random_state=random_state, n_iter=svd_power_iter)
    svd.fit(X)
    V = svd.components_.T                        # (n_terms, k)
    Sigma = svd.singular_values_                 # (k,)
    # Σ^α 스케일
    if sigma_power != 1.0:
        Sigma_alpha = Sigma ** sigma_power
    else:
        Sigma_alpha = Sigma
    term_lsa = V * Sigma_alpha                   # (n_terms, k)
    term_lsa = normalize(term_lsa, norm="l2", copy=False)

    # 3) K 선택
    def run_kmeans(k:int):
        km = KMeans(n_clusters=k, init="k-means++", n_init=n_init, max_iter=max_iter, random_state=random_state)
        labels_k = km.fit_predict(term_lsa)
        score = -1.0
        if len(set(labels_k)) > 1:
            try:
                score = silhouette_score(term_lsa, labels_k, metric="cosine")
            except Exception:
                pass
        return labels_k, score, km.cluster_centers_

    if auto_k:
        best_k, best_score, best_labels, best_centers = None, -1.0, None, None
        k_hi = min(k_max, term_lsa.shape[0]-1)
        for k in range(k_min, max(k_min+1, k_hi+1)):
            labels_k, score_k, centers_k = run_kmeans(k)
            # 실루엣의 "국소 최대"를 채택(과도한 세분화 방지)
            if score_k > best_score:
                best_k, best_score, best_labels, best_centers = k, score_k, labels_k, centers_k
        labels, centers = best_labels, best_centers
        print(f"[LSA+KMeans] auto_k → k={best_k}, silhouette(cosine)={best_score:.4f}")
    else:
        labels, _, centers = run_kmeans(n_clusters)

    # 4) 너무 작은 군집 -1 처리
    cnt = Counter(labels)
    labels = np.array([lab if cnt[lab] >= min_cluster_size else -1 for lab in labels], dtype=int)

    # 5) Refine: 중심과의 코사인 유사도 낮은 항목 -1 처리 후 재학습(선택)
    if refine:
        from sklearn.metrics.pairwise import cosine_similarity
        kept = labels >= 0
        if kept.sum() > 0:
            C = cosine_similarity(term_lsa[kept], centers)
            sim = C[np.arange(C.shape[0]), labels[kept]]
            mask_keep2 = sim >= outlier_cosine_thresh
            # 1차 아웃라이어 제거
            idx_all = np.where(kept)[0]
            drop_idx = idx_all[~mask_keep2]
            labels[drop_idx] = -1

            # 남은 것만 다시 군집
            kept2 = labels >= 0
            if kept2.sum() >= max(k_min, 2):
                term_lsa_kept = term_lsa[kept2]
                k2 = min(best_k if auto_k else n_clusters, term_lsa_kept.shape[0]-1)
                km2 = KMeans(n_clusters=k2, init="k-means++", n_init=n_init, max_iter=max_iter, random_state=random_state)
                new_labels_part = km2.fit_predict(term_lsa_kept)
                # 라벨 재매핑
                labels_new = np.full_like(labels, -1)
                labels_new[np.where(kept2)[0]] = new_labels_part
                labels = labels_new

    return terms, labels, df_sel

# %%
# 말뭉치 불러오기 
docs = load_corpus_from_dir(BASE_DIR)
print(f"문서 개수: {len(docs)}")
print(docs[:3])  # 앞부분 미리보기

# %%
# 1) LSA + KMeans 실행  ← ★ 옵션 A 적용: 실행부 하이퍼파라미터 교체
terms_lsa, labels_lsa, df_lsa = cluster_lsa_kmeans(
    docs,
    # --- TF-IDF ---
    min_df=3,                 # (유지)
    max_df=0.20,              # ★ 상투어 억제
    ngram_range=(1,2),        # ★ 위험 구문 결합
    top_terms=20000,
    sublinear_tf=True,

    # --- LSA ---
    n_components=350,         # ★ 약간 확대
    svd_explain=0.90,         # ★ 설명분산 목표 상향
    sigma_power=0.6,          # ★ 고유값 가중 강화
    svd_power_iter=7,         # ★ 안정화

    # --- KMeans ---
    auto_k=True,
    k_min=10,                 # ★ 큰 토픽 뭉침 방지
    k_max=35,                 # ★ 과세분화 방지
    n_init=100,               # ★ 초기화 반복 늘려 안정화
    max_iter=1000,
    random_state=42,
    min_cluster_size=4,       # ★ 너무 작은 군집 컷

    # --- Refine ---
    refine=True,
    outlier_cosine_thresh=0.30,  # ★ 과도한 -1 방지
)

print("[LSA+KMeans] 결과 미리보기:")
for c in sorted(set(labels_lsa))[:5]:
    if c == -1: continue
    members = [t for t,l in zip(terms_lsa, labels_lsa) if l == c][:15]
    print(f" - cluster {c}: {members}")

# 저장
df_lsa_out = pd.DataFrame({"term": terms_lsa, "cluster": labels_lsa, "df": df_lsa})
lsa_csv = os.path.join(OUT_DIR, "2024_word_clusters_lsa_kmeans.csv")
df_lsa_out.to_csv(lsa_csv, index=False, encoding="utf-8-sig")
print(f"Saved: {lsa_csv}")

# %%
# 클러스터별 파일 저장 유틸 (기존 형식 재사용)
from IPython.display import display

BASE_PER_CLUSTER = os.path.join(OUT_DIR, "per_cluster")
os.makedirs(BASE_PER_CLUSTER, exist_ok=True)

def _build_cluster_frames(df: pd.DataFrame, label: str):
    if "cluster" not in df.columns:
        raise ValueError(f"'{label}' 데이터프레임에 'cluster' 컬럼이 없습니다.")
    d = df.copy()
    d["cluster"] = d["cluster"].astype(int)
    d = d[d["cluster"] >= 0]

    subdir = os.path.join(BASE_PER_CLUSTER, label)
    os.makedirs(subdir, exist_ok=True)

    cluster_to_df = {}
    for cid in sorted(d["cluster"].unique()):
        sub = d[d["cluster"] == cid].copy()
        cluster_to_df[int(cid)] = sub
        out_path = os.path.join(subdir, f"2024_{label}_cluster_{cid}.csv")
        sub.to_csv(out_path, index=False, encoding="utf-8-sig")
    print(f"[{label}] {len(cluster_to_df)}개 클러스터 저장 완료 → {subdir}")
    return cluster_to_df

cluster_to_df_lsa  = _build_cluster_frames(df_lsa_out, label="lsa_kmeans")

# 빠른 미리보기
if cluster_to_df_lsa:
    first_cid = sorted(cluster_to_df_lsa.keys())[0]
    print(f"[LSA] 첫 클러스터 미리보기: {first_cid}")
    print(cluster_to_df_lsa[first_cid].head().to_string(index=False))

# ===== 클러스터 → 위험 카테고리 매핑 & 저장 =====
from collections import Counter, defaultdict

# 1) 카테고리별 키워드 사전 (원하면 자유롭게 추가/수정)
RISK_DICT = {
    "유동성": {"현금흐름","영업활동현금흐름","현금및현금성","유동성","유동자산","유동부채","단기차입","만기","상환","차환"},
    "레버리지": {"부채비율","총부채","자기자본","레버리지","차입금의존도","이자비용","이자보상배율","금융비용","차입금이자","장기차입","사채","대출금","차입계약"},
    "시장": {"외화자산","외화부채","환율","달러","외화표시","외환위험","금리위험","변동금리","고정금리","차입금 금리","금리파생상품","공정가치","시가평가","금융자산평가","주가","재고평가손실","원자재가격"},
    "신용": {"매출채권","연체","회수불능","채권회수","연체율","대손충당금","대손상각비","부실채권","채권손상","손상차손","주요고객","거래처집중","신용위험집중","채무불이행"},
    "KAM": {"재고평가","재고자산","재고손상","재고감모","저가법","감가상각","자산손상","유형자산","사용가능시점","공장라인","매출인식","매출장려금","판촉비용","계약수익","내부회계관리제도","통제미비","추정불확실성","회계추정"},
    "성장성": {"당기순이익","영업이익","계속영업손익","무형자산상각","감가상각","주당순이익","매출액","매출","당기","전기","자산총계","총자산"}
}

# 2) 클러스터별 상위 키워드 뽑기 (df 기준 Top-N)
TOP_N = 30
cluster_terms = defaultdict(list)
for c, sub in df_lsa_out[df_lsa_out["cluster"]>=0].groupby("cluster"):
    top = sub.sort_values("df", ascending=False).head(TOP_N)["term"].tolist()
    cluster_terms[int(c)] = top

# 3) 카테고리 점수 계산 (키워드 교집합 개수 기준)
def score_category(top_terms):
    scores = {}
    sset = set(top_terms)
    for cat, kws in RISK_DICT.items():
        scores[cat] = len(sset & kws)
    # 동점이면 None 리턴해서 '미분류' 처리
    best = max(scores, key=scores.get)
    if scores[best] == 0: 
        return "미분류"
    # 동률 처리
    ties = [k for k,v in scores.items() if v == scores[best]]
    return best if len(ties) == 1 else "미분류"

cluster_label = {cid: score_category(terms) for cid, terms in cluster_terms.items()}

# 4) 라벨 병합 & 저장
df_lsa_out["risk_category"] = df_lsa_out["cluster"].map(cluster_label).fillna("미분류")
label_csv = os.path.join(OUT_DIR, "2024_word_clusters_lsa_kmeans_labeled.csv")
df_lsa_out.to_csv(label_csv, index=False, encoding="utf-8-sig")
print(f"[OK] 라벨 포함 저장: {label_csv}")

# 5) 요약 출력 (카테고리별 대표 키워드)
print("\n=== 카테고리별 대표 키워드 ===")
for cid in sorted(cluster_terms):
    print(f"cluster {cid:>2} → {cluster_label[cid]:<8} | " + ", ".join(cluster_terms[cid][:10]))
