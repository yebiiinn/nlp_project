#%%
import torch
from transformers import pipeline
import os
import json
from pathlib import Path


#%%
model_name = "facebook/nllb-200-distilled-600M"

translator = pipeline(
    task="translation",
    model=model_name,
    tokenizer=model_name,
    # NLLB 전용: 원문/타깃 언어 코드
    src_lang="kor_Hang",
    tgt_lang="eng_Latn",
    # 큰 모델 안전 로드(메타 텐서 회피 + 자동 디바이스 배치)
    model_kwargs={"device_map": "auto", "torch_dtype": "auto", "low_cpu_mem_usage": True},
)

#%%
folder_path = '../../data/risk_sentence_mapping/'
SAVE_PATH = '../../data/translate_nllb'
if not os.path.exists(SAVE_PATH):
    os.makedirs(SAVE_PATH)
#%%
files = os.listdir(folder_path)
print(files)
files = []
for i in range(2014, 2025):
    files.append(f'{i}_risk.json')
print(files)
#%%
for path in files:
    print(f"Processing {path} ...")
    risk_json = json.loads(Path(folder_path+path).read_text(encoding='utf-8'))
    risk_dict = {'시장':[], '수익성':[], '레버리지':[], '유동성':[], '신용':[], 'None':[]}
    year = risk_json['year']
    for dict in risk_json['items']:
        for label in dict['labels']:
            risk_dict[label].append(dict['sentence'])

    with open(f'{SAVE_PATH}/{year}_riskmap_kor.json', 'w', encoding='utf-8') as f:
        json.dump(risk_dict, f, ensure_ascii=False)

    risk_translate_dict = {}
    for key in risk_dict:
        print(f"  Translating category '{key}' with {len(risk_dict[key])} sentences...")
        trans = translator(risk_dict[key], batch_size=16, truncation=True, max_new_tokens=256, num_beams=4, no_repeat_ngram_size=3)
        risk_translate_dict[key] = [r["translation_text"] for r in trans]
        print(f"  Done '{key}'")

    with open(f'{SAVE_PATH}/{year}_riskmap_eng.json', 'w', encoding='utf-8') as f:
        json.dump(risk_translate_dict, f, ensure_ascii=False)
    print(f"Saved {SAVE_PATH}/{year}_riskmap_eng.json")
# %%
