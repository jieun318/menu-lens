"""
배포 전 로컬 미리보기 서버 (Python 표준 라이브러리 전용, 100% 상대 경로)
- 실행: python local_dev.py --open
- 접속: http://127.0.0.1:8000
"""
import mimetypes
import sys
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.api_common import (
    MAX_BODY_BYTES, build_allergens_payload, build_health_payload,
    handle_translate_bytes, send_error_json, send_json, send_options,
)
from app.config import PUBLIC_DIR

mimetypes.add_type("application/wasm", ".wasm")
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("application/javascript", ".mjs")
mimetypes.add_type("application/octet-stream", ".onnx")

HOST = "127.0.0.1"
PORT = 8000


class LocalPreviewHandler(BaseHTTPRequestHandler):
    def do_OPTIONS(self):
        send_options(self)

    def _serve_file(self, head_only: bool = False):
        path = urlparse(self.path).path
        if path == "/api/health":
            if head_only:
                self.send_response(200)
                self.end_headers()
                return
            send_json(self, build_health_payload())
            return
        if path == "/api/allergens":
            if head_only:
                self.send_response(200)
                self.end_headers()
                return
            send_json(self, build_allergens_payload())
            return
        if path == "/":
            path = "/index.html"
        target = (PUBLIC_DIR / path.lstrip("/")).resolve()
        if PUBLIC_DIR.resolve() not in target.parents and target != PUBLIC_DIR.resolve():
            self.send_error(404, "Not found")
            return
        if not target.is_file():
            self.send_error(404, "Not found")
            return
        ext = target.suffix.lower()
        mime, _ = mimetypes.guess_type(str(target))
        if ext == ".wasm":
            mime = "application/wasm"
        elif ext in (".js", ".mjs"):
            mime = "application/javascript"
        elif ext == ".onnx":
            mime = "application/octet-stream"
        elif not mime:
            mime = "application/octet-stream"
        if mime.startswith("text/") or mime in ("application/javascript", "application/json"):
            mime += "; charset=utf-8"
        size = target.stat().st_size
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(size))
        self.end_headers()
        if not head_only:
            self.wfile.write(target.read_bytes())

    def do_HEAD(self):
        self._serve_file(head_only=True)

    def do_GET(self):
        self._serve_file(head_only=False)

    def do_POST(self):
        path = urlparse(self.path).path
        if path != "/api/translate":
            send_error_json(self, 404, "unknown_endpoint", "존재하지 않는 API 경로입니다.")
            return
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY_BYTES:
            send_error_json(self, 413, "payload_too_large", "요청이 너무 큽니다.")
            return
        body = self.rfile.read(length) if length else b""
        status, payload = handle_translate_bytes(body)
        send_json(self, payload, status=status)


if __name__ == "__main__":
    srv = ThreadingHTTPServer((HOST, PORT), LocalPreviewHandler)
    url = f"http://{HOST}:{PORT}"
    print(f"Local preview running at {url} (Ctrl+C to stop)")
    if "--open" in sys.argv:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        srv.server_close()
