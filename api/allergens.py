import sys
from http.server import BaseHTTPRequestHandler
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.api_common import build_allergens_payload, send_error_json, send_json, send_options


class handler(BaseHTTPRequestHandler):
    def do_OPTIONS(self):
        send_options(self)

    def do_GET(self):
        try:
            send_json(self, build_allergens_payload(), status=200)
        except Exception:
            send_error_json(self, 500, "internal_error", "알레르기 목록 조회 중 오류가 발생했습니다.")
