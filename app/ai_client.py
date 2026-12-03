"""
OpenRouter AI 분석 모듈 (Python 표준 라이브러리 urllib 100%)
- lnk/*.txt 에서 로드된 전체 무료 텍스트/VL 모델 풀을 순환 사용합니다.
- 특정 모델이 429(한도 초과)나 오류를 반환하면 해당 모델만 일시 쿨다운하고
  즉시 다음 무료 모델로 자동 전환합니다.
"""
import json
import re
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

from app import prompts
from app.env_loader import ai_daily_call_limit, ai_total_budget_sec, openrouter_models, openrouter_settings

ALLOWED_ALLERGENS = set(prompts.ALLOWED_ALLERGENS)
ALLOWED_DIET_FLAGS = set(prompts.ALLOWED_DIET_FLAGS)
LANG_NAMES = prompts.LANG_NAMES
SUPPORTED_LANGS = tuple(LANG_NAMES)

REQUEST_TIMEOUT_SEC = 8.0
MAX_ITEMS_PER_CALL = 20
MAX_TOTAL_NAMES = 100
MAX_NAME_LEN = 40
MAX_RESPONSE_BYTES = 256 * 1024
MIN_CALL_SEC = 0.8

MODEL_COOLDOWN_429_SEC = 120.0   # 429 한도 초과 모델은 2분간 건너뛰고 다른 무료 모델 우선 사용
MODEL_COOLDOWN_ERR_SEC = 45.0    # 기타 오류(404/5xx/파싱실패) 모델은 45초간 건너뜀

_guard_lock = threading.Lock()
_model_cooldown: Dict[str, float] = {}
_tls = threading.local()


def is_enabled() -> bool:
    s = openrouter_settings()
    return bool(s["api_key"] and s["model"])


def total_budget_sec() -> float:
    return max(2.0, min(24.0, ai_total_budget_sec()))


def reset_guard() -> None:
    with _guard_lock:
        _model_cooldown.clear()


def _available_models() -> List[str]:
    """쿨다운 중이지 않은 모델을 앞쪽에, 쿨다운 중인 모델은 최후 보루로 뒤쪽에 배치합니다."""
    now = time.monotonic()
    pool = openrouter_models()
    with _guard_lock:
        ready = [m for m in pool if _model_cooldown.get(m, 0.0) <= now]
        cooling = [m for m in pool if _model_cooldown.get(m, 0.0) > now]
    return ready + cooling


def _mark_model_result(model: str, ok: bool, status_code: int = 0) -> None:
    now = time.monotonic()
    with _guard_lock:
        if ok:
            _model_cooldown.pop(model, None)
            return
        cd = MODEL_COOLDOWN_429_SEC if status_code in (402, 429) else MODEL_COOLDOWN_ERR_SEC
        _model_cooldown[model] = now + cd


def _reserve_call() -> bool:
    from app import database
    with _guard_lock:
        try:
            if database.get_ai_calls_today() >= ai_daily_call_limit():
                print("[AI] daily call limit reached: skip AI")
                return False
            database.record_ai_call(1)
        except Exception:
            pass
    return True


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def _norm(text: Any) -> str:
    return "".join(ch for ch in str(text or "").strip().lower() if ch.isalnum() or ("가" <= ch <= "힣"))


def _call_model(model: str, messages: List[Dict[str, str]]) -> Tuple[Optional[str], int]:
    """OpenRouter 1회 호출 -> (content or None, http_status_code)."""
    s = openrouter_settings()
    timeout = max(0.5, float(getattr(_tls, "timeout", REQUEST_TIMEOUT_SEC)))
    body = json.dumps({"model": model, "messages": messages, "temperature": 0.2}).encode("utf-8")
    req = urllib.request.Request(
        f"{s['base_url']}/chat/completions",
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {s['api_key']}",
            "Content-Type": "application/json",
            "X-Title": "MenuLens Korean Menu Guide",
        },
    )
    t0 = time.monotonic()
    status = "ok"
    http_code = 200
    result: Optional[str] = None
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            raw = resp.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                raise ValueError("response too large")
            data = json.loads(raw.decode("utf-8"))
        result = data["choices"][0]["message"]["content"]
    except urllib.error.HTTPError as e:
        http_code = e.code
        status = f"HTTP {e.code}"
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        http_code = 0
        status = f"network error: {type(e).__name__}"
    except (KeyError, IndexError, ValueError, TypeError):
        http_code = 0
        status = "unexpected response format"
    print(f"[AI] model={model} ms={int((time.monotonic() - t0) * 1000)} status={status}")
    return result, http_code


def _extract_json_array(text: str) -> Optional[List[Any]]:
    text = (text or "").strip()
    fence = "`" * 3
    text = re.sub(rf"^{fence}(?:json)?\s*|\s*{fence}$", "", text)
    start, end = text.find("["), text.rfind("]")
    if start < 0 or end <= start:
        return None
    try:
        parsed = json.loads(text[start:end + 1])
    except ValueError:
        return None
    return parsed if isinstance(parsed, list) else None


_FENCE3 = "`" * 3
_UNSAFE_TEXT_RE = re.compile(rf"https?://|www\.|<[^>]*>|{_FENCE3}|ignore (all |any )?(previous|prior)|system prompt", re.I)


def _safe_text(v: Any, limit: int) -> str:
    text = re.sub(r"[\x00-\x1f\x7f]", " ", str(v or "")).strip()[:limit]
    return "" if _UNSAFE_TEXT_RE.search(text) else text


def _sanitize(item: Dict[str, Any], name_ko: str) -> Dict[str, Any]:
    s = _safe_text
    try:
        spice = max(0, min(3, int(item.get("spice_level", 0))))
    except (TypeError, ValueError):
        spice = 0
    ingredients = []
    raw_ings = item.get("ingredients")
    for ing in (raw_ings if isinstance(raw_ings, list) else [])[:5]:
        if isinstance(ing, dict) and ing.get("name_ko"):
            ingredients.append({"name_ko": s(ing.get("name_ko"), 30), "name_en": s(ing.get("name_en"), 45)})
    raw_al = item.get("allergens")
    raw_fl = item.get("diet_flags")
    return {
        "name_ko": name_ko,
        "translated_name": s(item.get("translated_name"), 80) or name_ko,
        "description": s(item.get("description"), 240),
        "spice_level": spice,
        "ingredients": ingredients,
        "allergens": sorted({str(a).upper() for a in (raw_al if isinstance(raw_al, list) else [])} & ALLOWED_ALLERGENS),
        "diet_flags": sorted({str(f).lower() for f in (raw_fl if isinstance(raw_fl, list) else [])} & ALLOWED_DIET_FLAGS),
    }


def _parse_chunk(arr: List[Any], keys: List[str], cleaned: List[str], model: str) -> Dict[str, Dict[str, Any]]:
    results: Dict[str, Dict[str, Any]] = {}
    by_name: Dict[str, Dict[str, Any]] = {}
    for x in arr:
        if isinstance(x, dict) and x.get("name_ko"):
            by_name.setdefault(_norm(x.get("name_ko")), x)
    for idx, key in enumerate(keys):
        match = by_name.get(_norm(cleaned[idx])) or by_name.get(_norm(key))
        if match:
            clean = _sanitize(match, key)
            if clean["translated_name"]:
                clean["model"] = model
                results[key] = clean
    return results


def _run_chunk(keys: List[str], lang: str, deadline: float, out: Dict[str, Dict[str, Any]], lock: threading.Lock) -> None:
    """lnk/ 에서 불러온 전체 무료 모델 풀을 시간 예산 내에서 순차 폴백합니다."""
    cleaned = [prompts.clean_menu_name(k, MAX_NAME_LEN) for k in keys]
    messages = prompts.build_messages(cleaned, lang)
    models = _available_models()
    for pos, model in enumerate(models):
        remaining = deadline - time.monotonic()
        if remaining < MIN_CALL_SEC:
            return
        if not _reserve_call():
            return
        # 앞쪽 모델 실패 시에도 뒤 모델들을 충분히 시도할 수 있도록 호출당 타임아웃 상한을 조절
        has_more = pos < len(models) - 1
        _tls.timeout = min(REQUEST_TIMEOUT_SEC, max(3.5, remaining * 0.45) if has_more else remaining)
        try:
            content, code = _call_model(model, messages)
        except Exception as e:
            print(f"[AI] model={model} unexpected error: {type(e).__name__}")
            content, code = None, 0
        arr = _extract_json_array(content) if content else None
        if not arr:
            _mark_model_result(model, ok=False, status_code=code)
            continue
        results = _parse_chunk(arr, keys, cleaned, model)
        if results:
            _mark_model_result(model, ok=True, status_code=200)
            with lock:
                out.update(results)
            return
        _mark_model_result(model, ok=False, status_code=0)


def estimate_with_ai(names: List[str], lang: str) -> Dict[str, Dict[str, Any]]:
    if not names or not is_enabled():
        return {}
    keys: List[str] = []
    for n in names:
        key = str(n or "")[:MAX_NAME_LEN]
        if key and key not in keys and (re.search(r"[가-힣]", key) or (len(key) <= 20 and len(key.split()) <= 3)):
            keys.append(key)
    keys = keys[:MAX_TOTAL_NAMES]
    if not keys:
        return {}

    deadline = time.monotonic() + total_budget_sec()
    out: Dict[str, Dict[str, Any]] = {}
    lock = threading.Lock()
    threads = []
    for i in range(0, len(keys), MAX_ITEMS_PER_CALL):
        t = threading.Thread(target=_run_chunk, args=(keys[i:i + MAX_ITEMS_PER_CALL], lang, deadline, out, lock), daemon=True)
        t.start()
        threads.append(t)
    for t in threads:
        t.join(max(0.0, deadline - time.monotonic()))
    with lock:
        return dict(out)
