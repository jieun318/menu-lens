import sys
from http.server import BaseHTTPRequestHandler
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.api_common import MAX_BODY_BYTES, handle_translate_bytes, send_error_json, send_json, send_options


class handler(BaseHTTPRequestHandler):
    def do_OPTIONS(self):
        send_options(self)

    def do_POST(self):
        try:
            raw_len = self.headers.get("Content-Length")
            try:
                length = int(raw_len) if raw_len is not None else 0
            except ValueError:
                send_error_json(self, 400, "invalid_json", "Content-Length 헤더가 올바르지 않습니다.")
                return
            if length < 0:
                send_error_json(self, 400, "invalid_json", "Content-Length 헤더가 올바르지 않습니다.")
                return
            if length > MAX_BODY_BYTES:
                send_error_json(self, 413, "payload_too_large", "요청이 너무 큽니다. 메뉴 텍스트를 줄여 주세요.")
                return
            body = self.rfile.read(length) if length else b""
            status, payload = handle_translate_bytes(body)
            send_json(self, payload, status=status)
        except Exception:
            send_error_json(self, 500, "internal_error", "번역 처리 중 서버 오류가 발생했습니다.")
