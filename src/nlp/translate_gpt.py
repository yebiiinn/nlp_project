#%%
import os
import json
from pathlib import Path
from openai import OpenAI

# 1. OpenAI API 키 설정
# (환경변수에 설정해 두는 게 안전합니다: export OPENAI_API_KEY="your_api_key_here")
client = OpenAI(api_key='your API Key')

# ✅ 번역 함수
def translate_text(text: str) -> str:
    response = client.chat.completions.create(
        model="gpt-4o-mini",  # 비용/품질 균형. 필요시 gpt-4o로 변경 가능
        messages=[
            {"role": "system", "content": "You are a professional translator specialized in financial/accounting IFRS/K-IFRS terminology. Translate Korean sentences into precise English for financial reporting context."},
            {"role": "user", "content": text}
        ]
    )
    return response.choices[0].message.content.strip()

#%%
# ✅ JSON 번역 처리(TEST)
with open("../../data/risk_sentence_mapping/2014_risk.json", "r", encoding="utf-8") as f:
    data = json.load(f)
print(data)

# %%
folder_path = '../../data/risk_sentence_mapping/'
SAVE_PATH = '../../data/translate_gpt_final'
if not os.path.exists(SAVE_PATH):
    os.makedirs(SAVE_PATH)

files = os.listdir(folder_path)
files.sort()
#%%
for path in files:
    print(f"Processing {path} ...")
    risk_json = json.loads(Path(folder_path+path).read_text(encoding='utf-8'))
    risk_dict = {'시장':[], '수익성':[], '레버리지':[], '유동성':[], '신용':[]}
    risk_translate_dict = {'시장':[], '수익성':[], '레버리지':[], '유동성':[], '신용':[]}

    year = risk_json['year']
    for dict in risk_json['items']:
        if dict['labels'] == ['None']: continue
        kor = dict['sentence']
        eng = translate_text(dict['sentence'])
        for label in dict['labels']:
            risk_dict[label].append(kor)
            risk_translate_dict[label].append(eng)

    with open(f'{SAVE_PATH}/{year}_riskmap_kor.json', 'w', encoding='utf-8') as f:
        json.dump(risk_dict, f, ensure_ascii=False)
    
    with open(f'{SAVE_PATH}/{year}_riskmap_eng.json', 'w', encoding='utf-8') as f:
        json.dump(risk_translate_dict, f, ensure_ascii=False)

    print(f"Saved {SAVE_PATH}/{year}_riskmap_eng.json")
# %%
