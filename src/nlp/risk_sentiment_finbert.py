#%%
import torch
from transformers import AutoTokenizer, AutoModelForSequenceClassification
import os
import json
from pathlib import Path
from torch.nn import functional as F
import numpy as np
import pandas as pd

# %%
# FinBERT 모델 및 토크나이저 불러오기
model_name = "ProsusAI/finbert"
tokenizer = AutoTokenizer.from_pretrained(model_name)
finbert_model = AutoModelForSequenceClassification.from_pretrained(model_name, cache_dir=None, num_labels=3)
finbert_model.eval()

#%%
SAVE_PATH = '../../data/sentiment_prob_finbert'
folder_path = '../../data/translate_gpt_final'
if not os.path.exists(SAVE_PATH):
    os.makedirs(SAVE_PATH)

#%%
for year in range(2014, 2025):
    risk_json_eng = json.loads(Path(f'{folder_path}/{year}_riskmap_eng.json').read_text(encoding='utf-8'))
    risk_json_kor = json.loads(Path(f'{folder_path}/{year}_riskmap_kor.json').read_text(encoding='utf-8'))

    sent_dict = {}
    for key in risk_json_eng:
        if key == 'None': continue
        text = risk_json_eng[key]
        inputs = tokenizer(text, padding=True, truncation=True, return_tensors="pt")
        # 3. 모델 예측 실행
        with torch.no_grad():
            outputs = finbert_model(**inputs)
        # 4. 결과 해석
        logits = outputs.logits
        probs = F.softmax(logits, dim=1).squeeze().tolist()
        sent_dict[key] = probs

    dfs = []
    for key in risk_json_eng:
        if key == 'None': continue
        df = pd.DataFrame({
            "eng": risk_json_eng[key],
            "kor": risk_json_kor[key],
            "positive": [p[0] for p in sent_dict[key]],
            "negative": [p[1] for p in sent_dict[key]],
            "neutral": [p[2] for p in sent_dict[key]],
        })
        df["risk"] = key
        dfs.append(df)
    final_df = pd.concat(dfs, ignore_index=True)
    final_df["label"] = final_df[["positive", "negative", "neutral"]].idxmax(axis=1)
    
    final_df.to_csv(Path(f'{SAVE_PATH}/{year}_sentiment_prob.csv'), index=False)
#%%