"""OBS の「ブラウザ」ソース向けの小さなサーバー。この PC の中（127.0.0.1）からだけ読める。

  /             overlay.html
  /overlay.png  最新の画像（まだ無ければ 404）
  /events       画像が変わるたびに版の名前を送る（server-sent events）

裏のスレッドが触るのは publish() で受け取ったバイト列だけ（Qt のオブジェクトには触らない）。
"""
from __future__ import annotations

import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

HOST = "127.0.0.1"
DEFAULT_PORT = 47823  # overlay.html にも同じ番号を書いている
KEEPALIVE_SEC = 15


class OverlayServer(ThreadingHTTPServer):
    # Windows では再利用を許すと、2つ目の起動が黙って同じ番号を取れてしまう
    allow_reuse_address = False
    daemon_threads = True  # /events がつながったままでも、ツールは終了できる

    def __init__(self, html_path: Path, port: int = DEFAULT_PORT):
        super().__init__((HOST, port), _Handler)  # 番号が使えなければ OSError
        self.html_path = Path(html_path)
        self._cond = threading.Condition()
        self._png: bytes | None = None
        self._version = ""
        self._count = 0
        self._run_id = f"{time.time_ns():x}"  # 起動し直しても、版の名前が重ならないように
        threading.Thread(target=self.serve_forever, name="overlay-server", daemon=True).start()

    def publish(self, png: bytes) -> None:
        with self._cond:
            self._count += 1
            self._png = png
            self._version = f"{self._run_id}-{self._count}"
            self._cond.notify_all()

    def latest(self) -> bytes | None:
        with self._cond:
            return self._png

    def wait_version(self, known: str, timeout: float) -> str:
        """版が known から変わるまで待つ（最長 timeout 秒）。今の版を返す。"""
        with self._cond:
            self._cond.wait_for(lambda: self._version != known, timeout)
            return self._version

    def handle_error(self, request, client_address):
        if sys.stderr is not None:  # pythonw では出し先が無い
            super().handle_error(request, client_address)


class _Handler(BaseHTTPRequestHandler):
    server: OverlayServer

    def log_message(self, format, *args):  # pythonw では sys.stderr が None なので、何も書かない
        pass

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")  # ローカルファイルで開いた overlay.html 用
        super().end_headers()

    def do_GET(self):
        route = urlsplit(self.path).path
        try:
            if route == "/":
                self._send(self.server.html_path.read_bytes(), "text/html; charset=utf-8")
            elif route == "/overlay.png":
                png = self.server.latest()
                if png is None:
                    self.send_error(404)
                else:
                    self._send(png, "image/png")
            elif route == "/events":
                self._events()
            else:
                self.send_error(404)
        except OSError:  # 相手が切った（OBS の終了や再読み込み）
            self.close_connection = True

    def _send(self, body: bytes, content_type: str):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _events(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        sent = ""
        while True:  # 切れたら書き込みが OSError になって抜ける
            version = self.server.wait_version(sent, KEEPALIVE_SEC)
            if version == sent:
                self.wfile.write(b": keepalive\n\n")
            else:
                self.wfile.write(f"data: {version}\n\n".encode("ascii"))
                sent = version
