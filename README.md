# Audit Report Notes Pipeline

본 프로젝트는 감사보고서 HTML 파일을 파싱하여 **보고서, 본문, 주석, 재무제표** 스키마를 구축합니다.  

---

## 📂 데이터베이스 스키마 개요

- **보고서 스키마**
  - 보고서 ID
  - 원본 파일 경로
  - 감사 법인
  - (FK) 본문, 주석, 재무제표 스키마와 연결

- **본문 스키마**
  - 본문 ID
  - 보고서 ID (FK)
  - 섹션 이름
  - JSON 파일 경로

- **주석 스키마**
  - 주석 ID
  - 보고서 ID (FK)
  - JSON 경로
  - CSV 경로
  - 통화 단위
  - 단위 표시

- **재무제표 스키마**
  - 재무제표 ID
  - 보고서 ID (FK)
  - 재무제표 유형
  - 통화 단위
  - 단위 표시


---

## "주석" 섹션 주요 스크립트

### 1. `html_parser.py`
- 감사보고서 HTML에서 “주석” 섹션을 탐색
- 계층형 노트 구조를 파싱 (예: L1: `2`, L2: `2.1`, L3: `가.`, L4: `(1)`)
- 텍스트와 표를 분리하여 추출  
- 저장 로직은 `extract_sections.py`, `extract_tables.py`에서 담당

---

### 2. `extract_sections.py`
- 감사보고서의 “주석” 섹션 텍스트를 파싱
- 결과를 `processed/jsons/{year}/notes.json` 으로 저장  

**실행 예시**
```bash
python -m src.data_processing.extract_sections --year {연도}
```
---

### 3. `extract_sections.py`
- 감사보고서의 "주석" 섹션 표 추출
- 각 표를 csv로 저장
- 추출된 표를 notes.json의 트리에 연결

**실행 예시**
```bash
python -m src.data_processing.extract_tables --year {연도}
```

---

### 4. `meta_linker.py`
- notes.json의 tables 목록을 순회
- csv 1개당 note_meta.csv의 행 1개 작성
- 주요 컬럼
    - json : notes.json 경로 (프로젝트 루트 기준 상대경로)
    - table : csv 결오
    - note_id : 1부터 순차 부여

**실행 예시**
```bash
python -m src.data_processing.meta_linker --year {연도}
```

---

## 일괄 실행
### 1. `run.py`
- run.py를 실행하면 data/raw 디렉토리에 있는 모든 연도의 감사보고서에 대해 아래 작업이 순차적으로 수행됨 :
    1. html_parser
    2. extract_sections
    3. extract_tables
    4. meta_linker