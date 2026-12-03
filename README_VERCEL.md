# 메뉴판 번역·재료 분석기 (Vercel 배포판)

## 1. Vercel 배포 방법
1. 이 압축 파일의 내용물을 GitHub 저장소 루트에 업로드합니다.
2. Vercel 대시보드에서 **Add New -> Project**로 해당 저장소를 Import합니다.
3. **Environment Variables**에 아래 값을 등록합니다.
   - OPENROUTER_API_KEY : 본인 OpenRouter API 키 (sk-or-v1-... 형식, 필수)
   - OPENROUTER_MODEL : (선택) 비워두면 lnk/ 폴더의 무료 텍스트·VL 모델 15종이 자동 순환·폴백됩니다.
4. **Deploy**를 누르면 별도 실행 파일(start.bat)이나 서버 on/off 조작 없이 링크 접속만으로 동작합니다.

## 2. lnk/ 무료 모델 풀 자동 연동
- 기존 `lnk/` 폴더의 무료 모델 ID 파일 22개 원본이 그대로 포함되어 있습니다.
- 서버(`app/env_loader.py`, `app/ai_client.py`)가 `lnk/*.txt`를 자동으로 읽어 채팅·VL 호환 무료 모델 15종 전체를 폴백 체인으로 구성합니다.
- 특정 모델이 429(무료 한도 초과)나 오류를 반환하면 해당 모델만 일시 쿨다운하고 즉시 다음 무료 모델로 전환합니다.
- 추후 `lnk/` 폴더에 새 무료 모델 `.txt` 파일을 추가하면 코드 수정 없이 자동 반영됩니다.

## 3. 배포 전 로컬 미리보기 (선택)
    python local_dev.py --open
