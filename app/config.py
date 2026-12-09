"""
100% 상대 경로 설정 모듈 (Vercel 서버리스 + 로컬 개발 겸용)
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
ONNX_DIR = TOOLS_DIR / "onnx"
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

REQUIRED_ONNX_FILES = [
    ("tools/onnx/ort.min.js", ONNX_DIR / "ort.min.js"),
    ("tools/onnx/det.onnx", ONNX_DIR / "det.onnx"),
    ("tools/onnx/rec.onnx", ONNX_DIR / "rec.onnx"),
    ("tools/onnx/korean_dict.txt", ONNX_DIR / "korean_dict.txt"),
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


def inspect_onnx_files() -> Dict[str, Any]:
    """로컬 환경에서는 public/tools/onnx/ 의 ONNX 런타임·모델 파일 존재 여부를 점검합니다.
    Vercel 환경에서는 public/ 이 CDN 으로 분리되므로 브라우저에서 직접 HEAD 요청으로 확인합니다.
    """
    if IS_VERCEL:
        return {
            "ready": None,
            "present_count": 0,
            "total_required": len(REQUIRED_ONNX_FILES) + 1,
            "missing": [],
            "cdn": True,
        }
    present: List[str] = []
    missing: List[str] = []
    for rel_label, file_path in REQUIRED_ONNX_FILES:
        if file_path.is_file() and file_path.stat().st_size > 0:
            present.append(rel_label)
        else:
            missing.append(rel_label)
    has_wasm = ONNX_DIR.is_dir() and any(
        p.is_file() and p.stat().st_size > 0 for p in ONNX_DIR.glob("ort-wasm*.wasm")
    )
    if has_wasm:
        present.append("tools/onnx/ort-wasm*.wasm")
    else:
        missing.append("tools/onnx/ort-wasm*.wasm")
    return {
        "ready": len(missing) == 0,
        "present_count": len(present),
        "total_required": len(REQUIRED_ONNX_FILES) + 1,
        "missing": missing,
        "cdn": False,
    }
