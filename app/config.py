"""
상대 경로 설정 모듈 (Vercel 서버리스 + 로컬 개발 겸용)
- 외부 pip 패키지 의존성 없음 (Python 표준 라이브러리 100%)
- Vercel 실행 환경에서는 배포 디렉토리가 읽기 전용이므로 DB는 /tmp/menu.db 로 복사해 사용합니다.
"""
import os
from pathlib import Path
from typing import Dict, Any, List

BASE_DIR = Path(__file__).resolve().parent.parent

DATA_DIR = BASE_DIR / "data"
LNK_DIR = BASE_DIR / "lnk"
PUBLIC_DIR = BASE_DIR / "public"
WEB_DIR = PUBLIC_DIR / "web"
TOOLS_DIR = PUBLIC_DIR / "tools"
OCR_DIR = TOOLS_DIR / "ocr"
OCR_LANG_DIR = OCR_DIR / "lang"
SAMPLES_DIR = PUBLIC_DIR / "samples"

SOURCE_DB_PATH = DATA_DIR / "menu.db"
SEED_JSON_PATH = DATA_DIR / "seed_dishes.json"
INDEX_HTML_PATH = PUBLIC_DIR / "index.html"

IS_VERCEL = bool(os.environ.get("VERCEL") or os.environ.get("VERCEL_ENV"))
RUNTIME_DB_PATH = Path("/tmp/menu.db") if IS_VERCEL else SOURCE_DB_PATH

REQUIRED_OCR_FILES = [
    ("tools/ocr/tesseract.min.js", OCR_DIR / "tesseract.min.js"),
    ("tools/ocr/worker.min.js", OCR_DIR / "worker.min.js"),
    ("tools/ocr/tesseract-core.wasm.js", OCR_DIR / "tesseract-core.wasm.js"),
    ("tools/ocr/tesseract-core.wasm", OCR_DIR / "tesseract-core.wasm"),
    ("tools/ocr/lang/kor.traineddata", OCR_LANG_DIR / "kor.traineddata"),
]


def inspect_ocr_files() -> Dict[str, Any]:
    if IS_VERCEL:
        return {
            "ready": True,
            "present_count": len(REQUIRED_OCR_FILES),
            "total_required": len(REQUIRED_OCR_FILES),
            "missing": [],
            "cdn": True,
        }
    present: List[str] = []
    missing: List[str] = []
    for rel_label, file_path in REQUIRED_OCR_FILES:
        if file_path.is_file() and file_path.stat().st_size > 0:
            present.append(rel_label)
        else:
            missing.append(rel_label)
    return {
        "ready": len(missing) == 0,
        "present_count": len(present),
        "total_required": len(REQUIRED_OCR_FILES),
        "missing": missing,
        "cdn": False,
    }
