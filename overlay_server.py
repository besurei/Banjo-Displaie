"""OBS の「ブラウザ」ソース向けの小さなサーバー。この PC の中（127.0.0.1）からだけ読める。

  /             overlay.html
  /overlay.png  最新の画像（まだ無ければ 404）
  /events       画像が変わるたびに版の名前を送る（server-sent events）

裏のスレッドが触るのは publish() で受け取ったバイト列、または publish_image() で渡された
独立した QImage（値オブジェクト）だけ（Qt のウィジェットには一切触らない）。
"""
from __future__ import annotations

import socket
import sys
import threading
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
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
        # 非同期エンコード用（最新 1 枚だけ保持し、連続更新時の中間フレームを自動で間引く）
        self._enc_cond = threading.Condition()
        self._pending: tuple[Any, Callable[[Any], bytes | None]] | None = None
        self._stopped = False
        threading.Thread(target=self._encode_loop, name="overlay-encoder", daemon=True).start()
        threading.Thread(target=self.serve_forever, name="overlay-server", daemon=True).start()

    def process_request(self, request, client_address):
        # ループバック通信の Nagle 遅延を無効化し、SSE・画像レスポンスを即座に OBS へ届ける
        try:
            request.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass
        super().process_request(request, client_address)

    def _encode_loop(self) -> None:
        while True:
            with self._enc_cond:
                self._enc_cond.wait_for(lambda: self._pending is not None or self._stopped)
                if self._stopped:
                    return
                item = self._pending
                self._pending = None
            if item is None:
                continue
            payload, encoder = item
            try:
                png = encoder(payload)
            except Exception:
                continue
            if png:
                self.publish(png)

    def publish_async(self, payload: Any, encoder: Callable[[Any], bytes | None]) -> None:
        """エンコードを裏スレッドへ委譲する。未処理の古いフレームがあれば最新で上書きする。"""
        with self._enc_cond:
            if self._stopped:
                return
            self._pending = (payload, encoder)
            self._enc_cond.notify()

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
            self._cond.wait_for(lambda: self._version != known or self._stopped, timeout)
            return self._version

    def stop(self) -> None:
        with self._enc_cond:
            self._stopped = True
            self._pending = None
            self._enc_cond.notify_all()
        with self._cond:
            self._cond.notify_all()
        try:
            self.shutdown()
            self.server_close()
        except OSError:
            pass

    def handle_error(self, request, client_address):
        if sys.stderr is not None:  # pythonw では出し先が無い
            super().handle_error(request, client_address)


class _Handler(BaseHTTPRequestHandler):
    # HTTP/1.1 にして OBS (Chromium) との Keep-Alive を有効化し、毎回の TCP 再接続を省く
    protocol_version = "HTTP/1.1"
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
                    self._send_empty(404)
                else:
                    self._send(png, "image/png")
            elif route == "/events":
                self._events()
            else:
                self._send_empty(404)
        except OSError:  # 相手が切った（OBS の終了や再読み込み）
            self.close_connection = True

    def _send(self, body: bytes, content_type: str):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        self.wfile.flush()

    def _send_empty(self, code: int):
        self.send_response(code)
        self.send_header("Content-Length", "0")
        self.end_headers()
        self.wfile.flush()

    def _events(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.flush()
        self.close_connection = True
        sent = ""
        while not self.server._stopped:  # 切れたら書き込みが OSError になって抜ける
            version = self.server.wait_version(sent, KEEPALIVE_SEC)
            if self.server._stopped:
                break
            if version == sent:
                self.wfile.write(b": keepalive\n\n")
            else:
                self.wfile.write(f"data: {version}\n\n".encode("ascii"))
                sent = version
            self.wfile.flush()
