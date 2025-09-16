"""
메타데이터 연결기 모듈
추출된 재무제표 데이터를 스키마에 맞게 연결하고 계층 구조를 설정합니다.
"""

import os
import re
import json
import pandas as pd
from pathlib import Path
from typing import List, Dict, Any, Optional, Tuple
import logging

# 로깅 설정
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

class MetaLinker:
    """메타데이터 연결기 클래스"""
    
    def __init__(self, processed_dir: str = "data/processed", structured_dir: str = "data/structured"):
        self.processed_dir = Path(processed_dir)
        self.structured_dir = Path(structured_dir)
        self.tables_dir = self.processed_dir / "tables"
        
        # 스키마 디렉토리 생성
        self.structured_dir.mkdir(parents=True, exist_ok=True)
        
        # 재무제표 타입 코드 매핑 (긴 이름부터 매칭)
        self.statement_type_codes = {
            '포괄손익계산서': 'OCI',
            '손익계산서': 'PL',
            '재무상태표': 'BS',
            '자본변동표': 'CSE',
            '현금흐름표': 'CF'
        }
        
        # ID 생성 카운터 (전역으로 유지)
        self.statement_id_counter = 1
        self.concept_id_counter = 1
        self.fact_id_counter = 1
        
        # 개념 매핑 딕셔너리 (전역으로 유지)
        self.concept_mapping = {}
        
        # 표준 개념 매핑 (계정명 -> concept_id)
        self.standard_concept_mapping = {}
        
        # 계층 구조 매핑 (계정명 -> parent_account)
        self.hierarchy_mapping = {}
    
    def generate_statement_id(self) -> int:
        """statement_id 생성"""
        current_id = self.statement_id_counter
        self.statement_id_counter += 1
        return current_id
    
    def generate_concept_id(self) -> str:
        """concept_id 생성 (C1000 형식)"""
        concept_id = f"C{self.concept_id_counter:04d}"
        self.concept_id_counter += 1
        return concept_id
    
    def generate_fact_id(self) -> int:
        """fact_id 생성"""
        current_id = self.fact_id_counter
        self.fact_id_counter += 1
        return current_id
    
    def analyze_hierarchy(self, account_names: List[str]) -> Dict[str, str]:
        """계정명 리스트에서 계층 구조 분석"""
        hierarchy = {}
        
        # 계층 구조 패턴 분석
        for i, account in enumerate(account_names):
            account = account.strip()
            if not account:
                continue
            
            # 최상위 항목 (총계, 소계, 부채와자본총계 등)
            if ('총계' in account or '소계' in account or '합계' in account or 
                '부 채 와 자 본 총 계' in account or '자 산 총 계' in account or 
                '부 채 총 계' in account or '자 본 총 계' in account):
                # 최상위 항목은 parent 없음
                hierarchy[account] = None
            
            # 대분류 (Ⅰ., Ⅱ., Ⅲ. 등 - 한글 로마숫자)
            elif re.match(r'^[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]+\.', account):
                # 특정 패턴에 따라 parent 결정
                parent = None
                
                # OCI 특별 처리
                if '당기순이익' in account:
                    # Ⅰ. 당기순이익은 최상위
                    parent = None
                elif '기타포괄손익' in account:
                    # Ⅱ. 기타포괄손익은 최상위
                    parent = None
                elif '총포괄이익' in account:
                    # Ⅲ. 총포괄이익은 최상위
                    parent = None
                # 자산 관련 대분류는 "자 산 총 계"의 자식
                elif ('유동자산' in account or '비유동자산' in account) and '자산' in account:
                    for j in range(i-1, -1, -1):
                        prev_account = account_names[j].strip()
                        if prev_account and '자 산 총 계' in prev_account:
                            parent = prev_account
                            break
                
                # 부채 관련 대분류는 "부 채 총 계"의 자식
                elif ('유동부채' in account or '비유동부채' in account) and '부채' in account:
                    for j in range(i-1, -1, -1):
                        prev_account = account_names[j].strip()
                        if prev_account and '부 채 총 계' in prev_account:
                            parent = prev_account
                            break
                
                # 자본 관련 대분류는 "자 본 총 계"의 자식
                elif ('자본금' in account or '주식발행초과금' in account or 
                      '이익잉여금' in account or '기타자본항목' in account):
                    for j in range(i-1, -1, -1):
                        prev_account = account_names[j].strip()
                        if prev_account and '자 본 총 계' in prev_account:
                            parent = prev_account
                            break
                
                # 기타 대분류는 이전 총계 항목 찾기
                else:
                    for j in range(i-1, -1, -1):
                        prev_account = account_names[j].strip()
                        if prev_account and ('총계' in prev_account or '소계' in prev_account or 
                                           '부 채 와 자 본 총 계' in prev_account):
                            parent = prev_account
                            break
                
                hierarchy[account] = parent
            
            # 중분류 (1., 2., 3. 등)
            elif re.match(r'^\d+\.', account):
                # OCI 특별 처리
                if '순확정급여자산 재측정요소' in account:
                    # 1. 순확정급여자산 재측정요소는 "후속적으로 당기손익으로 재분류되지 않는 포괄손익"의 자식
                    for j in range(i-1, -1, -1):
                        prev_account = account_names[j].strip()
                        if prev_account and '후속적으로 당기손익으로 재분류되지 않는 포괄손익' in prev_account:
                            parent = prev_account
                            break
                elif '매도가능금융자산평가손익' in account:
                    # 1. 매도가능금융자산평가손익은 "후속적으로 당기손익으로 재분류되는 포괄손익"의 자식
                    for j in range(i-1, -1, -1):
                        prev_account = account_names[j].strip()
                        if prev_account and '후속적으로 당기손익으로 재분류되는 포괄손익' in prev_account:
                            parent = prev_account
                            break
                else:
                    # 일반적인 경우: 이전 대분류 찾기 (한글 로마숫자)
                    parent = None
                    for j in range(i-1, -1, -1):
                        prev_account = account_names[j].strip()
                        if prev_account and re.match(r'^[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]+\.', prev_account):
                            parent = prev_account
                            break
                hierarchy[account] = parent
            
            # 소분류나 세부 항목 (가., 나., 다. 등)
            elif re.match(r'^[가나다라마바사아자차카타파하]\.', account):
                # OCI 특별 처리
                if '순확정급여자산 재측정요소' in account:
                    # "후속적으로 당기손익으로 재분류되지 않는 포괄손익"의 자식
                    for j in range(i-1, -1, -1):
                        prev_account = account_names[j].strip()
                        if prev_account and '후속적으로 당기손익으로 재분류되지 않는 포괄손익' in prev_account:
                            parent = prev_account
                            break
                elif '매도가능금융자산평가손익' in account:
                    # "후속적으로 당기손익으로 재분류되는 포괄손익"의 자식
                    for j in range(i-1, -1, -1):
                        prev_account = account_names[j].strip()
                        if prev_account and '후속적으로 당기손익으로 재분류되는 포괄손익' in prev_account:
                            parent = prev_account
                            break
                else:
                    # 일반적인 경우: 이전 중분류나 대분류 찾기
                    parent = None
                    for j in range(i-1, -1, -1):
                        prev_account = account_names[j].strip()
                        if prev_account and (re.match(r'^\d+\.', prev_account) or re.match(r'^[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]+\.', prev_account)):
                            parent = prev_account
                            break
                hierarchy[account] = parent
            
            # 기타 세부 항목들 (총계가 아닌 일반 항목)
            else:
                # OCI 특별 처리
                if '후속적으로 당기손익으로 재분류되지 않는 포괄손익' in account:
                    # "Ⅱ. 기타포괄손익"의 자식
                    for j in range(i-1, -1, -1):
                        prev_account = account_names[j].strip()
                        if prev_account and '기타포괄손익' in prev_account:
                            parent = prev_account
                            break
                elif '후속적으로 당기손익으로 재분류되는 포괄손익' in account:
                    # "Ⅱ. 기타포괄손익"의 자식
                    for j in range(i-1, -1, -1):
                        prev_account = account_names[j].strip()
                        if prev_account and '기타포괄손익' in prev_account:
                            parent = prev_account
                            break
                else:
                    # 일반적인 경우: 이전 중분류, 대분류, 또는 소분류 찾기
                    parent = None
                    for j in range(i-1, -1, -1):
                        prev_account = account_names[j].strip()
                        if prev_account and (re.match(r'^\d+\.', prev_account) or 
                                           re.match(r'^[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]+\.', prev_account) or
                                           re.match(r'^[가나다라마바사아자차카타파하]\.', prev_account)):
                            parent = prev_account
                            break
                hierarchy[account] = parent
        
        return hierarchy
    
    def extract_concepts_from_table(self, csv_file: str, statement_type: str) -> List[Dict[str, Any]]:
        """테이블에서 개념(계정) 추출 및 계층 구조 설정"""
        concepts = []
        
        try:
            df = pd.read_csv(csv_file, encoding='utf-8-sig')
            
            # 계정명 리스트 추출 (첫 번째 컬럼이 계정명)
            account_column = df.columns[0]  # 첫 번째 컬럼 (보통 "과 목")
            account_names = df[account_column].dropna().tolist()
            
            # 계층 구조 분석
            hierarchy = self.analyze_hierarchy(account_names)
            
            for account_name in account_names:
                if not account_name or account_name.strip() == '':
                    continue
                
                account_name = account_name.strip()
                
                # 숫자만 있는 행은 건너뛰기
                if re.match(r'^[\d,\(\)\-\s\.]+$', account_name):
                    continue
                
                # 표준 개념 매핑에서 확인 (계정명으로 통일)
                if account_name in self.standard_concept_mapping:
                    concept_id = self.standard_concept_mapping[account_name]
                else:
                    # 새로운 개념 ID 생성
                    concept_id = self.generate_concept_id()
                    self.standard_concept_mapping[account_name] = concept_id
                
                # 기존 매핑에도 추가
                concept_key = f"{statement_type}_{account_name}"
                self.concept_mapping[concept_key] = concept_id
                
                # parent_id 찾기
                parent_account = hierarchy.get(account_name)
                parent_id = None
                if parent_account and parent_account in self.standard_concept_mapping:
                    parent_id = self.standard_concept_mapping[parent_account]
                
                # 코드 생성 (계정명의 일부 사용)
                code = account_name[:10] if len(account_name) > 10 else account_name
                code = re.sub(r'[^\w가-힣]', '', code)
                
                concept = {
                    'concept_id': concept_id,
                    'parent_id': parent_id,
                    'standard_name': account_name,
                    'code': code,
                    'statement_type': statement_type,
                    'description': None,
                    'axis_type': 'ROW',
                    'axis_label': account_name
                }
                
                concepts.append(concept)
            
            # 자본변동표인 경우 컬럼 개념도 추가
            if statement_type == 'CSE':
                # CSV의 헤더에서 컬럼명 추출 (주석 컬럼 다음부터)
                if len(df.columns) > 2:
                    column_names = df.columns[2:].tolist()
                    for col_name in column_names:
                        if col_name and str(col_name).strip():
                            col_concept_id = self.generate_concept_id()
                            col_concept_name = str(col_name).strip()

                            # 코드 생성 (컬럼명의 일부 사용)
                            col_code = col_concept_name[:10] if len(col_concept_name) > 10 else col_concept_name
                            col_code = re.sub(r'[^\w가-힣]', '', col_code)

                            col_concept = {
                                'concept_id': col_concept_id,
                                'parent_id': None,
                                'standard_name': col_concept_name,
                                'code': col_code,
                                'statement_type': statement_type,
                                'description': f'자본변동표 컬럼: {col_concept_name}',
                                'axis_type': 'COLUMN',
                                'axis_label': col_concept_name
                            }
                            concepts.append(col_concept)
        
        except Exception as e:
            logger.error(f"개념 추출 실패 {csv_file}: {e}")
        
        return concepts
    
    def extract_facts_from_table(self, csv_file: str, year: str, statement_id: int) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """테이블에서 실제 값(facts) 추출"""
        facts = []
        fact_notes = []
        
        try:
            df = pd.read_csv(csv_file, encoding='utf-8-sig')
            
            # 계정명 컬럼 찾기 (첫 번째 컬럼)
            account_column = df.columns[0]
            
            for _, row in df.iterrows():
                account_name = row[account_column]
                if pd.isna(account_name) or account_name.strip() == '':
                    continue
                
                account_name = account_name.strip()
                
                # 숫자만 있는 행은 건너뛰기
                if re.match(r'^[\d,\(\)\-\s\.]+$', account_name):
                    continue
                
                # 개념 ID 찾기 (표준 매핑에서)
                concept_id = self.standard_concept_mapping.get(account_name)
                
                if not concept_id:
                    continue
                
                # 컬럼 구조별 처리
                account_column = df.columns[0]  # 첫 번째 컬럼 (과목)
                note_column = df.columns[1]     # 두 번째 컬럼 (주석)
                
                # 자본변동표인지 확인 (원래 컬럼명이 있는 경우)
                has_equity_structure = any(col in ['자본금', '주식발행초과금', '이익잉여금', '기타자본항목'] for col in df.columns)
                
                if has_equity_structure:
                    # 자본변동표: 원래 컬럼명 유지 (자본금, 주식발행초과금 등)
                    # 모든 컬럼을 당기/전기로 처리 (행 단위로 구분)
                    current_period_cols = df.columns[2:]  # 주석 다음부터 모든 컬럼
                    previous_period_cols = []  # 행 기반으로 구분
                else:
                    # 일반 재무제표: 제 {year}기 당기_1,2 = 당기, 제 {year}기 전기_1,2 = 전기 구조
                    current_period_cols = []
                    previous_period_cols = []
                    
                    # 실제 CSV 구조: 3,4번째 컬럼 = 당기, 5,6번째 컬럼 = 전기
                    # 컬럼 인덱스 기반으로 매핑
                    if len(df.columns) >= 6:
                        # 3번째, 4번째 컬럼 (인덱스 2, 3) = 당기 값
                        current_period_cols = [df.columns[2], df.columns[3]]
                        # 5번째, 6번째 컬럼 (인덱스 4, 5) = 전기 값  
                        previous_period_cols = [df.columns[4], df.columns[5]]
                    
                    logger.info(f"컬럼 매핑 - {csv_file}: 당기컬럼={current_period_cols}, 전기컬럼={previous_period_cols}")
                
                # 재무상태표인지 확인 (statement_id == 4)
                is_balance_sheet = statement_id == 4
                
                if has_equity_structure:
                    # 자본변동표: 행 기반으로 당기/전기 구분
                    # "전기초"부터 "전기말"까지 = 전기, "당기초"부터 "당기말"까지 = 당기
                    # 상태 기반으로 period 추적
                    if '전기초' in account_name:
                        self.current_period = '전기'
                    elif '당기초' in account_name:
                        self.current_period = '당기'
                    
                    # 전기말이나 당기말을 만나면 period 유지
                    if '전기말' in account_name or '당기말' in account_name:
                        pass  # period 유지
                    
                    # 현재 period가 설정되어 있으면 모든 값을 처리
                    if hasattr(self, 'current_period') and self.current_period:
                        for col in current_period_cols:
                            value = row.get(col)
                            # 자본변동표는 값이 있는 것만 저장
                            if pd.notna(value) and value is not None and str(value).strip() and str(value).strip() != '-':
                                note_text = row.get(note_column) if note_column in df.columns else None
                                fact_id = self.generate_fact_id()
                                
                                # 컬럼명에서 col_concept_id 찾기 (자본변동표용)
                                col_concept_id = None
                                if hasattr(self, 'current_concepts_df') and self.current_concepts_df is not None:
                                    matching_concepts = self.current_concepts_df[
                                        (self.current_concepts_df['axis_type'] == 'COLUMN') & 
                                        (self.current_concepts_df['axis_label'] == str(col).strip())
                                    ]
                                    if not matching_concepts.empty:
                                        col_concept_id = matching_concepts.iloc[0]['concept_id']
                                
                                facts.append({
                                    'fact_id': fact_id,
                                    'report_id': year,
                                    'concept_id': concept_id,
                                    'statement_id': statement_id,
                                    'currency_unit': '백만원',
                                    'period': self.current_period,
                                    'value': value,
                                    'row_concept_id': concept_id,
                                    'col_concept_id': col_concept_id
                                })
                                
                                # 주석 연결 테이블 생성
                                if note_text and str(note_text).strip():
                                    note_numbers = re.findall(r'\d+', str(note_text))
                                    for note_num in note_numbers:
                                        fact_notes.append({
                                            'concept_id': concept_id,  # concept_id를 FK로 사용
                                            'note_table_id': note_num
                                        })
                elif is_balance_sheet:
                    # 재무상태표: 컬럼 기반으로 당기/전기 구분
                    # 제 {year}기 당기_1,2 = 당기, 제 {year}기 전기_1,2 = 전기
                    
                    # 당기값 처리 (제 {year}기 당기_1, 당기_2)
                    for current_col in current_period_cols:
                        current_value = row.get(current_col)
                        if pd.notna(current_value) and current_value is not None and str(current_value).strip():
                            note_text = row.get(note_column) if note_column in df.columns else None
                            fact_id = self.generate_fact_id()
                            
                            facts.append({
                                'fact_id': fact_id,
                                'report_id': year,
                                'concept_id': concept_id,
                                'statement_id': statement_id,
                                'currency_unit': '백만원',
                                'period': '당기',
                                'value': current_value,
                                'row_concept_id': concept_id,
                                'col_concept_id': None
                            })
                            
                            # 주석 연결 테이블 생성
                            if note_text and str(note_text).strip():
                                note_numbers = re.findall(r'\d+', str(note_text))
                                for note_num in note_numbers:
                                    fact_notes.append({
                                        'concept_id': concept_id,  # concept_id를 FK로 사용
                                        'note_table_id': note_num
                                    })
                    
                    # 전기값 처리 (제 {year}기 전기_1, 전기_2)
                    for previous_col in previous_period_cols:
                        previous_value = row.get(previous_col)
                        if pd.notna(previous_value) and previous_value is not None and str(previous_value).strip():
                            note_text = row.get(note_column) if note_column in df.columns else None
                            fact_id = self.generate_fact_id()
                            
                            facts.append({
                                'fact_id': fact_id,
                                'report_id': year,
                                'concept_id': concept_id,
                                'statement_id': statement_id,
                                'currency_unit': '백만원',
                                'period': '전기',
                                'value': previous_value,
                                'row_concept_id': concept_id,
                                'col_concept_id': None
                            })
                            
                            # 주석 연결 테이블 생성
                            if note_text and str(note_text).strip():
                                note_numbers = re.findall(r'\d+', str(note_text))
                                for note_num in note_numbers:
                                    fact_notes.append({
                                        'concept_id': concept_id,  # concept_id를 FK로 사용
                                        'note_table_id': note_num
                                    })
                else:
                    # 일반 재무제표: 컬럼 기반으로 당기/전기 구분
                    # 제 {year}기 당기_1,2 = 당기, 제 {year}기 전기_1,2 = 전기
                    
                    # 당기값 처리 (제 {year}기 당기_1, 당기_2)
                    for current_col in current_period_cols:
                        current_value = row.get(current_col)
                        if pd.notna(current_value) and current_value is not None and str(current_value).strip():
                            note_text = row.get(note_column) if note_column in df.columns else None
                            fact_id = self.generate_fact_id()
                            
                            facts.append({
                                'fact_id': fact_id,
                                'report_id': year,
                                'concept_id': concept_id,
                                'statement_id': statement_id,
                                'currency_unit': '백만원',
                                'period': '당기',
                                'value': current_value,
                                'row_concept_id': concept_id,
                                'col_concept_id': None
                            })
                            
                            # 주석 연결 테이블 생성
                            if note_text and str(note_text).strip():
                                note_numbers = re.findall(r'\d+', str(note_text))
                                for note_num in note_numbers:
                                    fact_notes.append({
                                        'concept_id': concept_id,  # concept_id를 FK로 사용
                                        'note_table_id': note_num
                                    })
                    
                    # 전기값 처리 (제 {year}기 전기_1, 전기_2)
                    for previous_col in previous_period_cols:
                        previous_value = row.get(previous_col)
                        if pd.notna(previous_value) and previous_value is not None and str(previous_value).strip():
                            note_text = row.get(note_column) if note_column in df.columns else None
                            fact_id = self.generate_fact_id()
                            
                            facts.append({
                                'fact_id': fact_id,
                                'report_id': year,
                                'concept_id': concept_id,
                                'statement_id': statement_id,
                                'currency_unit': '백만원',
                                'period': '전기',
                                'value': previous_value,
                                'row_concept_id': concept_id,
                                'col_concept_id': None
                            })
                            
                            # 주석 연결 테이블 생성
                            if note_text and str(note_text).strip():
                                note_numbers = re.findall(r'\d+', str(note_text))
                                for note_num in note_numbers:
                                    fact_notes.append({
                                        'concept_id': concept_id,  # concept_id를 FK로 사용
                                        'note_table_id': note_num
                                    })
        
        except Exception as e:
            logger.error(f"팩트 추출 실패 {csv_file}: {e}")
        
        return facts, fact_notes
    
    def remove_duplicate_concepts(self, concepts_df: pd.DataFrame) -> pd.DataFrame:
        """모든 재무제표의 중복 개념 제거 (PK 제외한 전체 컬럼 기준)"""
        if concepts_df.empty:
            return concepts_df
        
        # PK(concept_id)를 제외한 모든 컬럼으로 중복 제거
        columns_to_check = [col for col in concepts_df.columns if col != 'concept_id']
        
        # 중복 제거: PK를 제외한 모든 컬럼이 동일한 행들 중 첫 번째만 유지
        concepts_unique = concepts_df.drop_duplicates(subset=columns_to_check, keep='first')
        
        logger.info(f"중복 제거 완료: {len(concepts_df)} → {len(concepts_unique)} 행")
        
        return concepts_unique
    
    def create_financial_schema(self, year: str, csv_files: List[str]) -> pd.DataFrame:
        """재무제표 스키마 생성"""
        financial_data = []
        
        for csv_file in csv_files:
            file_path = Path(csv_file)
            
            # 파일명에서 재무제표 타입 추출
            filename = file_path.name
            statement_type = None
            for korean_name, code in self.statement_type_codes.items():
                if korean_name in filename:
                    statement_type = code
                    break
            
            if not statement_type:
                continue
            
            # JSON 파일 경로 생성
            json_file = f"jsons/{year}/financial.json"
            
            financial_data.append({
                'report_id': year,
                'statement_id': self.generate_statement_id(),
                'type': statement_type,
                'currency': 'KRW',
                'unit': '백만원',  # 기본값
                'json': json_file,
                'table': f"tables/{year}/{filename}"
            })
        
        return pd.DataFrame(financial_data)
    
    def create_concepts_schema(self, year: str, csv_files: List[str], financial_df: pd.DataFrame = None) -> pd.DataFrame:
        """재무제표 개념 스키마 생성"""
        all_concepts = []
        
        # financial_df가 제공된 경우, statement_type 매핑 생성
        statement_type_mapping = {}
        if financial_df is not None:
            for _, row in financial_df.iterrows():
                table_path = row['table']
                statement_type = row['type']
                statement_type_mapping[table_path] = statement_type
        
        for csv_file in csv_files:
            file_path = Path(csv_file)
            filename = file_path.name
            table_path = f"tables/{year}/{filename}"
            
            # financial_df에서 statement_type 가져오기
            statement_type = None
            if table_path in statement_type_mapping:
                statement_type = statement_type_mapping[table_path]
            else:
                # 백업: 파일명에서 추출
                for korean_name, code in self.statement_type_codes.items():
                    if korean_name in filename:
                        statement_type = code
                        break
            
            if statement_type:
                concepts = self.extract_concepts_from_table(csv_file, statement_type)
                all_concepts.extend(concepts)
        
        return pd.DataFrame(all_concepts)
    
    def create_facts_schema(self, year: str, csv_files: List[str], financial_df: pd.DataFrame, concepts_df: pd.DataFrame = None) -> pd.DataFrame:
        """재무제표 값 스키마 생성"""
        all_facts = []
        all_fact_notes = []  # 주석 연결 테이블용
        
        # concepts_df를 current_concepts_df로 설정 (자본변동표 col_concept_id 매핑용)
        self.current_concepts_df = concepts_df
        
        # statement_id 매핑 생성
        statement_mapping = {}
        for _, row in financial_df.iterrows():
            table_path = row['table']
            statement_id = row['statement_id']
            statement_mapping[table_path] = statement_id
        
        for csv_file in csv_files:
            file_path = Path(csv_file)
            table_path = f"tables/{year}/{file_path.name}"
            
            if table_path in statement_mapping:
                statement_id = statement_mapping[table_path]
                facts, fact_notes = self.extract_facts_from_table(csv_file, year, statement_id)
                all_facts.extend(facts)
                all_fact_notes.extend(fact_notes)
        
        facts_df = pd.DataFrame(all_facts)
        fact_notes_df = pd.DataFrame(all_fact_notes)
        
        # fact_notes_df 중복 제거 및 PK 추가
        if not fact_notes_df.empty:
            # concept_id와 note_table_id가 모두 동일한 중복 행 제거
            fact_notes_df = fact_notes_df.drop_duplicates(subset=['concept_id', 'note_table_id'], keep='first')
            
            # PK 다시 부여 (financial_fact_notes)
            fact_notes_df.reset_index(drop=True, inplace=True)
            fact_notes_df.index = fact_notes_df.index + 1  # 1부터 시작하는 PK
            fact_notes_df.index.name = 'financial_fact_notes'
            fact_notes_df.reset_index(inplace=True)
            
            logger.info(f"fact_notes 중복 제거 완료: {len(all_fact_notes)} → {len(fact_notes_df)} 행")
        else:
            fact_notes_df = pd.DataFrame(columns=['financial_fact_notes', 'concept_id', 'note_table_id'])
        
        return facts_df, fact_notes_df
    
    def process_year(self, year: str) -> Dict[str, pd.DataFrame]:
        """특정 연도의 메타데이터 처리"""
        logger.info(f"메타데이터 처리 중: {year}년")
        
        # 상태 초기화 (연도별로 독립적으로 처리)
        if hasattr(self, 'current_period'):
            delattr(self, 'current_period')
        
        # 연도별 디렉토리 생성
        year_dir = self.structured_dir / "tables" / year
        year_dir.mkdir(parents=True, exist_ok=True)
        
        # 해당 연도의 CSV 파일 목록 가져오기
        year_tables_dir = self.tables_dir / year
        if not year_tables_dir.exists():
            logger.warning(f"{year}년 테이블 디렉토리가 존재하지 않습니다: {year_tables_dir}")
            return {}
        
        csv_files = list(year_tables_dir.glob("financial_*.csv"))
        csv_file_paths = [str(f) for f in csv_files]
        
        if not csv_file_paths:
            logger.warning(f"{year}년 CSV 파일을 찾을 수 없습니다.")
            return {}
        
        # 스키마 생성
        financial_df = self.create_financial_schema(year, csv_file_paths)
        concepts_df = self.create_concepts_schema(year, csv_file_paths, financial_df)
        
        # 중복 제거 (concepts 먼저!)
        concepts_df = self.remove_duplicate_concepts(concepts_df)
        
        # facts 생성 (중복 제거된 concepts 사용)
        facts_df, fact_notes_df = self.create_facts_schema(year, csv_file_paths, financial_df, concepts_df)        
        # CSV 파일로 저장
        financial_file = year_dir / "financial.csv"
        concepts_file = year_dir / "financial_concepts.csv"
        facts_file = year_dir / "financial_facts.csv"
        fact_notes_file = year_dir / "financial_fact_notes.csv"
        
        financial_df.to_csv(financial_file, index=False, encoding='utf-8-sig')
        concepts_df.to_csv(concepts_file, index=False, encoding='utf-8-sig')
        facts_df.to_csv(facts_file, index=False, encoding='utf-8-sig')
        fact_notes_df.to_csv(fact_notes_file, index=False, encoding='utf-8-sig')
        
        logger.info(f"저장 완료:")
        logger.info(f"  - {financial_file} ({len(financial_df)} 행)")
        logger.info(f"  - {concepts_file} ({len(concepts_df)} 행)")
        logger.info(f"  - {facts_file} ({len(facts_df)} 행)")
        logger.info(f"  - {fact_notes_file} ({len(fact_notes_df)} 행)")
        
        return {
            'financial': financial_df,
            'concepts': concepts_df,
            'facts': facts_df,
            'fact_notes': fact_notes_df
        }
    
    def process_all_years(self, years: List[str] = None) -> Dict[str, Dict[str, pd.DataFrame]]:
        """모든 연도의 메타데이터 처리"""
        if years is None:
            # tables 디렉토리에서 연도 목록 가져오기
            if self.tables_dir.exists():
                years = [d.name for d in self.tables_dir.iterdir() if d.is_dir()]
            else:
                logger.error("tables 디렉토리가 존재하지 않습니다.")
                return {}
        
        all_results = {}
        
        for year in years:
            try:
                result = self.process_year(year)
                all_results[year] = result
            except Exception as e:
                logger.error(f"{year}년 메타데이터 처리 실패: {e}")
        
        return all_results

def main():
    """메인 실행 함수"""
    linker = MetaLinker()
    
    # 모든 연도 처리
    results = linker.process_all_years()
    
    print("=== 메타데이터 연결 완료 ===")
    for year, year_results in results.items():
        print(f"{year}년:")
        for schema_type, df in year_results.items():
            print(f"  - {schema_type}: {len(df)} 행")

if __name__ == "__main__":
    main()