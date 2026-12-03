"""
환경변수 및 lnk/ 무료 모델 풀 로더 (Vercel Environment Variables 우선, 로컬 .env 보조)
- lnk/*.txt 에 저장된 모든 무료 텍스트·VL(이미지+텍스트) 모델 ID를 자동으로 읽어 폴백 체인을 구성합니다.
- lnk/ 폴더에 새 .txt 모델 파일을 추가하면 코드 수정 없이 자동으로 풀에 포함됩니다.
- /chat/completions 를 지원하지 않는 전용 모델(embed, rerank, voice, audio)만 자동 제외하며
  원본 파일은 lnk/ 폴더에 그대로 유지됩니다.
- Vercel 환경변수에 OPENROUTER_API_KEY만 넣어도 lnk/ 모델 전체가 자동 순환·폴백합니다.
"""
import os
from pathlib import Path
from typing import Dict, List

from app.config import BASE_DIR, LNK_DIR

ENV_PATH: Path = BASE_DIR / ".env"

# /chat/completions 비호환 전용 모델 필터(임베딩·리랭크·음성합성)
_NON_CHAT_TOKENS = ("embed", "rerank", "voice", "fish-audio", "tts", "whisper")

# 우선 시도할 고성능 텍스트/VL 무료 모델 순서 (lnk/에 존재하는 항목을 앞쪽으로 정렬)
_PREFERRED_ORDER: List[str] = [
    "google/gemma-4-31b-it:free",
    "google/gemma-4-26b-a4b-it:free",
    "nvidia/nemotron-3.5-super-vl:free",
    "nvidia/nemotron-3.5-lightning:free",
    "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
    "baidu/ernie-5.5-flash-preview:free",
    "inclusionai/ling-3.2-flash:free",
    "thinkingmachines/inkling-2-small:free",
    "liquid/lfm-3-1.7b:free",
    "recursive/flint-v1.0:free",
    "respan/span-01-lite:free",
    "particle-ai/particle-1:free",
    "parallel/decisions-fast:free",
    "perplexity/pplx-decider-v1.3:free",
    "perplexity/pplx-decider-flash-v1.3:free",
]

_DEFAULTS = {
    "OPENROUTER_BASE_URL": "https://openrouter.ai/api/v1",
}

_loaded = False


def _parse_env_file(path: Path) -> Dict[str, str]:
    values: Dict[str, str] = {}
    if not path.is_file():
        return values
    for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):]
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key:
            values[key] = value
    return values


def load_env() -> None:
    global _loaded
    if _loaded:
        return
    for key, value in _parse_env_file(ENV_PATH).items():
        os.environ.setdefault(key, value)
    _loaded = True


def get_env(key: str, default: str = "") -> str:
    load_env()
    val = os.environ.get(key)
    if val is not None and val.strip():
        return val.strip()
    return _DEFAULTS.get(key, default).strip()


def mask_secret(value: str) -> str:
    if not value:
        return "(none)"
    return value[:4] + "****" if len(value) > 8 else "****"


def _is_chat_compatible(model_id: str) -> bool:
    low = model_id.lower()
    return "/" in low and not any(tok in low for tok in _NON_CHAT_TOKENS)


def load_lnk_models(include_all: bool = False) -> List[str]:
    """lnk/*.txt 에서 모델 ID 목록을 동적으로 읽어옵니다."""
    raw_models: List[str] = []
    if LNK_DIR.is_dir():
        for p in sorted(LNK_DIR.glob("*.txt")):
            try:
                for line in p.read_text(encoding="utf-8-sig").splitlines():
                    mid = line.strip()
                    if not mid or mid.startswith("#"):
                        continue
                    if include_all or _is_chat_compatible(mid):
                        if mid not in raw_models:
                            raw_models.append(mid)
            except OSError:
                continue

    if include_all:
        return raw_models

    # 선호 순서에 있는 모델을 앞쪽에 두고, lnk/에 새로 추가된 모델도 빠짐없이 뒤에 이어 붙임
    rank = {m: i for i, m in enumerate(_PREFERRED_ORDER)}
    ordered = sorted(raw_models, key=lambda m: (rank.get(m, 9999), m))
    return ordered or list(_PREFERRED_ORDER)


def openrouter_models() -> List[str]:
    """우선순위 순으로 시도할 전체 OpenRouter 모델 풀을 반환합니다.
    순서: OPENROUTER_MODEL -> OPENROUTER_FALLBACK_MODEL -> OPENROUTER_EXTRA_MODELS -> lnk/*.txt 전체(텍스트/VL)
    """
    out: List[str] = []
    primary = get_env("OPENROUTER_MODEL", "")
    fallback = get_env("OPENROUTER_FALLBACK_MODEL", "")
    extra_csv = get_env("OPENROUTER_EXTRA_MODELS", "")
    extras = [m.strip() for m in extra_csv.split(",") if m.strip()]
    lnk_pool = load_lnk_models(include_all=False)
    for m in [primary, fallback] + extras + lnk_pool:
        if m and m not in out:
            out.append(m)
    return out


def openrouter_settings() -> Dict[str, str]:
    models = openrouter_models()
    return {
        "api_key": get_env("OPENROUTER_API_KEY", ""),
        "base_url": get_env("OPENROUTER_BASE_URL").rstrip("/"),
        "model": models[0] if models else "",
        "fallback_model": models[1] if len(models) > 1 else "",
    }


def _env_number(key: str, default, cast, minimum):
    raw = os.environ.get(key, "").strip()
    if not raw:
        load_env()
        raw = os.environ.get(key, "").strip()
    try:
        value = cast(raw) if raw else default
    except ValueError:
        return default
    return value if value >= minimum else default


def ai_daily_call_limit() -> int:
    return _env_number("AI_DAILY_CALL_LIMIT", 1000, int, 1)


def ai_total_budget_sec() -> float:
    return _env_number("AI_TOTAL_BUDGET_SEC", 16.0, float, 1.0)


def public_ai_status() -> Dict[str, object]:
    s = openrouter_settings()
    pool = openrouter_models()
    return {
        "configured": bool(s["api_key"] and s["model"]),
        "model": s["model"],
        "fallback_model": s["fallback_model"],
        "model_pool_count": len(pool),
        "daily_limit": ai_daily_call_limit(),
    }
