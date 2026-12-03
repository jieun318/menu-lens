"""
메뉴 번역·설명·로마자 표기·식단 분석 모듈 (외부 라이브러리 0%)
"""
import re
from typing import Dict, List, Any, Optional, Tuple

from app import ai_client
from app.database import lookup_dish, save_cache, normalize_name, get_ai_enrichment, put_ai_enrichment

_CHO = ["g", "kk", "n", "d", "tt", "r", "m", "b", "pp", "s", "ss", "", "j", "jj", "ch", "k", "t", "p", "h"]
_JUNG = ["a", "ae", "ya", "yae", "eo", "e", "yeo", "ye", "o", "wa", "wae", "oe", "yo", "u", "wo", "we", "wi", "yu", "eu", "ui", "i"]
_JONG = {
    1: ("k", "", 0), 2: ("k", "", 1), 3: ("k", "k", 9), 4: ("n", "", 2), 5: ("n", "n", 12), 6: ("n", "n", None),
    7: ("t", "", 3), 8: ("l", "", 5), 9: ("k", "l", 0), 10: ("m", "l", 6), 11: ("l", "l", 7), 12: ("l", "l", 9),
    13: ("l", "l", 16), 14: ("p", "l", 17), 15: ("l", "l", None), 16: ("m", "", 6), 17: ("p", "", 7),
    18: ("p", "p", 9), 19: ("t", "", 9), 20: ("t", "", 10), 21: ("ng", None, None), 22: ("t", "", 12),
    23: ("t", "", 14), 24: ("k", "", 15), 25: ("t", "", 16), 26: ("p", "", 17), 27: ("t", "", None),
}
_NASAL = {"k": "ng", "t": "n", "p": "m"}


def _decompose(ch: str) -> Optional[List[Any]]:
    code = ord(ch)
    if 0xAC00 <= code <= 0xD7A3:
        off = code - 0xAC00
        return [off // 588, (off % 588) // 28, off % 28]
    return None


def _romanize_run(run: str) -> str:
    syl = [_decompose(c) for c in run]
    coda: List[str] = [""] * len(syl)
    for i, s in enumerate(syl):
        if s[2] == 0:
            continue
        nxt = syl[i + 1] if i + 1 < len(syl) else None
        j = s[2]
        rep, stay, move = _JONG[j]
        if nxt is None:
            coda[i] = rep
            continue
        c = nxt[0]
        if c == 11 and j != 21:
            if nxt[1] == 20 and j in (7, 25):
                coda[i] = ""
                nxt[0] = 12 if j == 7 else 14
            else:
                coda[i] = stay or ""
                if move is not None:
                    nxt[0] = move
            continue
        if j in (27, 6, 15) and c in (0, 3, 12):
            nxt[0] = {0: 15, 3: 16, 12: 14}[c]
            coda[i] = {27: "", 6: "n", 15: "l"}[j]
            continue
        if rep in _NASAL and c in (2, 6):
            rep = _NASAL[rep]
        elif c == 5:
            if rep in ("k", "p"):
                rep, nxt[0] = _NASAL[rep], 2
            elif rep == "t":
                rep, nxt[0] = "n", 2
            elif rep in ("m", "ng"):
                nxt[0] = 2
            elif rep == "n":
                rep = "l"
        elif rep == "l" and c == 2:
            nxt[0] = 5
        coda[i] = rep
    out = []
    for i, s in enumerate(syl):
        cho = ("l" if (i > 0 and coda[i - 1] == "l") else "r") if s[0] == 5 else _CHO[s[0]]
        out.append(cho + _JUNG[s[1]] + coda[i])
    return "".join(out)


def romanize_korean(text: str) -> str:
    out: List[str] = []
    run: List[str] = []
    for ch in text or "":
        if _decompose(ch):
            run.append(ch)
        else:
            if run:
                out.append(_romanize_run("".join(run)))
                run = []
            out.append(ch)
    if run:
        out.append(_romanize_run("".join(run)))
    res = "".join(out).strip()
    return res[:1].upper() + res[1:] if res else ""


_LABELS: Dict[str, Tuple[str, str, str, str, str]] = {
    "pork": ("Pork", "猪肉", "Thịt lợn", "돼지고기", "豚肉"),
    "beef": ("Beef", "牛肉", "Thịt bò", "소고기", "牛肉"),
    "pork_beef": ("Pork or Beef", "猪肉或牛肉", "Thịt lợn hoặc bò", "돼지·소고기", "豚肉・牛肉"),
    "chicken": ("Chicken", "鸡肉", "Thịt gà", "닭고기", "鶏肉"),
    "offal": ("Offal (pork/beef)", "内脏（猪/牛）", "Nội tạng", "내장류(돼지/소)", "ホルモン（豚/牛）"),
    "sausage": ("Sausage (pork/blood)", "香肠（猪肉/血）", "Dồi/xúc xích", "순대·소시지", "スンデ・ソーセージ"),
    "shrimp": ("Shrimp", "虾", "Tôm", "새우", "エビ"),
    "squid": ("Squid/Octopus", "鱿鱼/章鱼", "Mực/Bạch tuộc", "오징어·낙지류", "イカ・タコ"),
    "crab": ("Crab", "蟹", "Cua", "게", "カニ"),
    "shellfish": ("Shellfish", "贝类", "Hải sản có vỏ", "조개·어패류", "貝類"),
    "seafood": ("Seafood", "海鲜", "Hải sản", "해산물", "海鮮"),
    "tuna": ("Tuna", "金枪鱼", "Cá ngừ", "참치", "ツナ"),
    "fish": ("Fish", "鱼", "Cá", "생선", "魚"),
    "egg": ("Egg", "鸡蛋", "Trứng", "달걀", "卵"),
    "mayo": ("Mayonnaise", "蛋黄酱", "Sốt mayonnaise", "마요네즈", "マヨネーズ"),
    "cheese": ("Cheese/Dairy", "奶酪/乳制品", "Phô mai/Sữa", "치즈·유제품", "チーズ・乳製品"),
    "rose": ("Creamy Rosé Sauce", "奶油罗杰酱", "Sốt kem rosé", "크림 로제소스", "クリームロゼソース"),
    "rice_cake": ("100% Rice Cake", "纯大米年糕", "Bánh gạo", "쌀떡", "お米の餅"),
    "wheat_cake": ("Wheat Tteokbokki Cake", "小麦年糕", "Bánh bột mì", "밀떡", "小麦の餅"),
    "noodles": ("Noodles/Flour", "面条/面粉", "Mì/bột mì", "면·밀가루", "麺・小麦粉"),
    "bread": ("Bread/Flour", "面包/面粉", "Bánh mì", "빵·밀가루", "パン・小麦粉"),
    "buckwheat": ("Buckwheat noodles", "荞麦面", "Mì kiều mạch", "메밀면", "そば"),
    "soy": ("Soy", "大豆", "Đậu nành", "두부·콩", "大豆"),
    "sauce": ("Soy/Bean paste sauce", "酱油/大酱", "Tương/nước tương", "장류 양념", "醤油・味噌だれ"),
    "sesame": ("Sesame", "芝麻", "Mè", "참깨·참기름", "ごま"),
    "peanut": ("Peanut", "花生", "Đậu phộng", "땅콩", "ピーナッツ"),
    "kimchi": ("Kimchi (may contain salted shrimp)", "泡菜（可能含虾酱）", "Kim chi", "김치(젓갈 가능)", "キムチ"),
    "dumpling": ("Dumpling", "饺子", "Bánh xếp", "만두", "餃子"),
    "fried": ("Fried/Pancake", "油炸/煎饼", "Chiên/bánh xèo", "튀김·전", "揚げ物・チヂミ"),
    "alcohol": ("Alcohol", "含酒精", "Có cồn", "주류", "アルコール"),
    "spicy": ("Spicy", "辣", "Cay", "매운맛", "辛口"),
    "very_spicy": ("Extra Spicy (Fiery)", "特辣", "Rất cay", "아주 매운맛", "激辛"),
    "stew": ("Stew", "炖菜/锅", "Lẩu/canh hầm", "찌개·전골", "チゲ・鍋"),
    "soup": ("Soup", "汤", "Canh/súp", "국·탕", "スープ"),
    "rice": ("Rice dish", "米饭类", "Món cơm", "밥 요리", "ご飯もの"),
    "meat": ("Meat", "肉类", "Thịt", "육류", "肉類"),
}

_KEYWORD_RULES: List[Tuple[str, str, List[str], List[str], int, Optional[str]]] = [
    ("불떡볶이", "very_spicy", ["seafood"], ["SOY", "WHEAT"], 3, "청양고추·매운 특제양념"),
    ("불닭", "very_spicy", ["meat"], ["CHICKEN"], 3, "매운 불닭 양념"),
    ("불쭈꾸미", "very_spicy", ["seafood"], ["SQUID"], 3, "쭈꾸미·매운 양념"),
    ("불막창", "very_spicy", ["pork", "beef", "meat"], ["PORK", "BEEF"], 3, "막창·매운 양념"),
    ("불족발", "very_spicy", ["pork", "meat"], ["PORK", "SOY", "WHEAT"], 3, "족발·매운 양념"),
    ("쌀떡", "rice_cake", [], [], 0, "쌀떡"),
    ("밀떡", "wheat_cake", [], ["WHEAT"], 0, "밀떡"),
    ("로제", "rose", ["dairy"], ["MILK"], 1, "생크림·우유 로제소스"),
    ("참치", "tuna", ["seafood"], [], 0, "참치"),
    ("마요", "mayo", ["egg"], ["EGG", "SOY"], 0, "마요네즈"),
    ("돼지", "pork", ["pork", "meat"], ["PORK"], 0, None),
    ("삼겹", "pork", ["pork", "meat"], ["PORK"], 0, None),
    ("목살", "pork", ["pork", "meat"], ["PORK"], 0, None),
    ("항정", "pork", ["pork", "meat"], ["PORK"], 0, None),
    ("앞다리", "pork", ["pork", "meat"], ["PORK"], 0, None),
    ("껍데기", "pork", ["pork", "meat"], ["PORK"], 0, None),
    ("돈까스", "pork", ["pork", "meat"], ["PORK", "WHEAT", "EGG"], 0, None),
    ("돈가스", "pork", ["pork", "meat"], ["PORK", "WHEAT", "EGG"], 0, None),
    ("보쌈", "pork", ["pork", "meat"], ["PORK", "SOY"], 0, None),
    ("제육", "pork", ["pork", "meat"], ["PORK", "SOY", "WHEAT"], 2, None),
    ("두루치기", "pork", ["pork", "meat"], ["PORK", "SOY"], 2, None),
    ("족발", "pork", ["pork", "meat"], ["PORK", "SOY", "WHEAT"], 0, None),
    ("감자탕", "pork", ["pork", "meat"], ["PORK", "SOY"], 2, None),
    ("탕수육", "pork", ["pork", "meat"], ["PORK", "WHEAT", "EGG", "SOY"], 0, None),
    ("꿔바로우", "pork", ["pork", "meat"], ["PORK", "WHEAT", "EGG", "SOY"], 0, None),
    ("햄", "pork", ["pork", "meat"], ["PORK"], 0, None),
    ("소시지", "pork", ["pork", "meat"], ["PORK"], 0, None),
    ("베이컨", "pork", ["pork", "meat"], ["PORK"], 0, None),
    ("스팸", "pork", ["pork", "meat"], ["PORK"], 0, None),
    ("곱창", "offal", ["pork", "beef", "meat"], ["PORK", "BEEF"], 0, None),
    ("막창", "offal", ["pork", "beef", "meat"], ["PORK", "BEEF"], 0, None),
    ("대창", "offal", ["pork", "beef", "meat"], ["PORK", "BEEF"], 0, None),
    ("내장", "offal", ["pork", "beef", "meat"], ["PORK", "BEEF"], 0, None),
    ("순대", "sausage", ["pork", "meat"], ["PORK", "SOY"], 0, None),
    ("수육", "pork_beef", ["pork", "beef", "meat"], ["PORK", "BEEF"], 0, None),
    ("갈비", "pork_beef", ["pork", "beef", "meat"], ["PORK", "BEEF", "SOY", "WHEAT"], 0, None),
    ("소고기", "beef", ["beef", "meat"], ["BEEF"], 0, None),
    ("쇠고기", "beef", ["beef", "meat"], ["BEEF"], 0, None),
    ("한우", "beef", ["beef", "meat"], ["BEEF"], 0, None),
    ("불고기", "beef", ["beef", "meat"], ["BEEF", "SOY", "WHEAT", "SESAME"], 0, None),
    ("육회", "beef", ["beef", "meat"], ["BEEF", "SESAME", "EGG"], 0, None),
    ("육개장", "beef", ["beef", "meat"], ["BEEF", "SOY", "SESAME"], 2, None),
    ("곰탕", "beef", ["beef", "meat"], ["BEEF"], 0, None),
    ("사골", "beef", ["beef", "meat"], ["BEEF"], 0, None),
    ("차돌", "beef", ["beef", "meat"], ["BEEF"], 0, None),
    ("등심", "beef", ["beef", "meat"], ["BEEF"], 0, None),
    ("안심", "beef", ["beef", "meat"], ["BEEF"], 0, None),
    ("스테이크", "beef", ["beef", "meat"], ["BEEF"], 0, None),
    ("닭갈비", "chicken", ["meat"], ["CHICKEN", "SOY", "WHEAT"], 2, None),
    ("닭", "chicken", ["meat"], ["CHICKEN"], 0, None),
    ("치킨", "chicken", ["meat"], ["CHICKEN", "WHEAT", "EGG"], 0, None),
    ("새우", "shrimp", ["seafood"], ["SHRIMP"], 0, None),
    ("오징어", "squid", ["seafood"], ["SQUID"], 0, None),
    ("낙지", "squid", ["seafood"], ["SQUID"], 0, None),
    ("문어", "squid", ["seafood"], ["SQUID"], 0, None),
    ("쭈꾸미", "squid", ["seafood"], ["SQUID"], 0, None),
    ("주꾸미", "squid", ["seafood"], ["SQUID"], 0, None),
    ("한치", "squid", ["seafood"], ["SQUID"], 0, None),
    ("꽃게", "crab", ["seafood"], ["CRAB"], 0, None),
    ("대게", "crab", ["seafood"], ["CRAB"], 0, None),
    ("게장", "crab", ["seafood"], ["CRAB", "SOY"], 0, None),
    ("게살", "crab", ["seafood"], ["CRAB"], 0, None),
    ("조개", "shellfish", ["seafood"], ["SHELLFISH"], 0, None),
    ("바지락", "shellfish", ["seafood"], ["SHELLFISH"], 0, None),
    ("홍합", "shellfish", ["seafood"], ["SHELLFISH"], 0, None),
    ("전복", "shellfish", ["seafood"], ["SHELLFISH"], 0, None),
    ("꼬막", "shellfish", ["seafood"], ["SHELLFISH"], 0, None),
    ("굴", "shellfish", ["seafood"], ["SHELLFISH"], 0, None),
    ("해물", "seafood", ["seafood"], ["SQUID", "SHRIMP", "SHELLFISH", "CRAB"], 0, None),
    ("해산물", "seafood", ["seafood"], ["SQUID", "SHRIMP", "SHELLFISH", "CRAB"], 0, None),
    ("어묵", "fish", ["seafood"], ["WHEAT"], 0, None),
    ("오뎅", "fish", ["seafood"], ["WHEAT"], 0, None),
    ("멸치", "fish", ["seafood"], [], 0, None),
    ("생선", "fish", ["seafood"], [], 0, None),
    ("고등어", "fish", ["seafood"], [], 0, None),
    ("갈치", "fish", ["seafood"], [], 0, None),
    ("연어", "fish", ["seafood"], [], 0, None),
    ("장어", "fish", ["seafood"], [], 0, None),
    ("아구", "fish", ["seafood"], [], 0, None),
    ("아귀", "fish", ["seafood"], [], 0, None),
    ("명태", "fish", ["seafood"], [], 0, None),
    ("동태", "fish", ["seafood"], [], 0, None),
    ("북어", "fish", ["seafood"], [], 0, None),
    ("황태", "fish", ["seafood"], [], 0, None),
    ("초밥", "fish", ["seafood"], ["SOY", "WHEAT"], 0, None),
    ("회덮밥", "fish", ["seafood"], ["SOY", "SESAME"], 1, None),
    ("물회", "fish", ["seafood"], ["SOY", "SESAME"], 2, None),
    ("매운탕", "fish", ["seafood"], ["SOY"], 2, None),
    ("젓갈", "seafood", ["seafood"], ["SHRIMP"], 0, None),
    ("김치", "kimchi", ["seafood"], ["SHRIMP"], 1, None),
    ("깍두기", "kimchi", ["seafood"], ["SHRIMP"], 1, None),
    ("냉면", "buckwheat", [], ["BUCKWHEAT", "WHEAT"], 0, None),
    ("메밀", "buckwheat", [], ["BUCKWHEAT", "WHEAT"], 0, None),
    ("막국수", "buckwheat", [], ["BUCKWHEAT", "WHEAT"], 1, None),
    ("국수", "noodles", [], ["WHEAT"], 0, None),
    ("라면", "noodles", [], ["WHEAT", "SOY"], 2, None),
    ("우동", "noodles", [], ["WHEAT", "SOY"], 0, None),
    ("수제비", "noodles", [], ["WHEAT"], 0, None),
    ("짜장", "noodles", [], ["WHEAT", "SOY", "PORK"], 0, None),
    ("짬뽕", "noodles", ["seafood"], ["WHEAT", "SQUID", "SHRIMP", "PORK"], 2, None),
    ("파스타", "noodles", [], ["WHEAT", "MILK"], 0, None),
    ("피자", "bread", ["dairy"], ["WHEAT", "MILK"], 0, None),
    ("버거", "bread", ["meat"], ["WHEAT", "EGG", "MILK", "BEEF"], 0, None),
    ("샌드위치", "bread", [], ["WHEAT", "EGG", "MILK"], 0, None),
    ("토스트", "bread", [], ["WHEAT", "EGG", "MILK"], 0, None),
    ("빵", "bread", [], ["WHEAT", "EGG", "MILK"], 0, None),
    ("케이크", "bread", ["dairy", "egg"], ["WHEAT", "EGG", "MILK"], 0, None),
    ("면", "noodles", [], ["WHEAT"], 0, None),
    ("만두", "dumpling", ["pork", "meat"], ["PORK", "WHEAT", "SOY", "SESAME"], 0, None),
    ("튀김", "fried", [], ["WHEAT", "EGG"], 0, None),
    ("부침", "fried", [], ["WHEAT", "EGG"], 0, None),
    ("파전", "fried", [], ["WHEAT", "EGG"], 0, None),
    ("$전", "fried", [], ["WHEAT", "EGG"], 0, None),
    ("까스", "fried", [], ["WHEAT", "EGG"], 0, None),
    ("두부", "soy", [], ["SOY"], 0, None),
    ("순두부", "soy", [], ["SOY"], 1, None),
    ("된장", "sauce", [], ["SOY", "WHEAT"], 0, None),
    ("청국장", "sauce", [], ["SOY"], 0, None),
    ("쌈장", "sauce", [], ["SOY", "WHEAT"], 0, None),
    ("고추장", "sauce", [], ["SOY", "WHEAT"], 2, None),
    ("간장", "sauce", [], ["SOY", "WHEAT"], 0, None),
    ("콩", "soy", [], ["SOY"], 0, None),
    ("비빔", "sesame", [], ["SESAME", "SOY"], 1, None),
    ("참기름", "sesame", [], ["SESAME"], 0, None),
    ("참깨", "sesame", [], ["SESAME"], 0, None),
    ("땅콩", "peanut", [], ["PEANUT"], 0, None),
    ("치즈", "cheese", ["dairy"], ["MILK"], 0, None),
    ("우유", "cheese", ["dairy"], ["MILK"], 0, None),
    ("라떼", "cheese", ["dairy"], ["MILK"], 0, None),
    ("크림", "cheese", ["dairy"], ["MILK"], 0, None),
    ("버터", "cheese", ["dairy"], ["MILK"], 0, None),
    ("요거트", "cheese", ["dairy"], ["MILK"], 0, None),
    ("아이스크림", "cheese", ["dairy"], ["MILK"], 0, None),
    ("계란", "egg", ["egg"], ["EGG"], 0, None),
    ("달걀", "egg", ["egg"], ["EGG"], 0, None),
    ("에그", "egg", ["egg"], ["EGG"], 0, None),
    ("오믈렛", "egg", ["egg"], ["EGG", "MILK"], 0, None),
    ("소주", "alcohol", ["alcohol"], [], 0, None),
    ("맥주", "alcohol", ["alcohol"], ["WHEAT"], 0, None),
    ("막걸리", "alcohol", ["alcohol"], ["WHEAT"], 0, None),
    ("와인", "alcohol", ["alcohol"], [], 0, None),
    ("사케", "alcohol", ["alcohol"], [], 0, None),
    ("위스키", "alcohol", ["alcohol"], [], 0, None),
    ("하이볼", "alcohol", ["alcohol"], [], 0, None),
    ("칵테일", "alcohol", ["alcohol"], [], 0, None),
    ("소맥", "alcohol", ["alcohol"], ["WHEAT"], 0, None),
    ("마라", "very_spicy", [], [], 3, "마라 향신료"),
    ("지옥", "very_spicy", [], [], 3, "매운 특제양념"),
    ("매운", "spicy", [], [], 2, None),
    ("매콤", "spicy", [], [], 2, None),
    ("얼큰", "spicy", [], [], 2, None),
    ("칼칼", "spicy", [], [], 2, None),
    ("청양", "very_spicy", [], [], 3, "청양고추"),
    ("찌개", "stew", [], [], 1, None),
    ("전골", "stew", [], [], 1, None),
    ("국밥", "soup", ["meat"], [], 0, None),
    ("해장국", "soup", ["meat"], [], 1, None),
    ("덮밥", "rice", [], ["SOY"], 0, None),
    ("볶음밥", "rice", [], ["EGG", "SOY"], 0, None),
]


def _kw_match(kw: str, name: str) -> bool:
    return name.endswith(kw[1:]) if kw.startswith("$") else kw in name


def _label(key: str, lang: str) -> str:
    en, zh, vi, ko, ja = _LABELS[key]
    return ko if lang == "ko" else ja if lang == "ja" else zh if lang == "zh" else vi if lang == "vi" else en


_PLACEHOLDER_ING = {"name_ko": "상세 재료 확인 필요", "name_en": "Confirm with staff", "diet_flags": [], "is_main": True}

_EST_DESC = {
    "ko": "사전에 없는 메뉴로, 메뉴명 키워드를 바탕으로 기본 재료와 특징을 분석했습니다. 정확한 알레르기 정보는 식당에 확인해 주세요.",
    "zh": "词典中暂无此菜品，以上为关键词基础分析结果。准确食材与过敏原信息请向店员确认。",
    "vi": "Món chưa có trong từ điển, đây là phân tích cơ bản theo từ khóa. Vui lòng hỏi nhân viên về nguyên liệu và dị ứng.",
    "ja": "辞書に未登録のメニューのため、キーワードから基本情報を分析しました。正確な食材・アレルギーは店員さんにご確認ください。",
    "en": "Not in the dictionary; analyzed from Korean menu keywords. Please confirm exact ingredients and allergens with staff.",
}


def _variant_title(raw_name: str, roman: str, dict_tr: str, kw_labels: List[str], lang: str) -> str:
    if lang == "ko":
        return raw_name
    hints = [_label(k, lang) for k in kw_labels[:2]]
    if hints:
        sep = "・" if lang == "ja" else " / "
        return f"{roman}（{sep.join(hints)}）" if lang in ("ja", "zh") else f"{roman} ({sep.join(hints)})"
    if dict_tr and dict_tr != raw_name:
        if lang == "ja":
            return f"{roman}（{dict_tr}系）"
        if lang == "zh":
            return f"{roman}（{dict_tr}类）"
        return f"{roman} ({dict_tr})"
    return roman or raw_name


def keyword_estimate(raw_name: str) -> Dict[str, Any]:
    labels: List[str] = []
    diet_flags = set()
    allergens = set()
    ingredients: List[Dict[str, Any]] = []
    seen_ing = set()
    spice = 0
    for kw, label_key, d_flags, al_codes, sp, ing_ko_override in _KEYWORD_RULES:
        if _kw_match(kw, raw_name):
            labels.append(label_key)
            diet_flags.update(d_flags)
            allergens.update(al_codes)
            spice = max(spice, sp)
            ing_name = ing_ko_override or kw.lstrip("$")
            if (d_flags or al_codes or ing_ko_override) and ing_name not in seen_ing:
                seen_ing.add(ing_name)
                ingredients.append({"name_ko": ing_name, "name_en": _LABELS[label_key][0], "diet_flags": list(d_flags), "is_main": True})
    return {"labels": list(dict.fromkeys(labels)), "diet_flags": diet_flags, "allergens": allergens, "spice": spice, "ingredients": ingredients}


def estimate_unknown_dish(raw_name: str, lang: str) -> Dict[str, Any]:
    roman = romanize_korean(raw_name) or raw_name
    kw = keyword_estimate(raw_name)
    kw_al, kw_fl = _harmonize(kw["allergens"], kw["diet_flags"])
    tr_name = _variant_title(raw_name, roman, "", kw["labels"], lang)
    return {
        "dish_id": None, "name_ko": raw_name, "romanization": roman, "category": "미등록",
        "spice_level": kw["spice"], "spice_info": "estimated" if kw["spice"] > 0 else "unknown",
        "translated_name": tr_name, "description": _EST_DESC.get(lang, _EST_DESC["en"]),
        "ingredients": kw["ingredients"] or [dict(_PLACEHOLDER_ING)],
        "diet_flags": kw_fl, "allergens": kw_al, "source": "estimated",
        "is_estimated": True, "allergen_info": "unknown", "lang_fallback": False,
    }


_ALLERGEN_TO_DIET = {
    "PORK": {"pork", "meat"}, "BEEF": {"beef", "meat"}, "CHICKEN": {"meat"},
    "SHRIMP": {"seafood"}, "CRAB": {"seafood"}, "SQUID": {"seafood"}, "SHELLFISH": {"seafood"},
    "MILK": {"dairy"}, "EGG": {"egg"},
}
_DIET_TO_ALLERGEN = {"pork": {"PORK"}, "beef": {"BEEF"}}
_TEXT_CLUES: List[Tuple[Any, set, set]] = [
    (re.compile(r"\b(pork|bacon|ham|sausage)\b|돼지|삼겹|猪|豚|ポーク", re.I), {"PORK"}, {"pork", "meat"}),
    (re.compile(r"\b(beef|brisket|steak)\b|소고기|쇠고기|牛|ビーフ", re.I), {"BEEF"}, {"beef", "meat"}),
    (re.compile(r"\bchicken\b|닭|鸡|鶏|チキン", re.I), {"CHICKEN"}, {"meat"}),
    (re.compile(r"\b(shrimps?|prawns?)\b|새우|虾|エビ|海老", re.I), {"SHRIMP"}, {"seafood"}),
    (re.compile(r"\b(squid|octopus|cuttlefish)\b|오징어|낙지|문어|イカ|タコ", re.I), {"SQUID"}, {"seafood"}),
    (re.compile(r"\bcrabs?\b|꽃게|蟹|カニ", re.I), {"CRAB"}, {"seafood"}),
    (re.compile(r"\b(clams?|mussels?|oysters?|shellfish|abalone|seafood)\b|조개|굴|전복|해물|貝|アサリ|カキ|アワビ|海鮮", re.I), {"SHELLFISH"}, {"seafood"}),
    (re.compile(r"\btuna\b|참치|金枪鱼|ツナ", re.I), set(), {"seafood"}),
    (re.compile(r"\bmayonnaise\b|마요네즈|蛋黄酱|マヨネーズ", re.I), {"EGG", "SOY"}, {"egg"}),
]


def _text_clues(text: str) -> Tuple[set, set]:
    al: set = set()
    fl: set = set()
    for rx, a, f in _TEXT_CLUES:
        if text and rx.search(text):
            al |= a
            fl |= f
    return al, fl


def _harmonize(allergens, diet_flags, text: str = "") -> Tuple[List[str], List[str]]:
    al, fl = set(allergens), set(diet_flags)
    t_al, t_fl = _text_clues(text)
    al |= t_al
    fl |= t_fl
    for a in list(al):
        fl |= _ALLERGEN_TO_DIET.get(a, set())
    for f in list(fl):
        al |= _DIET_TO_ALLERGEN.get(f, set())
    return sorted(al), sorted(fl)


def one_line(text: Any, limit: int = 180) -> str:
    t = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(t) <= limit:
        return t
    m = re.search(r"(?<=[。！？])|(?<=[.!?])\s+", t)
    if m and m.start() >= 25:
        t = t[:m.start()].strip()
    if len(t) <= limit:
        return t
    cut = t[:limit]
    sp = cut.rfind(" ")
    if sp >= limit // 2:
        cut = cut[:sp]
    return cut.rstrip(" ,;:、，.") + "…"


_AI_MEM_CACHE: Dict[Tuple[str, str], Dict[str, Any]] = {}
_AI_MEM_MAX = 500


def _mem_get(raw_name: str, lang: str) -> Optional[Dict[str, Any]]:
    key = (normalize_name(raw_name), lang)
    hit = _AI_MEM_CACHE.get(key)
    if hit is not None:
        return hit
    try:
        payload = get_ai_enrichment(key[0], lang)
    except Exception:
        return None
    if not payload:
        return None
    try:
        clean = ai_client._sanitize(payload, str(payload.get("name_ko") or raw_name))
    except Exception:
        return None
    if not clean.get("translated_name"):
        return None
    clean["model"] = str(payload.get("model") or "")
    _mem_store(key, clean)
    return clean


def _mem_store(key: Tuple[str, str], ai: Dict[str, Any]) -> None:
    if len(_AI_MEM_CACHE) >= _AI_MEM_MAX:
        _AI_MEM_CACHE.clear()
    _AI_MEM_CACHE[key] = ai


def _mem_put(raw_name: str, lang: str, ai: Dict[str, Any]) -> None:
    key = (normalize_name(raw_name), lang)
    _mem_store(key, ai)
    try:
        put_ai_enrichment(key[0], lang, ai, str(ai.get("model") or ""))
    except Exception:
        pass


def _union_ingredients(primary: List[Dict[str, Any]], secondary: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = [dict(i) for i in primary if i.get("name_ko") and i.get("name_ko") != _PLACEHOLDER_ING["name_ko"]]
    seen = {i.get("name_ko") for i in out}
    for i in secondary:
        nk = i.get("name_ko")
        if nk and nk != _PLACEHOLDER_ING["name_ko"] and nk not in seen:
            out.append({"name_ko": nk, "name_en": i.get("name_en", ""), "diet_flags": list(i.get("diet_flags", [])), "is_main": bool(i.get("is_main", True))})
            seen.add(nk)
    return out or [dict(_PLACEHOLDER_ING)]


def _merge_ai_result(raw_name: str, lang: str, ai: Dict[str, Any], found: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    base = estimate_unknown_dish(raw_name, lang=lang)
    ai_ings = [{"name_ko": i["name_ko"], "name_en": i.get("name_en", ""), "diet_flags": [], "is_main": True} for i in ai.get("ingredients", [])]
    merged = dict(base)
    allergens = set(ai.get("allergens", [])) | set(base["allergens"])
    diet = set(ai.get("diet_flags", [])) | set(base["diet_flags"])
    spice = max(int(ai.get("spice_level", 0)), base["spice_level"])
    ai_desc = one_line(ai.get("description"))

    if found is not None:
        exact = found.get("source") == "dict"
        if exact:
            allergens |= set(found.get("allergens", []))
            diet |= set(found.get("diet_flags", []))
            spice = max(spice, int(found.get("spice_level", 0) or 0))
            ingredients = _union_ingredients(found.get("ingredients", []), ai_ings or base["ingredients"])
            keep_dict = found.get("translation_lang", lang) == lang and bool(found.get("description"))
            merged = dict(found)
            merged["translated_name"] = raw_name if lang == "ko" else (found["translated_name"] if keep_dict and found.get("translated_name") != found.get("name_ko") else ai["translated_name"])
            merged["description"] = one_line(found.get("description")) if keep_dict else ai_desc
            al_h, fl_h = _harmonize(allergens, diet, str(found.get("description") or "") + " " + ai_desc)
            allergens, diet = set(al_h), set(fl_h)
            merged["romanization"] = found.get("romanization") or romanize_korean(raw_name)
            merged["category"] = found.get("category") or "한식"
            merged["source"] = "ai"
        else:
            ingredients = _union_ingredients(ai_ings, base["ingredients"] if not ai_ings else [])
            merged = dict(base)
            merged["translated_name"] = raw_name if lang == "ko" else ai["translated_name"]
            merged["description"] = ai_desc
            al_h, fl_h = _harmonize(allergens, diet, ai_desc)
            allergens, diet = set(al_h), set(fl_h)
            merged["romanization"] = romanize_korean(raw_name) or raw_name
            merged["category"] = found.get("category") or "AI 분석"
            merged["source"] = "ai"
    else:
        ingredients = _union_ingredients(ai_ings, base["ingredients"] if not ai_ings else [])
        merged["translated_name"] = raw_name if lang == "ko" else ai["translated_name"]
        merged["description"] = ai_desc
        merged["category"] = "AI 분석"
        merged["source"] = "ai"
        al_h, fl_h = _harmonize(allergens, diet, ai_desc)
        allergens, diet = set(al_h), set(fl_h)

    merged.update({
        "name_ko": raw_name, "spice_level": spice, "spice_info": "estimated",
        "ingredients": ingredients, "allergens": sorted(allergens), "diet_flags": sorted(diet),
        "is_estimated": True, "allergen_info": "estimated", "lang_fallback": False,
    })
    return merged


def _persist_ai(raw_name: str, lang: str, merged: Dict[str, Any], dict_exact: bool, ai: Dict[str, Any]) -> None:
    _mem_put(raw_name, lang, ai)
    if dict_exact:
        return
    save_cache(raw_name, lang, merged["translated_name"], merged["description"], source="ai", meta={
        "spice_level": merged["spice_level"], "ingredients": merged["ingredients"],
        "allergens": merged["allergens"], "diet_flags": merged["diet_flags"],
    })


def _safe_fallback(raw_name: str, lang: str, found: Dict[str, Any]) -> Dict[str, Any]:
    kw = keyword_estimate(raw_name)
    out = dict(found)
    desc = one_line(found.get("description"))
    out["allergens"], out["diet_flags"] = _harmonize(set(found.get("allergens", [])) | kw["allergens"], set(found.get("diet_flags", [])) | kw["diet_flags"], desc)
    out["spice_level"] = max(int(found.get("spice_level", 0) or 0), kw["spice"])
    out["spice_info"] = "estimated" if out["spice_level"] > 0 else "unknown"
    out["is_estimated"] = True
    verified = found.get("verified", True)

    if found.get("source") == "dict_partial":
        out["ingredients"] = _union_ingredients(kw["ingredients"], found.get("ingredients", []))
        roman = romanize_korean(raw_name) or raw_name
        out["romanization"] = roman
        dict_tr = found.get("translated_name") or found.get("matched_dict_name") or ""
        out["translated_name"] = _variant_title(raw_name, roman, dict_tr, kw["labels"], lang)
        if kw["labels"] and lang == "ko":
            kw_str = ", ".join(_label(k, "ko") for k in kw["labels"][:3])
            base_name = found.get("matched_dict_name") or ""
            out["description"] = f"'{kw_str}' 특징이 더해진 {base_name} 변형 메뉴입니다. {desc}".strip()
        else:
            out["description"] = desc
        out["allergen_info"] = "estimated" if (verified or kw["allergens"]) else "unknown"
    else:
        out["ingredients"] = _union_ingredients(kw["ingredients"], found.get("ingredients", []))
        out["description"] = desc
        out["allergen_info"] = "estimated" if out["allergens"] else "unknown"
        if lang == "ko":
            out["translated_name"] = raw_name
        elif found.get("translation_lang") == "ko":
            est = estimate_unknown_dish(raw_name, lang)
            out["translated_name"] = est["translated_name"]
            if not out.get("description"):
                out["description"] = est["description"]
    return out


def _from_cache(raw_name: str, lang: str, found: Dict[str, Any]) -> Dict[str, Any]:
    kw = keyword_estimate(raw_name)
    out = dict(found)
    out["allergens"], out["diet_flags"] = _harmonize(set(found.get("allergens", [])) | kw["allergens"], set(found.get("diet_flags", [])) | kw["diet_flags"])
    out["ingredients"] = _union_ingredients(found.get("ingredients", []), kw["ingredients"])
    sp = max(int(found.get("spice_level", 0) or 0), kw["spice"])
    out["spice_level"] = sp
    out["spice_info"] = "estimated" if (found.get("cached_from") == "ai" or sp > 0) else "unknown"
    out["is_estimated"] = True
    out["allergen_info"] = "estimated" if found.get("cached_from") == "ai" else "unknown"
    out["lang_fallback"] = False
    return out


def _normalize_common(item: Dict[str, Any], raw_name: str, lang: str) -> None:
    if not item.get("romanization"):
        item["romanization"] = romanize_korean(raw_name) or raw_name
    if not item.get("ingredients"):
        item["ingredients"] = [dict(_PLACEHOLDER_ING)]
    item.setdefault("category", "")
    item.setdefault("spice_level", 0)
    item["spice_level"] = max(0, min(3, int(item.get("spice_level") or 0)))
    if item.get("spice_info") not in ("verified", "estimated", "unknown"):
        item["spice_info"] = "unknown"
    if lang == "ko":
        item["translated_name"] = raw_name
    else:
        item.setdefault("translated_name", raw_name)
    item.setdefault("description", "")
    item.setdefault("diet_flags", [])
    item.setdefault("allergens", [])
    item.setdefault("lang_fallback", False)


def _lang_fallback(found: Dict[str, Any], lang: str) -> bool:
    return False if lang == "ko" else found.get("translation_lang", lang) not in (lang, "ko")


def translate_items(parsed_items: List[Dict[str, Any]], lang: str = "ko") -> List[Dict[str, Any]]:
    ai_on = ai_client.is_enabled()
    entries: List[Dict[str, Any]] = []
    pending: List[str] = []

    for idx, item in enumerate(parsed_items):
        raw_name = item.get("raw_text", "").strip()
        if not raw_name:
            continue
        found = lookup_dish(raw_name, lang=lang)
        kind = "none"
        if found is not None:
            src = found.get("source")
            if src == "dict":
                kind = "dict_verified" if found.get("verified", True) else "dict_unverified"
            elif src == "dict_partial":
                kind = "partial"
            elif src == "cache":
                if found.get("cached_from") != "ai" and ai_on:
                    found, kind = None, "none"
                else:
                    kind = "cache"
            else:
                kind = "dict_verified" if found.get("verified", True) else "dict_unverified"

        mem = None
        if kind in ("dict_unverified", "partial", "none") and ai_on:
            mem = _mem_get(raw_name, lang)
            if mem is None:
                pending.append(raw_name)
        entries.append({"raw_name": raw_name, "idx": idx, "item": item, "found": found, "kind": kind, "mem": mem})

    ai_results: Dict[str, Dict[str, Any]] = {}
    if pending and ai_on:
        ai_results = ai_client.estimate_with_ai(list(dict.fromkeys(pending)), lang)

    final: List[Dict[str, Any]] = []
    for e in entries:
        raw_name, found, kind = e["raw_name"], e["found"], e["kind"]
        ai = e["mem"] or ai_results.get(raw_name[:ai_client.MAX_NAME_LEN])

        if kind == "dict_verified":
            result = dict(found)
            result["allergen_info"] = "verified"
            result["spice_info"] = "verified"
            result["is_estimated"] = False
            result["lang_fallback"] = _lang_fallback(found, lang)
        elif kind == "cache":
            result = _from_cache(raw_name, lang, found)
        elif kind in ("dict_unverified", "partial"):
            if ai:
                result = _merge_ai_result(raw_name, lang, ai, found=found)
                if e["mem"] is None:
                    _persist_ai(raw_name, lang, result, dict_exact=(kind == "dict_unverified"), ai=ai)
                result["lang_fallback"] = False
            else:
                result = _safe_fallback(raw_name, lang, found)
                result["lang_fallback"] = _lang_fallback(found, lang)
        else:
            if ai:
                result = _merge_ai_result(raw_name, lang, ai)
                if e["mem"] is None:
                    _persist_ai(raw_name, lang, result, dict_exact=False, ai=ai)
            else:
                result = estimate_unknown_dish(raw_name, lang=lang)

        _normalize_common(result, raw_name, lang)
        result["item_index"] = e["idx"]
        result["price_text"] = e["item"].get("price_text", "")
        result["price_value"] = e["item"].get("price_value")
        final.append(result)
    return final
