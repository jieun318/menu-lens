"""
SQLite3 음식 사전 DB 및 번역 캐시 모듈 (Vercel 서버리스 + 로컬 개발 겸용)
- Vercel 배포 경로는 읽기 전용이므로 최초 접근 시 data/menu.db 를 /tmp/menu.db 로 복사해 사용합니다.
"""
import json
import shutil
import sqlite3
import threading
from datetime import date, datetime
from pathlib import Path
from typing import Dict, List, Optional, Any

from app.config import DATA_DIR, IS_VERCEL, RUNTIME_DB_PATH, SEED_JSON_PATH, SOURCE_DB_PATH

IMPORT_CATEGORY = "한식800선"
PARTIAL_MIN_LEN = 3

_db_lock = threading.Lock()
_db_ready = False
_read_only_mode = False


def _ensure_runtime_db() -> Path:
    global _db_ready, _read_only_mode
    if _db_ready:
        return SOURCE_DB_PATH if _read_only_mode else RUNTIME_DB_PATH
    with _db_lock:
        if _db_ready:
            return SOURCE_DB_PATH if _read_only_mode else RUNTIME_DB_PATH
        if IS_VERCEL:
            try:
                if SOURCE_DB_PATH.is_file():
                    need_copy = (
                        not RUNTIME_DB_PATH.is_file()
                        or RUNTIME_DB_PATH.stat().st_size != SOURCE_DB_PATH.stat().st_size
                    )
                    if need_copy:
                        tmp_copy = Path("/tmp/menu.db.tmp")
                        shutil.copy2(SOURCE_DB_PATH, tmp_copy)
                        tmp_copy.replace(RUNTIME_DB_PATH)
                _read_only_mode = False
            except OSError:
                _read_only_mode = True
        else:
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            _read_only_mode = False
        _db_ready = True
        return SOURCE_DB_PATH if _read_only_mode else RUNTIME_DB_PATH


def get_connection(readonly: bool = False) -> sqlite3.Connection:
    path = _ensure_runtime_db()
    if readonly or _read_only_mode:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5.0)
    else:
        conn = sqlite3.connect(str(path), timeout=5.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys = ON;")
    except sqlite3.OperationalError:
        pass
    return conn


def normalize_name(text: str) -> str:
    return "".join(ch for ch in (text or "").strip().lower() if ch.isalnum() or ("가" <= ch <= "힣"))


def init_db() -> None:
    path = _ensure_runtime_db()
    if path.is_file() and path.stat().st_size > 0:
        return
    if _read_only_mode:
        return
    conn = get_connection()
    cur = conn.cursor()
    cur.executescript("""
    CREATE TABLE IF NOT EXISTS dishes (
        dish_id INTEGER PRIMARY KEY AUTOINCREMENT,
        name_ko TEXT UNIQUE NOT NULL,
        normalized_name TEXT NOT NULL,
        romanization TEXT NOT NULL DEFAULT '',
        category TEXT NOT NULL DEFAULT '기타',
        spice_level INTEGER NOT NULL DEFAULT 0,
        verified INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE IF NOT EXISTS ingredients (
        ingredient_id INTEGER PRIMARY KEY AUTOINCREMENT,
        name_ko TEXT UNIQUE NOT NULL,
        name_en TEXT NOT NULL DEFAULT '',
        diet_flags TEXT NOT NULL DEFAULT '[]'
    );
    CREATE TABLE IF NOT EXISTS allergens (
        allergen_id INTEGER PRIMARY KEY AUTOINCREMENT,
        code TEXT UNIQUE NOT NULL,
        name_ko TEXT NOT NULL,
        name_en TEXT NOT NULL,
        name_zh TEXT NOT NULL DEFAULT '',
        name_vi TEXT NOT NULL DEFAULT '',
        name_ja TEXT NOT NULL DEFAULT ''
    );
    CREATE TABLE IF NOT EXISTS dish_ingredients (
        dish_id INTEGER NOT NULL,
        ingredient_id INTEGER NOT NULL,
        is_main INTEGER NOT NULL DEFAULT 1,
        PRIMARY KEY (dish_id, ingredient_id)
    );
    CREATE TABLE IF NOT EXISTS dish_allergens (
        dish_id INTEGER NOT NULL,
        allergen_id INTEGER NOT NULL,
        PRIMARY KEY (dish_id, allergen_id)
    );
    CREATE TABLE IF NOT EXISTS dish_translations (
        translation_id INTEGER PRIMARY KEY AUTOINCREMENT,
        dish_id INTEGER,
        normalized_text TEXT NOT NULL,
        lang TEXT NOT NULL,
        name TEXT NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        source TEXT NOT NULL DEFAULT 'dict',
        updated_at TEXT NOT NULL,
        meta TEXT NOT NULL DEFAULT '{}',
        UNIQUE(normalized_text, lang)
    );
    CREATE TABLE IF NOT EXISTS ai_usage (
        day TEXT PRIMARY KEY,
        calls INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE IF NOT EXISTS ai_enrichment (
        normalized_name TEXT NOT NULL,
        lang TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        model TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        PRIMARY KEY (normalized_name, lang)
    );
    """)
    if cur.execute("SELECT COUNT(*) FROM dishes").fetchone()[0] == 0 and SEED_JSON_PATH.is_file():
        _seed_initial_data(conn)
    conn.commit()
    conn.close()


def _seed_initial_data(conn: sqlite3.Connection) -> None:
    payload = json.loads(SEED_JSON_PATH.read_text(encoding="utf-8"))
    cur = conn.cursor()
    now = datetime.now().isoformat(timespec="seconds")
    allergen_ids: Dict[str, int] = {}
    for al in payload.get("allergens", []):
        cur.execute(
            "INSERT OR IGNORE INTO allergens (code, name_ko, name_en, name_zh, name_vi, name_ja) VALUES (?, ?, ?, ?, ?, ?)",
            (al["code"], al["name_ko"], al["name_en"], al.get("name_zh", ""), al.get("name_vi", ""), al.get("name_ja", "")),
        )
        allergen_ids[al["code"]] = cur.execute("SELECT allergen_id FROM allergens WHERE code = ?", (al["code"],)).fetchone()["allergen_id"]

    for d in payload.get("dishes", []):
        norm = normalize_name(d["name_ko"])
        cur.execute(
            "INSERT OR IGNORE INTO dishes (name_ko, normalized_name, romanization, category, spice_level, verified) VALUES (?, ?, ?, ?, ?, 1)",
            (d["name_ko"], norm, d.get("romanization", ""), d.get("category", "기타"), int(d.get("spice_level", 0))),
        )
        dish_id = cur.execute("SELECT dish_id FROM dishes WHERE name_ko = ?", (d["name_ko"],)).fetchone()["dish_id"]
        for ing in d.get("ingredients", []):
            flags_str = json.dumps(ing.get("diet_flags", []), ensure_ascii=False)
            cur.execute("INSERT OR IGNORE INTO ingredients (name_ko, name_en, diet_flags) VALUES (?, ?, ?)", (ing["name_ko"], ing.get("name_en", ""), flags_str))
            ing_id = cur.execute("SELECT ingredient_id FROM ingredients WHERE name_ko = ?", (ing["name_ko"],)).fetchone()["ingredient_id"]
            cur.execute("INSERT OR IGNORE INTO dish_ingredients (dish_id, ingredient_id, is_main) VALUES (?, ?, ?)", (dish_id, ing_id, int(ing.get("is_main", 1))))
        for code in d.get("allergens", []):
            if code in allergen_ids:
                cur.execute("INSERT OR IGNORE INTO dish_allergens (dish_id, allergen_id) VALUES (?, ?)", (dish_id, allergen_ids[code]))
        for lang, tr in d.get("translations", {}).items():
            cur.execute(
                """INSERT OR REPLACE INTO dish_translations
                   (dish_id, normalized_text, lang, name, description, source, updated_at, meta)
                   VALUES (?, ?, ?, ?, ?, 'dict', ?, '{}')""",
                (dish_id, norm, lang, tr.get("name", d["name_ko"]), tr.get("description", ""), now),
            )


def get_db_stats() -> Dict[str, int]:
    conn = get_connection(readonly=True)
    try:
        dishes_cnt = conn.execute("SELECT COUNT(*) FROM dishes").fetchone()[0]
        trans_cnt = conn.execute("SELECT COUNT(*) FROM dish_translations").fetchone()[0]
        verified_cnt = conn.execute("SELECT COUNT(*) FROM dishes WHERE verified = 1").fetchone()[0]
        return {"dishes_count": dishes_cnt, "translations_count": trans_cnt, "verified_count": verified_cnt}
    finally:
        conn.close()


def get_all_allergens() -> List[Dict[str, Any]]:
    conn = get_connection(readonly=True)
    try:
        rows = conn.execute("SELECT code, name_ko, name_en, name_zh, name_vi, name_ja FROM allergens ORDER BY allergen_id").fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def _cache_hit(cur: sqlite3.Cursor, norm: str, lang: str, raw_name: str) -> Optional[Dict[str, Any]]:
    cached = cur.execute(
        "SELECT name, description, source, meta FROM dish_translations "
        "WHERE normalized_text = ? AND lang = ? AND dish_id IS NULL",
        (norm, lang),
    ).fetchone()
    if not cached:
        return None
    try:
        meta = json.loads(cached["meta"] or "{}")
    except (ValueError, TypeError):
        meta = {}
    if not isinstance(meta, dict):
        meta = {}
    return {
        "dish_id": None,
        "name_ko": raw_name,
        "romanization": "",
        "category": "AI 분석(캐시)",
        "spice_level": int(meta.get("spice_level", 0)),
        "translated_name": cached["name"],
        "description": cached["description"],
        "ingredients": meta.get("ingredients", []),
        "diet_flags": meta.get("diet_flags", []),
        "allergens": meta.get("allergens", []),
        "source": "cache",
        "cached_from": cached["source"],
        "is_estimated": True,
        "verified": False,
        "translation_lang": lang,
        "partial_of": None,
    }


def lookup_dish(raw_name: str, lang: str = "ko") -> Optional[Dict[str, Any]]:
    norm = normalize_name(raw_name)
    if not norm:
        return None
    conn = get_connection(readonly=True)
    try:
        cur = conn.cursor()
        row = cur.execute("SELECT * FROM dishes WHERE normalized_name = ?", (norm,)).fetchone()
        match_mode = "exact"
        if row is None:
            hit = _cache_hit(cur, norm, lang, raw_name)
            if hit is not None:
                return hit
            row = cur.execute(
                "SELECT * FROM dishes WHERE length(normalized_name) >= ? AND instr(?, normalized_name) > 0 "
                "ORDER BY length(normalized_name) DESC, dish_id LIMIT 1",
                (PARTIAL_MIN_LEN, norm),
            ).fetchone()
            match_mode = "partial"
            if row is None:
                return None

        dish_id = row["dish_id"]
        ing_rows = cur.execute(
            """SELECT i.name_ko, i.name_en, i.diet_flags, di.is_main
               FROM dish_ingredients di
               JOIN ingredients i ON di.ingredient_id = i.ingredient_id
               WHERE di.dish_id = ?
               ORDER BY di.is_main DESC, di.rowid ASC""",
            (dish_id,),
        ).fetchall()

        ingredients = []
        diet_flags_set = set()
        for ir in ing_rows:
            try:
                flags = json.loads(ir["diet_flags"] or "[]")
            except (ValueError, TypeError):
                flags = []
            diet_flags_set.update(flags)
            ingredients.append({"name_ko": ir["name_ko"], "name_en": ir["name_en"], "diet_flags": flags, "is_main": bool(ir["is_main"])})

        al_rows = cur.execute(
            "SELECT a.code FROM dish_allergens da JOIN allergens a ON da.allergen_id = a.allergen_id WHERE da.dish_id = ?",
            (dish_id,),
        ).fetchall()
        allergens = [r["code"] for r in al_rows]

        tr_row = cur.execute("SELECT name, description, lang FROM dish_translations WHERE dish_id = ? AND lang = ?", (dish_id, lang)).fetchone()
        if tr_row is None and lang != "ko":
            tr_row = cur.execute("SELECT name, description, lang FROM dish_translations WHERE dish_id = ? AND lang = 'en'", (dish_id,)).fetchone()
    finally:
        conn.close()

    is_exact = match_mode == "exact"
    verified = bool(row["verified"])
    return {
        "dish_id": dish_id,
        "name_ko": row["name_ko"] if is_exact else raw_name,
        "matched_dict_name": row["name_ko"],
        "romanization": row["romanization"],
        "category": row["category"],
        "spice_level": row["spice_level"],
        "translated_name": tr_row["name"] if tr_row else row["name_ko"],
        "description": tr_row["description"] if tr_row else "",
        "ingredients": ingredients,
        "diet_flags": sorted(diet_flags_set),
        "allergens": allergens,
        "source": "dict" if is_exact else "dict_partial",
        "is_estimated": (not is_exact) or (not verified),
        "verified": verified,
        "translation_lang": tr_row["lang"] if tr_row else "ko",
        "partial_of": None if is_exact else row["name_ko"],
    }


def get_ai_calls_today() -> int:
    try:
        conn = get_connection(readonly=True)
        try:
            r = conn.execute("SELECT calls FROM ai_usage WHERE day = ?", (date.today().isoformat(),)).fetchone()
            return int(r["calls"]) if r else 0
        finally:
            conn.close()
    except sqlite3.OperationalError:
        return 0


def record_ai_call(n: int = 1) -> None:
    n = int(n)
    if n <= 0 or _read_only_mode:
        return
    try:
        conn = get_connection()
        try:
            conn.execute(
                "INSERT INTO ai_usage (day, calls) VALUES (?, ?) ON CONFLICT(day) DO UPDATE SET calls = calls + excluded.calls",
                (date.today().isoformat(), n),
            )
            conn.commit()
        finally:
            conn.close()
    except sqlite3.OperationalError:
        pass


def save_cache(raw_name: str, lang: str, translated_name: str, description: str,
               source: str = "estimated", meta: Optional[Dict[str, Any]] = None) -> None:
    norm = normalize_name(raw_name)
    if not norm or _read_only_mode:
        return
    try:
        conn = get_connection()
        try:
            now = datetime.now().isoformat(timespec="seconds")
            conn.execute(
                """INSERT OR REPLACE INTO dish_translations
                   (dish_id, normalized_text, lang, name, description, source, updated_at, meta)
                   VALUES (NULL, ?, ?, ?, ?, ?, ?, ?)""",
                (norm, lang, translated_name, description, source, now, json.dumps(meta or {}, ensure_ascii=False)),
            )
            conn.commit()
        finally:
            conn.close()
    except sqlite3.OperationalError:
        pass


AI_ENRICHMENT_MAX_BYTES = 16 * 1024


def get_ai_enrichment(normalized_name: str, lang: str) -> Optional[Dict[str, Any]]:
    try:
        conn = get_connection(readonly=True)
        try:
            row = conn.execute(
                "SELECT payload_json FROM ai_enrichment WHERE normalized_name = ? AND lang = ?",
                (normalized_name, lang),
            ).fetchone()
        finally:
            conn.close()
    except sqlite3.OperationalError:
        return None
    if not row:
        return None
    try:
        data = json.loads(row["payload_json"])
    except (ValueError, TypeError):
        return None
    return data if isinstance(data, dict) else None


def put_ai_enrichment(normalized_name: str, lang: str, payload: Dict[str, Any], model: str) -> bool:
    if not normalized_name or not lang or not isinstance(payload, dict) or _read_only_mode:
        return False
    try:
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        return False
    if len(raw.encode("utf-8")) > AI_ENRICHMENT_MAX_BYTES:
        return False
    try:
        conn = get_connection()
        try:
            conn.execute(
                """INSERT INTO ai_enrichment (normalized_name, lang, payload_json, model, created_at)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(normalized_name, lang) DO UPDATE SET
                     payload_json = excluded.payload_json, model = excluded.model, created_at = excluded.created_at""",
                (normalized_name[:200], lang[:16], raw, (model or "")[:100], datetime.now().isoformat(timespec="seconds")),
            )
            conn.commit()
        finally:
            conn.close()
        return True
    except sqlite3.OperationalError:
        return False
