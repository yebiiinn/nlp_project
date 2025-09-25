# 5조_Audit Report Notes Pipeline

본 프로젝트는 감사보고서 HTML 파일을 파싱하여 계층적 노트 구조와 표 데이터를 처리하는 파이프라인을 제공합니다.  

---

## DB Schema

### 1. 보고서 스키마 (report_meta)
이 스키마는 감사보고서의 기본 메타데이터를 저장합니다. 개별 감사보고서에 대한 핵심 정보(고유 ID, 원본 파일 위치, 감사 법인 등)를 담고 있습니다.

- 보고서 ID (report_id): 각 감사보고서를 고유하게 식별하는 기본 키(Primary Key)입니다. 일반적으로 연도를 기준으로 생성되어 '2014', '2015'와 같이 구분합니다.

- 원본 파일 경로 (source_path): 보고서의 원본 HTML 파일이 저장된 위치를 나타냅니다. 나중에 원본 파일에 접근해야 할 때 유용합니다.

- 감사 법인 (audit_firm): 해당 보고서를 감사한 법인명(예: '삼일', '삼정')을 저장합니다.

### 2. 본문 스키마 (sections_meta)
이 스키마는 감사보고서 본문의 주요 섹션들을 저장합니다. '독립된 감사인의 보고서'나 '재무제표'와 같이 보고서를 구성하는 각 섹션의 정보와 해당 데이터가 저장된 위치를 기록합니다.

- 보고서 ID (report_id): 어떤 보고서에 속한 본문 섹션인지 연결하는 외래 키(Foreign Key)입니다.

- 본문 ID (section_id): 각 섹션을 고유하게 식별하는 기본 키(Primary Key)입니다.

- 섹션 이름 (section_name): 섹션의 제목(예: '독립된 감사인의 보고서')을 저장합니다.

- JSON 파일 경로 (json_path): 해당 섹션의 상세 내용이 저장된 JSON 파일의 경로를 나타냅니다.

### 3. 주석 스키마 (note_meta)
이 스키마는 보고서에 포함된 재무제표 주석에 대한 정보를 담고 있습니다. 주석은 재무제표의 특정 항목에 대한 추가 설명을 제공하며, 이 스키마는 각 주석의 고유 ID와 함께 원본 데이터의 위치 등을 기록합니다.

- 주석 ID (note_id): 보고서 내의 특정 주석을 식별하는 기본 키(Primary Key)입니다.

- 테이블 ID (table_id): 주석 내에 포함된 표(테이블)를 식별하는 값입니다.

- 주석 테이블 ID (note_table_id): 재무제표 스키마의 note_table_id와 연결되는 외래 키 (Foreign key)

- JSON 파일 경로 (json_path) : 주석 데이터가 저장된 JSON 파일 경로를 기록합니다.

- CSV 파일 경로 (csv_path): 주석 데이터가 저장된 CSV 파일 경로를 기록합니다.

### 4. 재무제표 스키마 (financial)
이 스키마는 보고서 내의 개별 재무제표에 대한 정보를 담고 있습니다. 예를 들어, 한 보고서에는 재무상태표, 손익계산서, 현금흐름표 등이 포함되는데, 이 스키마는 이들을 각각 구분하고 그 유형을 명시합니다.

- 보고서 ID (report_id): 어떤 보고서에 속한 재무제표인지 연결하는 외래 키(Foreign Key)입니다.

- 재무제표 ID (statement_id): 재무상태표, 손익계산서와 같이 개별 재무제표를 식별하는 기본 키(Primary Key)입니다.

- 유형 (type): 재무제표의 종류(BS: 재무상태표, PL: 손익계산서 등)를 나타냅니다.

- JSON, CSV (json_path , csv_path): 재무제표 데이터가 JSON 또는 CSV 형식으로 저장된 파일 경로를 기록하여, 실제 데이터에 접근할 수 있게 합니다.

### 5. 재무제표 개념 스키마 (financial_concept)
이 스키마는 재무제표에 사용되는 모든 계정 과목 및 개념을 정의합니다. '자산', '유동자산', '매출액' 등 재무보고서의 기본 구성 요소를 체계화하여 데이터의 표준화를 돕습니다. 예를 들어, 회계 항목에 대한 일종의 사전(dictionary) 역할을 합니다.

- concept_id: 각 개념(계정 과목)을 고유하게 식별하는 기본 키(Primary Key)입니다.

- 상위 (parent_id): 계정 과목 간의 계층 구조를 나타냅니다. 예를 들어, '유동자산'의 상위 개념은 '자산'입니다.

- 표준계정명 (standard_name): 계정의 표준 이름을 저장합니다.

- 계정코드 (code): 간소화된 계정 코드 입니다. 

- 재무제표 ID (statement_id): 재무상태표, 손익계산서와 같이 개별 재무제표를 식별하는 외래 키(Foreign Key)입니다.
 
- 비고 (description): 계정에 대한 추가 설명을 포함합니다.

- 축유형 (axis_type) : 행 축과 열 축으로 구분합니다.(예. 자본변동표의 자본금의 경우 '열'에 해당)

- 축라벨 (axis_label) : 축 라벨을 표시합니다. 

### 6. 재무제표 값 스키마 (financial_facts)
이 스키마는 실제 재무제표 데이터의 '값'을 저장합니다. 재무제표에 기재된 숫자들을 개념(concept_id)과 기간(period)에 따라 저장하며, 이는 재무 데이터 분석의 가장 핵심적인 부분입니다.

- fact_id: 모든 재무적 사실 값을 고유하게 식별하는 기본 키(Primary Key)입니다.

- 보고서 ID (report_id), statement_id, concept_id: 어떤 보고서의, 어떤 재무제표의, 어떤 계정 과목에 해당하는 값인지 연결하는 외래 키(Foreign Key)입니다.

- 통화단위 (currency_unit): 통화 단위를 저장합니다. 

- 기간구분 (period): '당기'와 '전기'를 구분합니다.

- 값 (value): 실제 숫자 값을 저장합니다.

- 행/열 ID (row_concept_id, col_concept_id): 행 개념 ID와 열 개념 ID를 보여줍니다. 

### 7. 재무제표 주석 연결 스키마 (financial_fact_notes)
이 스키마는 재무제표 항목과 주석 간의 연결 관계를 정의합니다. 

- financial_fact_notes: 주석 연결을 고유하게 식별하는 기본 키(Primary Key)입니다.

- concept_id: 어떤 재무제표의 과목명인지를 연결하는 외래 키(Foreign Key)입니다.

- 주석테이블ID (note_table_id): 주석 번호를 저장합니다. 
---

## Command Line

### 1. `html_parser.py`
- 감사보고서 HTML에서 섹션을 탐색
- 계층형 노트 구조를 파싱 (예: L1: `2`, L2: `2.1`, L3: `가.`, L4: `(1)`)
- 텍스트와 표를 분리하여 추출  
- 저장 로직은 `extract_sections.py`, `extract_tables.py`에서 담당

---

### 2. `extract_sections.py`
- 감사보고서의 섹션별 텍스트를 파싱
- 결과를 `processed/jsons/{year}/` 에 저장  

---

### 3. `extract_tables.py`, `tables_extractor.py`
- 감사보고서의 섹션별 표 추출
- 각 표를 csv로 저장

---

### 4. `meta_linker.py`
- 감사보고서의 섹션별 메타데이터를 통합하여 csv 파일로 저장

---

## 데이터 파이프라인 실행 안내
### 1. 요구사항
- requirements.txt 설치

``` bash
pip install -r requirements.txt
```

### 2. `main.py` 실행 방법
- **프로젝트 루트**에서 실행
``` bash
python3 -m src.data_processing.main
```

### 3. 실행 시 수행 순서
- main.py를 실행하면 data/raw 디렉토리에 있는 모든 연도의 감사보고서에 대해 아래 작업이 순차적으로 수행됨 :
    1. html_parser : 원본 HTML 파싱
    2. extract_sections : 섹션 및 텍스트 추출
    3. extract_tables : 재무제표 테이블, 주석 테이블 정규화 및 csv 저장
    4. meta_linker : 메타정보 링크 및 인덱스 생성

### 4. 실행 후 저장 결과
- data/processed/jsons/{연도} 폴더에 'financial.json', 'notes.json', 'sections.json' 저장 
- data/processed/tables/{연도} 폴더에 재무제표(financil_*.csv), 주석 table(L1-*.csv) 저장
- data/structured/{연도} 폴더에 'financial_concepts.csv', 'financial_facts.csv', 'financial.csv', 'note_meta.csv', 'report_meta.csv', 'sections_meta.csv' 저장

### 5. 분석
notebooks에 있는 ipynb 파일들은 분석에 사용된 코드임.
