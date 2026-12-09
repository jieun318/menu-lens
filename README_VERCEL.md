# 메뉴판 번역·재료 분석기 (Vercel 배포판 · ONNX OCR 모델 선택 지원)

모든 내부 경로는 `y/` 폴더 기준 100% 상대 경로로 구성되어 있습니다.

## 1. OCR 모델 선택 기능 (Tesseract OCR / ONNX OCR)
웹 페이지의 **1번(메뉴판 사진 올리기)** 과 **2번(인식된 메뉴 텍스트)** 사이에 **모델 선택** 카드가 추가되었습니다.
- **Tesseract OCR**: 기존 경량 브라우저 OCR (`./tools/ocr/` 내장 완료, 즉시 작동)
- **ONNX OCR (PaddleOCR)**: `onnxruntime-web` + PaddleOCR 기반 고정확도 브라우저 OCR (`./tools/onnx/`, 사진 서버 미전송)

### ONNX OCR 활성화 방법 (`y/public/tools/onnx/` 파일 배치)
`y/public/tools/onnx/PUT_ONNX_FILES_HERE.txt` 안내에 따라 아래 5개 파일을 `y/public/tools/onnx/` 폴더에 넣은 뒤 배포하면 ONNX OCR이 즉시 활성화됩니다.
1. `ort.min.js` (`onnxruntime-web` dist 번들)
2. `ort-wasm*.wasm` (및 `onnxruntime-web` 1.18+ 인 경우 짝이 되는 `ort-wasm*.mjs`)
3. `det.onnx` (PaddleOCR 검출 모델, 예: `ch_PP-OCRv4_det_infer.onnx`)
4. `rec.onnx` (PaddleOCR 한국어 인식 모델, 예: `korean_PP-OCRv3_rec_infer.onnx` 또는 v5)
5. `korean_dict.txt` (위 인식 모델과 짝이 맞는 한국어 사전)

> `vercel.json`의 `excludeFiles`가 `public/**`을 서버리스 함수 번들에서 제외하므로, `.onnx`·`.wasm` 파일은 250MB 함수 용량 제한에 걸리지 않고 Vercel 정적 CDN에서 직접 서빙됩니다.

## 2. Vercel 배포 방법
1. 압축 해제 후 나온 `y/` 폴더 안의 파일들을 GitHub 저장소 루트에 업로드합니다(또는 Vercel 프로젝트 설정에서 **Root Directory**를 `y`로 지정).
2. Vercel 대시보드 **Settings -> Environment Variables**에 `OPENROUTER_API_KEY`를 등록합니다.
   - `lnk/` 폴더의 22개 무료 모델 ID 파일 중 채팅·VL 모델 15종이 자동으로 순환·폴백됩니다.
3. **Deploy**를 누르면 링크 접속만으로 동작합니다.

## 3. 배포 전 로컬 미리보기 (선택)
    cd y
    python local_dev.py --open
