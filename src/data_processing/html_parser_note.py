# -*- coding: utf-8 -*-
from __future__ import annotations
import os, re, unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
from collections import Counter
from bs4 import BeautifulSoup, Tag
from bs4.element import NavigableString
import yaml
from src.data_processing.meta_linker_note import save_structured_outputs

# === 경로 설정 (공유 상수) ===
ROOT = Path(__file__).resolve().parents[2]
JSONS_ROOT     = "./data/processed/jsons"     # 출력: 본문 JSON (extract_sections가 사용)
STRUCT_TABLES  = "./data/structured/tables"   # 출력: 메타 CSV (meta_linker가 사용)
os.makedirs(JSONS_ROOT, exist_ok=True)
os.makedirs(STRUCT_TABLES, exist_ok=True)

class AuditReportParser:
    def __init__(self, config_path: str | Path = "config/parser_config.yaml") -> None:
        self.config_path = Path(config_path)
        self.cfg = self._load_config(self.config_path)

        # ----- 헤딩 패턴 (4 계층) -----
        # L1: 정수 only  "2. 제목" / "2) 제목" / "2 제목"
        self.re_num_only = re.compile(r'^\s*(?P<num>\d+)\s*[.)]?\s+(?P<title>.+)$')
        # L2+: 점 포함 숫자 "2.1 제목", "2.1.3 제목" → 점 개수만큼 레벨 증가 (2.1 -> L2, 2.1.3 -> L3)
        self.re_num_dotted = re.compile(r'^\s*(?P<num>\d+(?:\.\d+)+)\s+(?P<title>.+)$')
        # L3: 한글 마커   "가. 제목" / "나. 제목"
        self.re_korean = re.compile(r'^\s*(?P<num>[가-힣])\.\s*(?P<title>.+)$')
        # L3: 로마자 마커 "Ⅰ. 제목" / "II. 제목"
        self.re_roman = re.compile(r'^\s*(?P<num>(?=[MDCLXVI]+\.)[MDCLXVI]+)\.\s*(?P<title>.+)$', re.I)
        # L4: (1) 제목
        self.re_paren_num = re.compile(r'^\s*\(\s*(?P<num>\d+)\s*\)\s*(?P<title>.+)$')
        # L5: 1) 제목   ← 새로 추가
        self.re_postparen_num = re.compile(r'^\s*(?P<num>\d+)\)\s*(?P<title>.+)$')

        # L5 패턴이 이미 있다면 그대로 두고, 아래 'start' 패턴들을 추가합니다.
        self.re_start_dotted     = re.compile(r'^\s*(?P<prefix>(?P<num>\d+(?:\.\d+)+)\s+)')
        self.re_start_postparen  = re.compile(r'^\s*(?P<prefix>(?P<num>\d+)\)\s*)')              # L5: 1)
        self.re_start_paren      = re.compile(r'^\s*(?P<prefix>\(\s*(?P<num>\d+)\s*\)\s*)')     # L4: (1)
        self.re_start_num_only   = re.compile(r'^\s*(?P<prefix>(?P<num>\d+)\s*[.)]?\s+)')       # L1: 2. / 2)
        self.re_start_korean     = re.compile(r'^\s*(?P<prefix>(?P<num>[가-힣])\.\s*)')         # L3: 가.
        self.re_start_roman      = re.compile(r'^\s*(?P<prefix>(?P<num>(?=[MDCLXVI]+\.)[MDCLXVI]+)\.\s*)', re.I)

        # 다음 헤딩이 다시 시작하는 지점을 찾기 위한 ‘스타터’ 유니온 (lookahead에 사용)
        self.re_next_heading_start = re.compile(
            r'(?:^|\n)\s*(?='
            r'\d+(?:\.\d+)+\s|'        # 2.1 ...
            r'\d+\)\s|'                 # 1) ...
            r'\(\s*\d+\s*\)\s|'        # (1) ...
            r'[가-힣]\.\s|'             # 가. ...
            r'(?=[MDCLXVI]+\.)[MDCLXVI]+\.\s|'  # Ⅰ. ...
            r'\d+\s*[.)]?\s'            # 2.   / 2)
            r')'
        )

        # 통화/단위 패턴
        self.currency_patterns = [re.compile(p) for p in self.cfg.get("notes", {}).get("currency_patterns", ["KRW", "원"])]
        self.unit_patterns = [re.compile(p) for p in self.cfg.get("notes", {}).get("unit_patterns", ["백만원", "천원", "원"])]

        # 섹션 앵커/스킵 규칙
        self.anchor_id_candidates: List[str] = self.cfg.get("notes", {}).get("anchor_id_candidates", ["toc_4"])
        self.anchor_text_candidates: List[str] = self.cfg.get("notes", {}).get("anchor_text_candidates", ["주석"])
        self.skip_tables_by_class: List[str] = [c for c in [self.cfg.get("notes", {}).get("skip_tables", [{}])[0].get("class")] if c]
        self.section_break_markers: List[str] = self.cfg.get("notes", {}).get("section_break_markers", [])

        self.last_source: Optional[Path] = None

    # ---------- Public API ----------

    def parse_html(self, file_path: str | Path) -> BeautifulSoup:
        self.last_source = Path(file_path)
        html_text = self._read_text_with_fallback(self.last_source)
        return BeautifulSoup(html_text, "lxml")

    # === 유틸 ===
    def list_html_files(html_dir):
        files = []
        for name in os.listdir(html_dir):
            norm = unicodedata.normalize("NFC", name)
            if norm.lower().endswith((".htm", ".html")):
                files.append(os.path.join(html_dir, norm))
        return sorted(files)

    def read_euckr(path):
        try:
            with open(path, "r", encoding="euc-kr") as f:
                return f.read()
        except Exception:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                return f.read()

    def get_soup(html_text: str):
        for parser in ("html5lib", "lxml", "html.parser"):
            try:
                return BeautifulSoup(html_text, parser)
            except Exception:
                continue
        return BeautifulSoup(html_text, "html.parser")

    def year_from_filename(path):
        m = re.search(r"(20\d{2})", os.path.basename(path))
        return int(m.group(1)) if m else None

    
    def extract_sections(self, parsed_html: BeautifulSoup) -> Dict[str, Any]:
        """
        '주석' 섹션의 텍스트를 5계층 트리(L1~L5)로 추출한다.
        - 페이지브레이크(PGBRK) 스킵
        - 섹션 경계(SECTION-2 마커)로 '주석' 범위 제한
        - '..., 계속 :' 표제어는 base 헤딩을 무시하고 tail만 처리
        - 하나의 <p>에 여러 헤딩(예: '다. ... (1) ... 1) 당기')이 들어있어도 순차 소비
        - 스택은 (node, level) 튜플로 관리해 형제/부모 정확히 부착
        """
        section_nodes, anchor_id = self._find_note_section_nodes(parsed_html)
        if not section_nodes:
            return {"meta": self._meta(anchor_id=None), "notes": []}

        i = self._skip_leading_year_table(section_nodes)
        currency, unit_label = self._guess_currency_unit(section_nodes)

        notes_root: List[Dict[str, Any]] = []
        stack: List[tuple[Dict[str, Any], int]] = []  # (node, level)

        def start_node(level: int, note_no: str, note_title: str) -> Dict[str, Any]:
            return {"note_no": note_no, "note_title": note_title, "blocks": [], "subnotes": []}

        while i < len(section_nodes):
            node = section_nodes[i]; i += 1

            # 페이지 브레이크는 완전히 스킵
            if self._is_page_break(node):
                continue

            if self._is_text_container(node):
                raw_txt = self._textify(node)
                raw_txt = self._strip_leading_continuation_header(raw_txt)
                raw_txt = re.sub(r'(?m)^\s*계속\s*[:：;]?\s*$\n?', '', raw_txt)  # 단독 '계속' 라인 제거

                # 1) '..., 계속 :' 표제어 처리: base 헤딩 무시, tail만 분석
                cont = self._detect_continuation_heading(raw_txt)
                if cont:
                    s = cont.get("tail", "").strip()
                    # tail 안의 다중 헤딩을 연속 소비
                    while True:
                        consumed, s2 = self._consume_heading_prefix(s)
                        if not consumed:
                            break
                        level, note_no, note_title = consumed
                        if level > 5: level = 5

                        # 자신 이상 레벨은 스택에서 제거 → 형제/부모 정상화
                        while stack and stack[-1][1] >= level:
                            stack.pop()

                        parent = stack[-1][0] if stack else None
                        new_node = start_node(level, note_no, note_title)
                        if parent is None:
                            notes_root.append(new_node)
                        else:
                            parent.setdefault("subnotes", []).append(new_node)
                        stack.append((new_node, level))
                        s = s2  # 다음 토큰/본문으로 진행

                    # 남은 텍스트는 현재 노드 본문으로(꼬리표 '계속;' 제거)
                    s = self._strip_trailing_continue_token(s)
                    if stack and s:
                        stack[-1][0]["blocks"].append({"type": "paragraph", "text": s})
                    continue

                # 2) 일반 문단: 문단 안에 헤딩이 여러 개일 수 있으므로 연속 소비
                s = raw_txt
                made_any_heading = False
                while True:
                    consumed, s2 = self._consume_heading_prefix(s)
                    if not consumed:
                        break
                    made_any_heading = True
                    level, note_no, note_title = consumed
                    if level > 5: level = 5

                    while stack and stack[-1][1] >= level:
                        stack.pop()

                    parent = stack[-1][0] if stack else None
                    new_node = start_node(level, note_no, note_title)
                    if parent is None:
                        notes_root.append(new_node)
                    else:
                        parent.setdefault("subnotes", []).append(new_node)
                    stack.append((new_node, level))
                    s = s2

                # 헤딩을 하나라도 생성했다면 잔여 텍스트를 마지막 노드 본문으로
                s = self._strip_trailing_continue_token(s)
                if stack and s:
                    stack[-1][0]["blocks"].append({"type": "paragraph", "text": s})
                # 헤딩이 전혀 없었다면 순수 본문으로 취급
                elif not made_any_heading:
                    txt = self._strip_trailing_continue_token(raw_txt)
                    if stack and txt:
                        stack[-1][0]["blocks"].append({"type": "paragraph", "text": txt})
                continue

            # 표/리스트 등은 여기서는 무시 (표는 extract_tables에서 처리)

        return {
            "meta": self._meta(anchor_id=anchor_id, currency=currency, unit_label=unit_label),
            "notes": notes_root
        }


    def extract_tables(self, parsed_html: BeautifulSoup) -> Dict[str, Any]:
        """
        '주석' 섹션의 표를 5계층 트리(L1~L5) 노드에 부착한다.
        - 텍스트 처리 규칙은 extract_sections와 동일(페이지브레이크, '..., 계속 :', 다중 헤딩 소비)
        - 잔여 텍스트는 무시하고, 표(<table>)만 현재 스택 최상단 노드에 append
        """
        section_nodes, anchor_id = self._find_note_section_nodes(parsed_html)
        if not section_nodes:
            return {"meta": self._meta(anchor_id=None), "notes": []}

        i = self._skip_leading_year_table(section_nodes)

        notes_root: List[Dict[str, Any]] = []
        stack: List[tuple[Dict[str, Any], int]] = []  # (node, level)

        current_unit_label: Optional[str] = None

        unit_label_from_tables: Optional[str] = None

        def start_node(level: int, note_no: str, note_title: str) -> Dict[str, Any]:
            # 새 노트로 들어오면 단위 상태 리셋(필요에 따라 유지하고 싶으면 주석처리)
            nonlocal current_unit_label
            current_unit_label = None
            return {"note_no": note_no, "note_title": note_title, "tables": [], "subnotes": []}

        while i < len(section_nodes):
            node = section_nodes[i]; i += 1

            if self._is_page_break(node):
                continue

            if self._is_text_container(node):
                raw_txt = self._textify(node)
                raw_txt = self._strip_leading_continuation_header(raw_txt)
                raw_txt = re.sub(r'(?m)^\s*계속\s*[:：;]?\s*$\n?', '', raw_txt)  # 단독 '계속' 라인 제거


                # 1) '..., 계속 :' 표제어 → tail만 분석 (여러 헤딩 연속 소비)
                cont = self._detect_continuation_heading(raw_txt)
                if cont:
                    s = cont.get("tail", "").strip()
                    while True:
                        consumed, s2 = self._consume_heading_prefix(s)
                        if not consumed:
                            break
                        level, note_no, note_title = consumed
                        if level > 5: level = 5

                        while stack and stack[-1][1] >= level:
                            stack.pop()

                        parent = stack[-1][0] if stack else None
                        new_node = start_node(level, note_no, note_title)
                        if parent is None:
                            notes_root.append(new_node)
                        else:
                            parent.setdefault("subnotes", []).append(new_node)
                        stack.append((new_node, level))
                        s = s2
                    continue

                # 2) 일반 문단 내 다중 헤딩 연속 소비
                s = raw_txt
                while True:
                    consumed, s2 = self._consume_heading_prefix(s)
                    if not consumed:
                        break
                    level, note_no, note_title = consumed
                    if level > 5: level = 5

                    while stack and stack[-1][1] >= level:
                        stack.pop()

                    parent = stack[-1][0] if stack else None
                    new_node = start_node(level, note_no, note_title)
                    if parent is None:
                        notes_root.append(new_node)
                    else:
                        parent.setdefault("subnotes", []).append(new_node)
                    stack.append((new_node, level))
                    s = s2
                # tables 단계에서는 잔여 텍스트는 사용하지 않음
                continue

            # 3) 표 부착
            if node.name == "table" and stack:
                # 표 전체 텍스트
                flat = node.get_text(separator=" ", strip=True).replace("\xa0", " ")

                # 표 내부에서 바로 단위/통화 감지
                unit_in_table = self._extract_unit_label_text(flat)
                cur_in_table  = self._extract_currency_from_text(flat)

                # (a) '단위 전용' 표면: CSV 생성/부착 없이 상태만 업데이트하고 continue
                if unit_in_table and self._is_unit_only_text(flat):
                    current_unit_label = unit_in_table
                    continue

                # (b) 실제 데이터 표: 표별 메타를 같이 보관
                entry = {
                    "_el": node,                                # DOM 그대로 보관(저장 단계에서 CSV로)
                    "unit_label": unit_in_table or current_unit_label,
                    "currency": cur_in_table,
                }
                stack[-1][0]["tables"].append(entry)

        # 메타에는 더 이상 unit_label을 올리지 않음 (표별로 내려보냄)
        return {"meta": self._meta(anchor_id=anchor_id), "notes": notes_root}

    # ---------- Utils ----------
    def _is_page_break(self, node: Tag) -> bool:
        """페이지 구분 태그인지 확인"""
        return node.name == "p" and "PGBRK" in (node.get("class") or [])
    
    def _is_section_break_marker(self, node: Tag) -> bool:
        """
        '주석' 섹션 종료를 알리는 상위 섹션 헤더/문단을 감지.
        - h1/h2/h3 헤더이거나, p/div 블록의 텍스트가 config의 section_break_markers 중 하나를 포함하면 True
        """
        if not isinstance(node, Tag):
            return False

        # 헤더나 일반 텍스트 블록만 검사
        if node.name not in ("h1", "h2", "h3", "p", "div"):
            return False

        text = self._textify(node).strip()
        if not text:
            return False

        # 설정 파일에 준 키워드가 포함되면 섹션 종료로 간주
        return any(marker in text for marker in self.section_break_markers)


    def _is_pure_continue_line(self, line: str) -> bool:
        """라인 전체가 '계속' 표식인지 검사 (공백/구두점 허용)"""
        return bool(re.match(r'^\s*계속\s*[:：;]?\s*$', line))

    def _strip_leading_continuation_header(self, text: str) -> str:
        """
        텍스트의 '첫 비어있지 않은 줄'이 '... 계속(:/; optional)' 형태의 헤더면 그 줄을 제거.
        예: '12. ... , 계속 :' / '2. ... 계속' / '가. ... 계속 ;' 등
        """
        if not text:
            return text
        lines = text.split('\n')
        k = 0
        while k < len(lines) and not lines[k].strip():
            k += 1
        if k >= len(lines):
            return text

        first = lines[k].strip()
        if re.match(
            r'^\s*(?:\d+(?:\.\d+)+|\d+|[가-힣]\.|(?=[MDCLXVI]+\.)[MDCLXVI]+\.|\(\s*\d+\s*\)|\d+\))'
            r'.*?(?:[,，]?\s*계속)\s*[:：;]?\s*$',
            first, flags=re.I
        ):
            lines.pop(k)
            return '\n'.join(lines)
        return text
    
    def _extract_currency_from_text(self, text: str) -> Optional[str]:
        """표 텍스트에서 통화 키워드를 감지하면 'KRW' 등 리턴, 없으면 None."""
        if not text:
            return None
        for rp in self.currency_patterns:
            if rp.search(text):
                # 현재 패턴셋이 KRW/원만 있으니 단순 매핑
                return "KRW"
        return None

    def _is_unit_only_text(self, text: str) -> bool:
        """
        텍스트 전체가 '(단위: ...)' 또는 '단위: ...' 정도만 있는 '단위 표제 전용'인지 판정.
        이 경우는 CSV 생성에서 스킵하고, 이후 표의 기본 단위로만 사용.
        """
        if not text:
            return False
        t = text.strip()
        return bool(
            re.fullmatch(r'\(\s*단위\s*[:：]\s*[^)]+?\s*\)', t) or
            re.fullmatch(r'단위\s*[:：]\s*\S+\s*', t)
        )

    def _extract_unit_label_text(self, text: str) -> Optional[str]:
        """
        '(단위: 백만원)' / '단위 : 천원' 등에서 단위 문자열만 뽑아낸다.
        """
        if not text:
            return None
        text = text.replace("\xa0", " ").strip()

        # (1) 괄호 포함 케이스
        m = re.search(r'\(\s*단위\s*[:：]\s*([^)]+?)\s*\)', text)
        if m:
            return m.group(1).strip()  # ← strip(d) → strip()

        # (2) 괄호 없이 '단위: ...' 패턴
        m = re.search(r'단위\s*[:：]\s*([^\s\)]+)', text)
        if m:
            return m.group(1).strip()

        return None

    def _extract_unit_label_from_table(self, table: Tag) -> Optional[str]:
        """
        단일 셀/한 줄짜리 표 등에서 '(단위: ...)' 텍스트를 찾아 unit 추출.
        """
        if not isinstance(table, Tag) or table.name != "table":
            return None
        # 표 전체 텍스트를 공백 기준으로 평탄화
        txt = table.get_text(separator=" ", strip=True).replace("\xa0", " ")
        return self._extract_unit_label_text(txt)

    def _strip_trailing_continue_token(self, text: str) -> str:
        """문장 끝의 '계속;' 같은 토큰 제거"""
        return re.sub(r'(?:\s*계속[;:]?\s*)+$', '', text).strip()

    def _consume_heading_prefix(self, s: str):
        """
        맨 앞 헤딩 접두(prefix)만 떼고, 제목은 '다음 헤딩 시작(줄의 시작)' 전까지만 취해
        (level, note_no, title), 잔여 텍스트를 반환. 없으면 (None, s).
        """
        if not s or not s.strip():
            return None, s
        s0 = s.lstrip()

        for rx, level_val, no_fmt in [
            (self.re_start_dotted,    None,        lambda m: m.group('num')),          # level = dot+1
            (self.re_start_postparen, 5,           lambda m: f"{m.group('num')})"),    # 1)
            (self.re_start_paren,     4,           lambda m: f"({m.group('num')})"),   # (1)
            (self.re_start_num_only,  1,           lambda m: m.group('num')),          # 2. / 2)
            (self.re_start_korean,    3,           lambda m: m.group('num')),          # 가.
            (self.re_start_roman,     3,           lambda m: m.group('num')),          # Ⅰ.
        ]:
            m = rx.match(s0)
            if not m:
                continue

            num = no_fmt(m)
            level = 1 + num.count('.') if level_val is None else level_val
            if level > 5: level = 5

            after = s0[m.end('prefix'):]  # 접두 제거 후 나머지

            # 첫 줄의 제목, 그 뒤 줄들은 rest로 보냄 (필요 시 다음 루프에서 다시 소비)
            lines = after.split('\n', 1)
            title_line = lines[0].strip()
            rest_after_line = lines[1] if len(lines) > 1 else ""

            if re.search(r'(?:[,，]?\s*계속\s*[:：;]?)\s*$', title_line):
                return None, rest_after_line.lstrip()

            # 제목 줄 안에 또 다른 헤딩이 '줄 시작'으로 올 수 없으니 여기선 전체를 제목으로
            title = re.sub(r'(?:[\s,，]*계속)$', '', title_line).strip()
            rest = rest_after_line.lstrip()

            return (level, num, title), rest

        return None, s


    def _detect_continuation_heading(self, text: str) -> Optional[Dict[str, str]]:
        """
        '2. 중요한 회계처리방침, 계속 :' 같은 '계속 헤딩'을 감지.
        반환: {"base_no": "...", "base_title": "...", "tail": "..."} 또는 None
        규칙:
        - 시작이 정식 헤딩 번호(2 / 2.1 / 가. / Ⅰ.) 여야 함
        - '계속' 토큰(쉼표, 콜론 조합) 포함
        - 콜론 뒤 tail 텍스트는 이어쓰기용 본문으로 사용
        """
        s = text.strip()

        # 콜론(한글 포함) 기준으로 헤더/나머지 분리 (있을 수도, 없을 수도)
        m_colon = re.match(r'^(?P<head>.+?)(?:\s*[:：]\s*)(?P<tail>.*)$', s)
        head = m_colon.group('head') if m_colon else s
        tail = m_colon.group('tail').strip() if m_colon else ''

        # head가 헤딩 + '계속' 패턴인지 확인
        # 예: "2. 중요한 회계처리방침, 계속" / "2. 중요한 회계처리방침 계속"
        m_num = (
            self.re_num_dotted.match(head) or
            self.re_num_only.match(head) or
            self.re_korean.match(head) or
            self.re_roman.match(head) or
            self.re_paren_num.match(head) or          # L4
            self.re_postparen_num.match(head)         # L5
        )

        if not m_num:
            return None

        # 원래 제목 추출
        if self.re_num_dotted.match(head):
            num = self.re_num_dotted.match(head).group('num')
            title_full = self.re_num_dotted.match(head).group('title').strip()
        elif self.re_num_only.match(head):
            num = self.re_num_only.match(head).group('num')
            title_full = self.re_num_only.match(head).group('title').strip()
        elif self.re_paren_num.match(head):
            num = self.re_paren_num.match(head).group('num')
            title_full = self.re_paren_num.match(head).group('title').strip()
        elif self.re_postparen_num.match(head):
            num = self.re_postparen_num.match(head).group('num')
            title_full = self.re_postparen_num.match(head).group('title').strip()

        elif self.re_korean.match(head):
            num = self.re_korean.match(head).group('num')
            title_full = self.re_korean.match(head).group('title').strip()
        else:  # roman
            num = self.re_roman.match(head).group('num')
            title_full = self.re_roman.match(head).group('title').strip()

        # 제목 끝에 '계속' 토큰 있는지
        if not re.search(r'(?:^|[\s,，])계속$', title_full):
            # '..., 계속' 형태가 아니면 continuation heading 아님
            return None

        base_title = re.sub(r'(?:[\s,，]*계속)$', '', title_full).strip()

        return {"base_no": num, "base_title": base_title, "tail": tail}
    
    def _remove_heading_prefix(self, text: str) -> str:
        """
        텍스트의 선두가 헤딩이면, 헤딩 토큰(번호+제목)을 제거하고 나머지 본문만 반환.
        """
        s = text.strip()
        for rx in (self.re_num_dotted, self.re_num_only, self.re_korean, self.re_roman, self.re_paren_num, self.re_postparen_num):
            m = rx.match(s)
            if m:
                # 제목 이후 나머지(공백 포함)를 본문으로 본다
                title = m.group("title").strip() if "title" in m.groupdict() else ""
                # 헤딩 패턴이 '번호 + 공백 + 제목' 구조라 제목 뒤부터가 잔여 본문
                after = s[m.end():].strip()
                return after
        return s

    def _pop_to_parent_level(self, stack: list, target_child_level: int) -> None:
        """
        새 노드 레벨이 L이라면, 부모 레벨은 L-1.
        스택을 부모 레벨까지만 남기도록 pop.
        """
        parent_level = max(0, target_child_level - 1)
        while len(stack) > parent_level:
            stack.pop()
    
    def _classify_heading(self, text: str) -> Optional[Tuple[int, str, str]]:
        s = text.strip()

        # L2+: 2.1, 2.1.3
        m = self.re_num_dotted.match(s)
        if m:
            num = m.group("num"); dots = num.count(".")
            level = 1 + dots
            return (level, num, m.group("title").strip())

        # L5: 1) 제목   ← 새로 추가
        m = self.re_postparen_num.match(s)
        if m:
            return (5, f'{m.group("num")})', m.group("title").strip())
        
        # L4: (1) 제목
        m = self.re_paren_num.match(s)
        if m:
            return (4, f'({m.group("num")})', m.group("title").strip())
        
        # L1: 2. 제목
        m = self.re_num_only.match(s)
        if m:
            return (1, m.group("num"), m.group("title").strip())

        # L3: 가. / Ⅰ.
        m = self.re_korean.match(s)
        if m:
            return (3, m.group("num"), m.group("title").strip())
        m = self.re_roman.match(s)
        if m:
            return (3, m.group("num"), m.group("title").strip())



        return None


    def _load_config(self, path: Path) -> Dict[str, Any]:
        if not path.exists():
            return {
                "notes": {
                    "anchor_id_candidates": ["toc_4"],
                    "anchor_text_candidates": ["주석"],
                    "currency_patterns": ["KRW", "원"],
                    "unit_patterns": ["백만원", "천원", "원"],
                    "skip_tables": [{"class": "nb"}],
                }
            }
        with path.open("r", encoding="utf-8") as f:
            return yaml.safe_load(f) or {}

    def _read_text_with_fallback(self, p: Path) -> str:
        for enc in ("utf-8", "cp949", "euc-kr"):
            try:
                return p.read_text(encoding=enc)
            except Exception:
                continue
        data = p.read_bytes()
        return data.decode("utf-8", errors="replace")

    def _find_note_section_nodes(self, soup: BeautifulSoup) -> Tuple[List[Tag], Optional[str]]:
        # 1) id 후보
        for aid in self.anchor_id_candidates:
            h3 = soup.find("h3", id=aid)
            if h3:
                return self._collect_until_section_end(h3), aid

        # 2) 텍스트 후보 (정확히 '주석'인 경우만)
        for h3 in soup.find_all("h3"):
            h3_text = self._textify(h3)
            if any(h3_text.strip() == t for t in self.anchor_text_candidates):
                return self._collect_until_section_end(h3), h3.get("id")

        return [], None


    def _collect_until_section_end(self, h3: Tag) -> List[Tag]:
        """
        '주석' h3 이후 노드들을 수집하되,
        - 다음 상위 헤더(h1/h2/h3)를 만나면 종료
        - 또는 _is_section_break_marker로 판정되면 종료
        """
        out: List[Tag] = []
        for sib in h3.next_siblings:
            if not isinstance(sib, Tag):
                continue

            # 어떤 상위 헤더를 만나도 주석 섹션 종료
            if sib.name in ("h1", "h2", "h3"):
                break

            # 설정 기반 브레이크 마커 감지
            if self._is_section_break_marker(sib):
                break

            out.append(sib)
        return out

    def _skip_leading_year_table(self, nodes: List[Tag]) -> int:
        i = 0
        if i < len(nodes) and nodes[i].name == "table":
            cls = nodes[i].get("class", [])
            if any(c in cls for c in self.skip_tables_by_class):
                i += 1
        return i

    def _is_text_container(self, node: Tag) -> bool:
        return node.name in ("p", "div")

    def _textify(self, node: Tag) -> str:
        # <br> → '\n' 로 유지
        for br in node.find_all("br"):
            br.replace_with("\n")
        # nbsp 정리
        txt = node.get_text(separator="\n", strip=True).replace("\xa0", " ")
        # 연속 공백만 압축하고, 줄바꿈은 살린다
        # (스페이스/탭만 하나로, \n은 그대로)
        txt = re.sub(r"[ \t]+", " ", txt)
        return txt

    def _infer_currency_from_unit_label(self, unit: Optional[str]) -> Optional[str]:
        if not unit:
            return None
        u = unit.strip()
        U = u.upper()
        # 원화 단서
        if "KRW" in U or "₩" in u or "\u20a9" in u:
            return "KRW"
        compact = re.sub(r"\s+", "", u)
        if any(tok in compact for tok in ["백만원", "천원", "억원", "조원", "원"]):
            return "KRW"
        # 기타 통화 (필요시 확장)
        if "USD" in U or "$" in u or "달러" in u:
            return "USD"
        if "EUR" in U or "€" in u or "유로" in u:
            return "EUR"
        if "JPY" in U or "엔" in u:
            return "JPY"
        return None

    def _guess_currency_unit(self, nodes: List[Tag]) -> Tuple[Optional[str], Optional[str]]:
        """
        섹션 초반부에서 통화/단위를 추정한다.
        - p/div 텍스트뿐 아니라 단위 전용 표(<table class="nb"> 등)도 같이 스캔
        - 단위만 잡히면 통화는 규칙으로 보강(KRW 등)
        """
        currency = None
        unit = None

        # 섹션 앞쪽 25개 노드 정도만 훑으면 충분 (필요시 조정)
        scan_nodes = nodes[:25]

        for node in scan_nodes:
            if not isinstance(node, Tag):
                continue

            # 1) 텍스트 블록
            if self._is_text_container(node):
                txt = self._textify(node)
                # 통화 단서
                if currency is None:
                    if re.search(r'\bKRW\b', txt, re.I) or "원" in txt:
                        currency = "KRW"
                # 단위 추출
                if unit is None:
                    unit = self._extract_unit_label_text(txt)

            # 2) 표 블록 (단위 전용 테이블 포함)
            if node.name == "table" and unit is None:
                unit = self._extract_unit_label_from_table(node) or unit
                # 표에서 단위만 잡혔으면 통화 보강
                if unit and currency is None:
                    currency = self._infer_currency_from_unit_label(unit)

            # 조기 종료
            if currency and unit:
                break

        # 단위만 있고 통화가 아직 None이면 마지막 보강 한 번 더
        if unit and not currency:
            currency = self._infer_currency_from_unit_label(unit)

        return currency, unit


    def _meta(self, anchor_id: Optional[str], currency: Optional[str] = None, unit_label: Optional[str] = None) -> Dict[str, Any]:
        return {
            "anchor_id": anchor_id,
            "currency": currency,
            "unit_label": unit_label,
            "source_html": str(Path(self.last_source).relative_to(ROOT)) if self.last_source else None,
        }

# -------------- quick test --------------
if __name__ == "__main__":
    import json

    # 연도만 바꿔서 테스트
    year = 2024

    ROOT = Path(__file__).resolve().parents[2]
    DATA_DIR = ROOT / "data"
    RAW_DIR = DATA_DIR / "raw"
    STRUCTURED_DIR = DATA_DIR / "structured"
    TABLES_DIR = DATA_DIR / "tables"

    PROCESSED_JSON = DATA_DIR / "processed" / "jsons" / str(year) / "notes.json"
    PROCESSED_TABLES_DIR = DATA_DIR / "processed" / "tables" / str(year)

    html_path = RAW_DIR / f"감사보고서_{year}.htm"
    if not html_path.exists():
        html_path = RAW_DIR / f"감사보고서_{year}.htm"
    assert html_path.exists(), f"RAW not found: {html_path}"

    parser = AuditReportParser()
    soup = parser.parse_html(html_path)

    sections = parser.extract_sections(soup)
    tables = parser.extract_tables(soup)

    print("# meta:", json.dumps(sections["meta"], ensure_ascii=False, indent=2))

    # 샘플로 L1 → L2 → L3 → L4 트리 출력
    def preview_text(nodes: List[Dict[str, Any]], indent: int = 0, limit_per_level: int = 2):
        for idx, nd in enumerate(nodes):
            if idx >= limit_per_level:
                print(" " * indent + "…")
                break
            print(" " * indent + f"- {nd['note_no']} {nd['note_title']}")
            if nd.get("subnotes"):
                preview_text(nd["subnotes"], indent + 2, limit_per_level)

    print("# TEXT TREE (preview)")
    preview_text(sections["notes"], indent=0, limit_per_level=2)

    # 표 개수 집계
    def count_tables(nodes: List[Dict[str, Any]]) -> int:
        total = 0
        for nd in nodes:
            total += len(nd.get("tables", []))
            total += count_tables(nd.get("subnotes", []))
        return total

    total_tables = count_tables(tables["notes"])
    print("# tables total:", total_tables)


    meta_csv_path = save_structured_outputs(
        year=year,
        structured_base_dir=STRUCTURED_DIR,
        notes_json_path=PROCESSED_JSON,
    )
    print(f"[structured] note_meta.csv -> {meta_csv_path}")
