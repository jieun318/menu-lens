"""
Vercel Serverless Functions(api/*.py) 및 로컬 테스트 서버 공용 유틸리티
"""
import json
import time
from http.server import BaseHTTPRequestHandler
from typing import Any, Dict, Tuple

from app.config import inspect_ocr_files, inspect_onnx_files
from app.database import get_ai_calls_today, get_all_allergens, get_db_stats, init_db
from app.env_loader import public_ai_status
from app.menu_parser import parse_menu_text
from app.translator import translate_items

APP_ID = "menu-translator"
VALID_LANGS = ("ko", "en", "zh", "ja", "vi")
MAX_BODY_BYTES = 64 * 1024
MAX_MENU_LINES = 100


def send_json(handler: BaseHTTPRequestHandler, data: Dict[str, Any], status: int = 200) -> None:
    body = json.dumps(data, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    origin = handler.headers.get("Origin")
    if origin:
        handler.send_header("Access-Control-Allow-Origin", origin)
        handler.send_header("Vary", "Origin")
    handler.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS, HEAD")
    handler.send_header("Access-Control-Allow-Headers", "Content-Type")
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.send_header("Referrer-Policy", "no-referrer")
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(body)


def send_options(handler: BaseHTTPRequestHandler) -> None:
    handler.send_response(204)
    origin = handler.headers.get("Origin")
    if origin:
        handler.send_header("Access-Control-Allow-Origin", origin)
        handler.send_header("Vary", "Origin")
    handler.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS, HEAD")
    handler.send_header("Access-Control-Allow-Headers", "Content-Type")
    handler.end_headers()


def send_error_json(handler: BaseHTTPRequestHandler, status: int, code: str, message: str) -> None:
    send_json(handler, {"ok": False, "error": code, "message": message}, status=status)


def build_health_payload() -> Dict[str, Any]:
    init_db()
    ai = dict(public_ai_status())
    ai["calls_today"] = get_ai_calls_today()
    return {
        "status": "ok",
        "app": APP_ID,
        "db": get_db_stats(),
        "ocr": inspect_ocr_files(),
        "onnx_ocr": inspect_onnx_files(),
        "ai": ai,
    }


def build_allergens_payload() -> Dict[str, Any]:
    init_db()
    return {"allergens": get_all_allergens()}


def handle_translate_bytes(raw_body: bytes) -> Tuple[int, Dict[str, Any]]:
    init_db()
    if len(raw_body) > MAX_BODY_BYTES:
        return 413, {"ok": False, "error": "payload_too_large", "message": "요청이 너무 큽니다. 메뉴 텍스트를 줄여 주세요."}
    try:
        payload = json.loads(raw_body.decode("utf-8")) if raw_body else {}
    except (UnicodeDecodeError, ValueError):
        return 400, {"ok": False, "error": "invalid_json", "message": "요청 형식이 올바른 JSON이 아닙니다."}
    if not isinstance(payload, dict):
        return 400, {"ok": False, "error": "invalid_json", "message": "요청은 JSON 객체여야 합니다."}
    raw_text = payload.get("raw_text", "")
    if not isinstance(raw_text, str):
        return 400, {"ok": False, "error": "invalid_json", "message": "raw_text는 문자열이어야 합니다."}
    lang = payload.get("lang", "ko")
    if lang not in VALID_LANGS:
        lang = "ko"

    started = time.perf_counter()
    parsed = parse_menu_text(raw_text)
    truncated = len(parsed) > MAX_MENU_LINES
    if truncated:
        parsed = parsed[:MAX_MENU_LINES]
    items = translate_items(parsed, lang=lang)
    elapsed_ms = int((time.perf_counter() - started) * 1000)
    sources = [it.get("source") for it in items]
    unverified_dict = sum(1 for it in items if it.get("source") == "dict" and it.get("is_estimated"))
    return 200, {
        "ok": True, "lang": lang, "count": len(items), "items": items,
        "meta": {
            "elapsed_ms": elapsed_ms, "dict_hits": sources.count("dict") - unverified_dict,
            "unverified_dict_hits": unverified_dict, "partial_items": sources.count("dict_partial"),
            "cache_hits": sources.count("cache"), "ai_items": sources.count("ai"),
            "estimated_items": sources.count("estimated"), "truncated": truncated,
        },
    }
