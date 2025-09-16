"""
테이블 추출기 모듈 - 수정된 버전
각 재무제표를 하나의 완전한 CSV 파일로 저장
"""

import os
import json
import re
import pandas as pd
from pathlib import Path
from typing import List, Dict, Any, Optional, Tuple
import logging

# 로깅 설정
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

class TableExtractor:
    """재무제표 테이블 추출기 클래스"""
    
    def __init__(self, processed_dir: str = "data/processed"):
        self.processed_dir = Path(processed_dir)
        self.tables_dir = self.processed_dir / "tables"
        self.tables_dir.mkdir(parents=True, exist_ok=True)
    
    def clean_text(self, text: str) -> str:
        """텍스트 정리"""
        if not text:
            return ""
        
        # 공백 정규화
        text = re.sub(r'\s+', ' ', text.strip())
        
        # 특수 문자 제거 (일부는 유지)
        text = re.sub(r'[^\w\s,\(\)\.\-]', '', text)
        
        return text
    
    def extract_note_numbers(self, text: str) -> List[str]:
        """주석 번호 추출"""
        if not text:
            return []
        
        # 주석 번호 패턴: 숫자 또는 숫자-숫자 형태
        note_pattern = re.compile(r'(\d+(?:-\d+)?)')
        matches = note_pattern.findall(str(text))
        return matches
    
    def determine_period_columns(self, header_row: List[str]) -> Tuple[Optional[int], Optional[int]]:
        """헤더에서 당기/전기 컬럼 인덱스 찾기"""
        current_period_col = None
        previous_period_col = None
        
        for i, header in enumerate(header_row):
            header_lower = header.lower()
            if '당기' in header_lower or '현재' in header_lower or '48' in header or '56' in header:
                current_period_col = i
            elif '전기' in header_lower or '이전' in header_lower or '47' in header or '55' in header:
                previous_period_col = i
        
        # 더 정확한 컬럼 찾기 (당기/전기가 여러 컬럼에 걸쳐 있는 경우)
        if current_period_col is None or previous_period_col is None:
            for i, header in enumerate(header_row):
                if '48' in header or '56' in header or '당' in header:
                    current_period_col = i
                elif '47' in header or '55' in header or '전' in header:
                    previous_period_col = i
        
        return current_period_col, previous_period_col
    
    def find_largest_complete_table(self, tables_by_type: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """해당 타입의 가장 큰 완전한 테이블 찾기"""
        if not tables_by_type:
            return None
        
        # 테이블 크기로 정렬 (행 수 기준)
        sorted_tables = sorted(tables_by_type, key=lambda x: len(x.get('rows', [])), reverse=True)
        
        # 가장 큰 테이블 반환
        return sorted_tables[0]
    
    def process_financial_table(self, table_data: Dict[str, Any], year: str) -> Optional[pd.DataFrame]:
        """재무제표 테이블 데이터를 DataFrame으로 변환"""
        if not table_data.get('rows'):
            return None
        
        rows = table_data['rows']
        if len(rows) < 2:  # 헤더 + 최소 1행 데이터
            return None
        
        # 헤더 행 찾기 (보통 첫 번째 또는 두 번째 행)
        header_row = None
        data_start_idx = 0
        
        for i, row in enumerate(rows[:3]):  # 처음 3행만 확인
            if any('과목' in str(cell) or '주석' in str(cell) or '기' in str(cell) for cell in row):
                header_row = row
                data_start_idx = i + 1
                break
        
        if header_row is None:
            return None
        
        # 당기/전기 컬럼 인덱스 찾기
        current_period_col, previous_period_col = self.determine_period_columns(header_row)
        
        # 데이터 행 처리
        processed_rows = []
        
        for row in rows[data_start_idx:]:
            if not row or len(row) < 2:
                continue
            
            # 계정명 (첫 번째 컬럼)
            account_name = self.clean_text(str(row[0])) if len(row) > 0 else ""
            if not account_name or len(account_name) < 2:
                continue
            
            # 주석 번호 (두 번째 컬럼)
            notes_text = str(row[1]) if len(row) > 1 else ""
            note_numbers = self.extract_note_numbers(notes_text)
            note_id = ",".join(note_numbers) if note_numbers else ""
            
            # 당기/전기 값 추출
            current_period_value = None
            previous_period_value = None
            current_period_text = ""
            previous_period_text = ""
            
            if current_period_col is not None and len(row) > current_period_col:
                current_text = str(row[current_period_col]).strip()
                current_period_text = current_text
                current_period_value = self.parse_numeric_value(current_text)
            
            if previous_period_col is not None and len(row) > previous_period_col:
                previous_text = str(row[previous_period_col]).strip()
                previous_period_text = previous_text
                previous_period_value = self.parse_numeric_value(previous_text)
            
            processed_rows.append({
                'account_name': account_name,
                'notes': notes_text,
                'note_id': note_id,
                'current_period_value': current_period_value,
                'previous_period_value': previous_period_value,
                'current_period_text': current_period_text,
                'previous_period_text': previous_period_text
            })
        
        if not processed_rows:
            return None
        
        return pd.DataFrame(processed_rows)
    
    def parse_numeric_value(self, text: str) -> Optional[float]:
        """텍스트에서 숫자 값 파싱"""
        if not text:
            return None
        
        # 괄호 제거 (음수 표시)
        is_negative = '(' in text and ')' in text
        text = text.replace('(', '').replace(')', '').replace(',', '').strip()
        
        # 숫자만 추출
        numbers = re.findall(r'-?\d+\.?\d*', text)
        if numbers:
            try:
                value = float(numbers[0])
                return -value if is_negative else value
            except ValueError:
                return None
        
        return None
    
    def save_table_to_csv(self, df: pd.DataFrame, year: str, statement_type: str) -> None:
        """DataFrame을 CSV 파일로 저장"""
        if df is None or df.empty:
            return
        
        year_dir = self.tables_dir / year
        year_dir.mkdir(parents=True, exist_ok=True)
        
        output_file = year_dir / f"financial_{statement_type}.csv"
        df.to_csv(output_file, index=False, encoding='utf-8')
        
        logger.info(f"저장 완료: {output_file} ({len(df)} 행)")
    
    def extract_tables_for_year(self, year: str) -> None:
        """특정 연도의 재무제표 테이블들 추출"""
        json_file = self.processed_dir / "jsons" / year / "financial.json"
        
        if not json_file.exists():
            logger.warning(f"JSON 파일이 없습니다: {json_file}")
            return
        
        with open(json_file, 'r', encoding='utf-8') as f:
            data = json.load(f)
        
        financial_statements = data.get('financial_statements', {})
        if not financial_statements:
            logger.warning(f"{year}년 재무제표 테이블이 없습니다.")
            return
        
        # 재무제표 타입별로 처리
        for statement_type, statement_data in financial_statements.items():
            if statement_data and 'table_data' in statement_data:
                # 테이블 데이터를 처리하여 CSV로 저장
                self.save_financial_statement_to_csv(statement_data, year)
    
    def save_financial_statement_to_csv(self, statement_data: Dict[str, Any], year: str) -> None:
        """재무제표 데이터를 CSV로 저장"""
        statement_type = statement_data.get('statement_type', '')
        table_data = statement_data.get('table_data', [])
        
        if not table_data:
            logger.warning(f"{year}년 {statement_type} 테이블 데이터가 없습니다.")
            return
        
        # 테이블 데이터를 DataFrame으로 변환
        df = self.process_table_data_to_dataframe(table_data, year)
        
        if df is not None and not df.empty:
            # CSV 파일로 저장
            self.save_table_to_csv(df, year, statement_type)
            logger.info(f"✅ {year}년 {statement_type} 저장 완료: {len(df)}행")
        else:
            logger.warning(f"❌ {year}년 {statement_type} DataFrame 생성 실패")
    
    def process_table_data_to_dataframe(self, table_data: List[List[str]], year: int) -> Optional[pd.DataFrame]:
        """테이블 데이터를 DataFrame으로 변환"""
        if not table_data:
            return None
        
        try:
            # 헤더 행 찾기 (첫 번째 행이 헤더라고 가정)
            if len(table_data) < 2:
                return None
            
            headers = table_data[0]
            data_rows = table_data[1:]
            
            # 재무제표는 정확히 6개 컬럼 (과목, 주석, 당기1, 당기2, 전기1, 전기2)
            # 자본변동표는 원래 컬럼 수 유지
            has_equity_structure = any('자본금' in str(h) or '주식발행초과금' in str(h) for h in headers)
            
            if has_equity_structure:
                # 자본변동표: 원래 컬럼 수 유지
                max_cols = len(headers)
                for row in data_rows:
                    if len(row) > max_cols:
                        max_cols = len(row)
            else:
                # 일반 재무제표: 정확히 6개 컬럼으로 고정
                max_cols = 6
            
            # 헤더를 최대 컬럼 수에 맞춰 확장
            clean_headers = []
            for i in range(max_cols):
                if i < len(headers):
                    clean_header = self.clean_text(headers[i])
                    if not clean_header:
                        clean_header = f"col_{i}"
                else:
                    clean_header = f"col_{i}"
                
                # 자본변동표는 원래 컬럼명 유지, 나머지 재무제표는 실제 연도 기수로 매핑
                if clean_header in ['자본금', '주식발행초과금', '이익잉여금', '기타자본항목', '매각예정분류기타자본항목', '총 계']:
                    # 자본변동표 컬럼들은 원래 이름 유지
                    clean_headers.append(clean_header)
                else:
                    # 일반 재무제표의 경우 실제 연도 기수로 매핑
                    if '당' in clean_header and '기' in clean_header:
                        # 첫 번째 당기 컬럼은 제 {year}기 당기_1, 두 번째는 제 {year}기 당기_2
                        current_count = len([h for h in clean_headers if '당기' in h])
                        if current_count == 0:
                            clean_headers.append(f'제 {year}기 당기_1')
                        elif current_count == 1:
                            clean_headers.append(f'제 {year}기 당기_2')
                        else:
                            clean_headers.append(clean_header)
                    elif '전' in clean_header and '기' in clean_header:
                        # 첫 번째 전기 컬럼은 제 {year}기 전기_1, 두 번째는 제 {year}기 전기_2
                        current_count = len([h for h in clean_headers if '전기' in h])
                        if current_count == 0:
                            clean_headers.append(f'제 {year}기 전기_1')
                        elif current_count == 1:
                            clean_headers.append(f'제 {year}기 전기_2')
                        else:
                            clean_headers.append(clean_header)
                    else:
                        clean_headers.append(clean_header)
            
            # 데이터 행 처리
            processed_rows = []
            for row in data_rows:
                if not row:  # 빈 행 건너뛰기
                    continue
                
                # 행 데이터를 최대 컬럼 수에 맞춰 확장/축소
                clean_row = []
                for i in range(max_cols):
                    if i < len(row):
                        clean_cell = self.clean_text(row[i])
                    else:
                        clean_cell = ""
                    clean_row.append(clean_cell)
                
                # 행이 비어있지 않으면 추가
                if any(clean_row):
                    processed_rows.append(clean_row)
            
            if not processed_rows:
                return None
            
            # DataFrame 생성
            df = pd.DataFrame(processed_rows, columns=clean_headers)
            
            return df
            
        except Exception as e:
            logger.error(f"DataFrame 생성 중 오류: {e}")
            return None
    
    def extract_all_tables(self) -> None:
        """모든 연도의 재무제표 테이블 추출"""
        jsons_dir = self.processed_dir / "jsons"
        
        if not jsons_dir.exists():
            logger.error(f"JSON 디렉토리가 없습니다: {jsons_dir}")
            return
        
        years = [d.name for d in jsons_dir.iterdir() if d.is_dir() and d.name.isdigit()]
        years.sort()
        
        summary_data = []
        
        for year in years:
            logger.info(f"처리 중: {year}년")
            self.extract_tables_for_year(year)
            
            # 요약 정보 수집
            year_dir = self.tables_dir / year
            if year_dir.exists():
                csv_files = list(year_dir.glob("financial_*.csv"))
                for csv_file in csv_files:
                    statement_type = csv_file.stem.replace("financial_", "")
                    try:
                        df = pd.read_csv(csv_file)
                        summary_data.append({
                            'year': year,
                            'statement_type': statement_type,
                            'table_count': 1,
                            'row_count': len(df)
                        })
                    except:
                        summary_data.append({
                            'year': year,
                            'statement_type': statement_type,
                            'table_count': 1,
                            'row_count': 0
                        })
        
        # 요약 리포트 생성
        if summary_data:
            summary_df = pd.DataFrame(summary_data)
            summary_file = self.tables_dir / "extraction_summary.csv"
            summary_df.to_csv(summary_file, index=False, encoding='utf-8')
            
            print("=== 재무제표 추출 완료 ===")
            print(summary_df[['year', 'statement_type', 'table_count']].to_string(index=False))
            print(f"요약 리포트 저장: {summary_file}")

def main():
    """메인 실행 함수"""
    extractor = TableExtractor()
    extractor.extract_all_tables()

if __name__ == "__main__":
    main()