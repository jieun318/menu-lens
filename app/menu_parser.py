"""
메뉴판 텍스트 파서 모듈 (Python 표준 라이브러리 re/unicodedata 전용)
- OCR 결과나 사용자가 직접 수정한 텍스트에서 메뉴 이름과 가격을 분리합니다.
- 규칙 전문: docs/ai/PARSER_RULES.md (JS parseLinesLocal 은 같은 규칙을 따라야 합니다)
- 반환 형식(고정): [{"raw_text": str, "price_text": str, "price_value": int|None}]
"""
import re
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

MIN_PRICE = 100
MAX_PRICE = 999999
MAX_NAME_LEN = 80
MAX_NOPRICE_LINE_LEN = 30  # 가격 없는 줄이 이보다 길면 설명문으로 보고 건너뜀

_LEADER_RE = re.compile(r"[·•…․‥.\-_~=*─━═▪■□◆◇○●▶▷▲△▼▽]{2,}")
_BULLET_RE = re.compile(r"^[\s\-*•·▪■□◆◇○●▶▷▲△▼▽☆★※#>+]+")
_NUMBERING_RE = re.compile(r"^\d{1,2}\s*[.)]\s+(?=[가-힣A-Za-z])")
_HAS_HANGUL = re.compile(r"[가-힣]")
_LETTER_RE = re.compile(r"[가-힣a-zA-Z]")
_DIGIT_NOISE_RE = re.compile(r"(?<![0-9A-Za-z가-힣])[0-9OoIl|][0-9OoIl|,.]*(?:(?![A-Za-z가-힣])|(?=원))")
_NOTE_START_RE = re.compile(r"^[※*]")
_ALL_PAREN_RE = re.compile(r"^[\(\[（【<].*[\)\]）】>]$")
_HEADER_WRAP_RE = re.compile(r"^(?:[\[<【\-=~*#]+)\s*[^\]>】]*\s*(?:[\]>】\-=~*#]+)$")
_SPACED_HANGUL_RE = re.compile(r"^(?:[가-힣]\s+){2,}[가-힣]$")
_JAMO_TOKEN_RE = re.compile(r"^[ㄱ-ㅎㅏ-ㅣᄀ-ᇿ]+$")
_FRACTION_RE = re.compile(r"\d+\s*/\s*\d+")
_TRAIL_PAREN_RE = re.compile(
    r"\s*[\(（]\s*(?:소|중|대|특|보통|곱빼기|\d+\s*인\s*(?:분|용)?|국내산|국산|[가-힣]{1,4}산|[\d/.,~\s]*(?:개|g|ml|L|㎖|인분)?)\s*[\)）]\s*$")

_NUM = r"(?:\d{1,3}(?:,\d{3})+|\d{4,6})"
_PRICE_RE = re.compile(
    r"(?<![\d.,/])(?:₩|\\|KRW|W)?\s*"
    r"(?:(?P<thou>\d{1,3}\.\d{3})|(?P<dec>\d{1,2}\.\d{1,2})|(?P<num>" + _NUM + r"))"
    r"\s*(?:원|won|WON|KRW|₩)?(?![\d.,/A-Za-z가-힣])")
_KOR_UNIT_RE = re.compile(
    r"(?<![\d.,/])(?:(?P<man>\d+(?:\.\d+)?)\s*만\s*(?:(?P<mcheon>\d+(?:\.\d+)?)\s*천)?|(?P<cheon>\d+(?:\.\d+)?)\s*천)"
    r"\s*원?(?![가-힣])")


def _normalize(line: str) -> str:
    line = unicodedata.normalize("NFKC", line)
    line = re.sub(r"[​-‏﻿\t]", " ", line)
    line = line.replace("￦", "₩")

    def fix(m: "re.Match[str]") -> str:
        tok = m.group(0)
        if sum(c.isdigit() for c in tok) < 1 or len(tok) < 4:
            return tok
        return tok.translate({ord("O"): "0", ord("o"): "0", ord("I"): "1", ord("l"): "1", ord("|"): "1"})

    return _DIGIT_NOISE_RE.sub(fix, line)


def _find_price(text: str) -> Optional[Tuple[int, int, int]]:
    """가장 앞의 유효한 가격 토큰 (start, end, value)."""
    best: Optional[Tuple[int, int, int]] = None
    for m in _PRICE_RE.finditer(text):
        if m.group("thou"):
            v = int(m.group("thou").replace(".", ""))
        elif m.group("dec"):
            v = int(round(float(m.group("dec")) * 1000))
        else:
            v = int(m.group("num").replace(",", ""))
        if MIN_PRICE <= v <= MAX_PRICE:
            best = (m.start(), m.end(), v)
            break
    for m in _KOR_UNIT_RE.finditer(text):
        if m.group("man"):
            v = int(round(float(m.group("man")) * 10000 + float(m.group("mcheon") or 0) * 1000))
        else:
            v = int(round(float(m.group("cheon")) * 1000))
        if MIN_PRICE <= v <= MAX_PRICE and (best is None or m.start() < best[0]):
            best = (m.start(), m.end(), v)
            break
    return best


def _clean_name(name: str) -> str:
    name = _FRACTION_RE.sub(lambda m: m.group(0).replace(" ", ""), name)
    name = re.sub(r"\s+", " ", name)
    tokens = name.split(" ")
    hangul_line = bool(_HAS_HANGUL.search(name))
    if hangul_line:
        tokens = [t for t in tokens if not _JAMO_TOKEN_RE.match(t) and t not in ("|", "l", "I", "ㅣ")]
        while tokens and re.fullmatch(r"[A-Za-z]|[^\w가-힣]+", tokens[0]):
            tokens.pop(0)
        while tokens and re.fullmatch(r"[A-Za-z]|[^\w가-힣]+", tokens[-1]):
            tokens.pop()
    name = " ".join(tokens).strip(" -:|/\\,.·•~_=*'\"`")
    trimmed = _TRAIL_PAREN_RE.sub("", name).strip()
    if len(_HAS_HANGUL.findall(trimmed)) >= 2 or (not _HAS_HANGUL.search(name) and len(trimmed) >= 3):
        name = trimmed
    name = re.sub(r"\(\s*\)|（\s*）", "", name).strip(" -:|/\\,.·•~_=*")
    return name[:MAX_NAME_LEN]


def _valid_name(name: str) -> bool:
    if not name or not _LETTER_RE.search(name):
        return False
    if _HAS_HANGUL.search(name):
        return True
    return len(re.findall(r"[A-Za-z]", name)) >= 3  # 한글 없는 줄은 라틴 3자 이상(잡음 'aa','Il' 제외)


def _noise_ratio_ok(line: str) -> bool:
    s = re.sub(r"\s+", "", line)
    if not s:
        return False
    good = sum(1 for c in s if c.isalnum() or "가" <= c <= "힣" or c in ",.원₩()/")
    return good / len(s) >= 0.5


def _fmt(v: int) -> str:
    return f"{v:,}원"


def parse_menu_text(raw_text: str) -> List[Dict[str, Any]]:
    """
    지원 예시:
      김치찌개 9,000원   -> ("김치찌개", "9,000원", 9000)
      순대국 10000       -> ("순대국", "10,000원", 10000)
      제육볶음 ..... 11.5 -> ("제육볶음", "11,500원", 11500)
      김치찌개 / 9,000   -> 이름 줄과 가격 줄이 분리되어도 연결
    """
    items: List[Dict[str, Any]] = []
    if not raw_text:
        return items

    price_only_run: List[int] = []   # 연속된 가격 전용 줄의 값
    unpriced_tail: List[int] = []    # 가격이 아직 없는 마지막 연속 항목들의 items 인덱스

    def flush_prices() -> None:
        nonlocal price_only_run
        run = price_only_run
        price_only_run = []
        if not run or not unpriced_tail:
            return
        if len(run) == 1:
            targets = unpriced_tail[-1:]
        elif len(unpriced_tail) >= len(run):
            targets = unpriced_tail[-len(run):]  # 열 배치: 이름 블록 뒤에 가격 블록
        else:
            return
        for ti, v in zip(targets, run):
            items[ti]["price_value"] = v
            items[ti]["price_text"] = _fmt(v)
            unpriced_tail.remove(ti)

    for raw_line in raw_text.splitlines():
        line = _normalize(raw_line).strip()
        if len(line) < 2 and not line.isdigit():
            continue
        if not line:
            continue

        pre = line
        line = _LEADER_RE.sub(" ", line)
        line = _BULLET_RE.sub("", line).strip() if not _NOTE_START_RE.match(line) else line
        if _NOTE_START_RE.match(line):
            continue  # 안내문(※, *)
        line = _NUMBERING_RE.sub("", line).strip()
        if not line or not _noise_ratio_ok(line):
            continue

        price = _find_price(line)

        # 가격 전용 줄
        if price and not _LETTER_RE.search(line[:price[0]] + line[price[1]:]):
            price_only_run.append(price[2])
            continue
        flush_prices()

        if any(r.match(x) for x in (pre, line) for r in (_ALL_PAREN_RE, _HEADER_WRAP_RE, _SPACED_HANGUL_RE)):
            continue  # 설명 줄·구분/제목 줄

        if price:
            before, after = line[:price[0]], line[price[1]:]
            name_src = before if _LETTER_RE.search(before) else after
            name = _clean_name(name_src)
            if _valid_name(name) and len(name) >= 2:
                items.append({"raw_text": name, "price_text": _fmt(price[2]), "price_value": price[2]})
                unpriced_tail.clear()
                continue
            continue  # 이름이 없거나 너무 짧음(예: '소 8,000 대 12,000' 의 두 번째 조각)

        # 가격 없는 줄
        if len(line) > MAX_NOPRICE_LINE_LEN or re.search(r"[.。]$|(?:다|요|니다)[.!]?$", line) and len(line) > 12:
            continue
        name = _clean_name(line)
        if _valid_name(name) and len(name) >= 2:
            items.append({"raw_text": name, "price_text": "", "price_value": None})
            unpriced_tail.append(len(items) - 1)

    flush_prices()
    return items
