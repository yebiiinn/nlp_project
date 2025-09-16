"""
HTML 파서 모듈 - 올바른 재무제표 테이블 찾기
감사보고서 HTML 파일을 로드하고 5가지 재무제표를 모두 추출합니다.
"""

import os
import re
import json
from pathlib import Path
from typing import List, Dict, Any, Optional, Tuple
from bs4 import BeautifulSoup
import logging

# 로깅 설정
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

class HTMLParser:
    """감사보고서 HTML 파서 클래스"""
    
    def __init__(self, raw_data_dir: str = "data/raw"):
        self.raw_data_dir = Path(raw_data_dir)
        self.processed_dir = Path("data/processed")
        self.processed_dir.mkdir(parents=True, exist_ok=True)
        
        # 5개 재무제표 제목 키워드 (정확한 제목 매칭)
        self.financial_statement_titles = {
            '재무상태표': [
                '재무상태표', '대차대조표', 'balance sheet'
            ],
            '손익계산서': [
                '손익계산서', 'income statement', 'profit and loss'
            ],
            '포괄손익계산서': [
                '포 괄 손 익 계 산 서', '포괄손익계산서', 'comprehensive income', '포괄손익'
            ],
            '자본변동표': [
                '자 본 변 동 표', '자본변동표', 'statement of changes in equity', '자본변동'
            ],
            '현금흐름표': [
                '현금흐름표', 'cash flow statement', '현금흐름'
            ]
        }
        
        # 재무제표 관련 핵심 키워드
        self.financial_keywords = {
            '재무상태표': [
                '자산', '부채', '자본', '유동자산', '비유동자산', 
                '유동부채', '비유동부채', '자본금', '이익잉여금'
            ],
            '손익계산서': [
                '매출액', '매출원가', '판매비', '관리비', '영업이익', '당기순이익'
            ],
            '포괄손익계산서': [
                '포괄손익', '기타포괄손익', '기타포괄손실', '포괄손익총계'
            ],
            '자본변동표': [
                '자본변동', '자본금', '이익잉여금', '기타자본', '자본변동사항'
            ],
            '현금흐름표': [
                '현금흐름', '영업활동', '투자활동', '재무활동', '현금및현금성자산'
            ]
        }
    
    def load_html_file(self, file_path: Path) -> BeautifulSoup:
        """HTML 파일 로드"""
        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                content = f.read()
        except UnicodeDecodeError:
            # UTF-8 실패 시 다른 인코딩 시도
            try:
                with open(file_path, 'r', encoding='cp949') as f:
                    content = f.read()
            except UnicodeDecodeError:
                with open(file_path, 'r', encoding='latin1') as f:
                    content = f.read()
        
        return BeautifulSoup(content, 'html.parser')
    
    def is_financial_table(self, table: BeautifulSoup, statement_type: str) -> bool:
        """테이블이 해당 재무제표인지 확인"""
        if not table:
            return False
        
        # 테이블의 모든 텍스트를 추출
        table_text = table.get_text().lower()
        
        # 핵심 키워드가 있는지 확인
        keywords = self.financial_keywords.get(statement_type, [])
        keyword_count = sum(1 for keyword in keywords if keyword in table_text)
        
        # 최소 2개 이상의 핵심 키워드가 있어야 함
        if keyword_count < 2:
            return False
        
        # 숫자 패턴이 있는지 확인 (재무제표에는 숫자가 있어야 함)
        number_pattern = r'[\d,]+'
        if not re.search(number_pattern, table_text):
            return False
        
        return True
    
    def find_financial_statement_table(self, soup: BeautifulSoup, statement_type: str) -> Optional[BeautifulSoup]:
        """특정 재무제표 테이블 찾기"""
        # 1. 정확한 제목으로 찾기
        titles = self.financial_statement_titles.get(statement_type, [])
        
        for title in titles:
            # 제목이 포함된 요소 찾기 (정확한 텍스트 매칭)
            title_elements = soup.find_all(text=re.compile(re.escape(title), re.IGNORECASE))
            
            for title_element in title_elements:
                # 제목 요소의 부모 찾기
                parent = title_element.parent
                while parent and parent.name != 'html':
                    # 제목 바로 다음에 있는 테이블 찾기
                    next_element = parent.find_next_sibling()
                    
                    # 바로 다음 요소가 테이블인지 확인
                    if next_element and next_element.name == 'table':
                        if self.is_financial_table(next_element, statement_type):
                            return next_element
                    
                    # 바로 다음 요소 내부의 테이블들도 확인
                    if next_element:
                        tables = next_element.find_all('table')
                        for table in tables:
                            if self.is_financial_table(table, statement_type):
                                return table
                    
                    # 다음 형제 요소들 중에서 테이블 찾기
                    next_siblings = parent.find_next_siblings()
                    for sibling in next_siblings:
                        if sibling.name == 'table':
                            if self.is_financial_table(sibling, statement_type):
                                return sibling
                        
                        # 테이블이 포함된 요소들도 확인
                        tables = sibling.find_all('table') if sibling else []
                        for table in tables:
                            if self.is_financial_table(table, statement_type):
                                return table
                    
                    # 부모 요소로 이동
                    parent = parent.parent
        
        # 2. 키워드로 직접 찾기 (제목을 찾지 못한 경우)
        keywords = self.financial_keywords.get(statement_type, [])
        
        for keyword in keywords:
            # 키워드가 포함된 테이블 찾기
            tables = soup.find_all('table')
            
            for table in tables:
                if self.is_financial_table(table, statement_type):
                    return table
        
        return None
    
    def extract_table_data(self, table: BeautifulSoup) -> List[List[str]]:
        """테이블에서 데이터 추출"""
        if not table:
            return []
        
        rows = []
        tr_elements = table.find_all('tr')
        
        for tr in tr_elements:
            row_data = []
            cells = tr.find_all(['td', 'th'])
            
            for cell in cells:
                # 셀 내용 추출 및 정리
                cell_text = cell.get_text(strip=True)
                cell_text = re.sub(r'\s+', ' ', cell_text)  # 공백 정규화
                row_data.append(cell_text)
            
            if row_data:  # 빈 행 제외
                rows.append(row_data)
        
        return rows
    
    def process_single_file(self, file_path: Path) -> Dict[str, Any]:
        """단일 HTML 파일 처리"""
        year = file_path.stem.split('_')[-1]  # 파일명에서 연도 추출
        logger.info(f"📄 {year}년 HTML 파일 처리 중: {file_path.name}")
        
        # HTML 파일 로드
        soup = self.load_html_file(file_path)
        
        # 5개 재무제표 추출
        financial_statements = {}
        
        for statement_type in self.financial_statement_titles.keys():
            logger.info(f"  🔍 {statement_type} 찾는 중...")
            
            table = self.find_financial_statement_table(soup, statement_type)
            
            if table:
                table_data = self.extract_table_data(table)
                if table_data:
                    financial_statements[statement_type] = {
                        'year': year,
                        'statement_type': statement_type,
                        'table_data': table_data,
                        'row_count': len(table_data)
                    }
                    logger.info(f"    ✅ {statement_type} 발견: {len(table_data)}행")
                else:
                    logger.warning(f"    ⚠️ {statement_type} 테이블 데이터 없음")
            else:
                logger.warning(f"    ❌ {statement_type} 테이블을 찾을 수 없음")
        
        # 새로운 JSON 구조로 반환
        result = {
            'report_id': year,
            'section_id': 'financial_statements',
            'content': {
                'financial_statements': financial_statements,
                'total_statements': len(financial_statements),
                'file_path': str(file_path)
            }
        }
        
        return result
    
    def process_all_files(self) -> Dict[str, Any]:
        """모든 HTML 파일 처리"""
        logger.info("🚀 HTML 파서 시작")
        
        # raw 데이터 디렉토리 확인
        if not self.raw_data_dir.exists():
            logger.error(f"❌ Raw 데이터 디렉토리가 존재하지 않습니다: {self.raw_data_dir}")
            return {}
        
        # HTML 파일 찾기 (모든 연도)
        html_files = []
        for year in range(2014, 2025):  # 2014-2024년
            html_files.extend(list(self.raw_data_dir.glob(f"*{year}*.htm")))
            html_files.extend(list(self.raw_data_dir.glob(f"*{year}*.html")))
        
        if not html_files:
            logger.error(f"❌ HTML 파일을 찾을 수 없습니다: {self.raw_data_dir}")
            return {}
        
        logger.info(f"📁 {len(html_files)}개의 HTML 파일 발견")
        
        # 각 파일 처리
        results = {}
        total_statements = 0
        
        for file_path in sorted(html_files):
            try:
                result = self.process_single_file(file_path)
                results[result['report_id']] = result
                total_statements += result['content']['total_statements']
            except Exception as e:
                logger.error(f"❌ {file_path.name} 처리 중 오류: {e}")
        
        # 결과 저장
        self.save_results(results)
        
        logger.info(f"✅ HTML 파싱 완료: {len(results)}개 연도, 총 {total_statements}개 재무제표")
        return results
    
    def save_results(self, results: Dict[str, Any]):
        """결과를 JSON 파일로 저장"""
        for year, result in results.items():
            year_dir = self.processed_dir / "jsons" / year
            year_dir.mkdir(parents=True, exist_ok=True)
            
            output_file = year_dir / "financial.json"
            
            with open(output_file, 'w', encoding='utf-8') as f:
                json.dump(result, f, ensure_ascii=False, indent=2)
            
            logger.info(f"💾 {year}년 결과 저장: {output_file}")

def main():
    """메인 함수"""
    parser = HTMLParser()
    results = parser.process_all_files()
    
    if results:
        print(f"\n📊 파싱 결과 요약:")
        for year, result in results.items():
            print(f"  {year}년: {result['content']['total_statements']}개 재무제표")
    else:
        print("❌ 파싱 결과가 없습니다.")

if __name__ == "__main__":
    main()