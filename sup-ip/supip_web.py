# -*- coding: utf-8 -*-
"""HTTP-слой СУП-ИП: отдача статики и пул серверных потоков.

Первый шаг разделения модульного монолита (план — docs/ПЛАН-РАЗДЕЛЕНИЯ-МОНОЛИТА.md).
Модуль не зависит от бизнес-логики: ему передают корень статики и пределы, поэтому
его можно испытывать отдельно (tests/audit_fixes_test.py, tests/deployment_test.py).

  * `static_response(handler, path, static_dir, stream_limit, cache_max_age)` — отдача
    файла интерфейса: ETag и 304 для версионированных JS/CSS, `no-store` для документов,
    потоковая передача крупных файлов;
  * `Server` — ThreadingMixIn с семафором: лишние запросы получают быстрый 503.
"""
import json
import logging
import os
import threading
import urllib.parse

import http.server
import socketserver

LOG = logging.getLogger("supip")

MIME = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
        ".css": "text/css; charset=utf-8", ".json": "application/json; charset=utf-8",
        ".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
        ".ico": "image/x-icon",
        ".woff2": "font/woff2", ".txt": "text/plain; charset=utf-8",
        ".pdf": "application/pdf", ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}
CACHEABLE_EXT = (".js", ".css", ".svg", ".png", ".ico", ".woff2")


def static_response(handler, path, static_dir, stream_limit=1024 * 1024, cache_max_age=300):
    """Отдать файл интерфейса. Возвращает True, если ответ уже записан.

    Правила кэширования (P3 аудита v1.38.0): документы и данные — `no-store`;
    версионированные ресурсы — `public, max-age=N, must-revalidate` с ETag и ответом 304.
    """
    if path in ("/", ""):
        path = "/index.html"
    rel = os.path.normpath(urllib.parse.unquote(path)).lstrip("/\\")
    full = os.path.abspath(os.path.join(static_dir, rel))
    # Путь на другом диске даёт ValueError в commonpath — это заведомо выход за каталог статики.
    try:
        inside = os.path.commonpath([full, os.path.abspath(static_dir)]) == os.path.abspath(static_dir)
    except ValueError:
        inside = False
    if not inside or not os.path.isfile(full):
        body = "404 · Не найдено".encode("utf-8")
        handler._headers(404, "text/plain; charset=utf-8", len(body))
        handler.wfile.write(body)
        return True
    ext = os.path.splitext(full)[1].lower()
    ctype = MIME.get(ext, "application/octet-stream")
    st = os.stat(full)
    etag = 'W/"%x-%x"' % (int(st.st_mtime), st.st_size)
    cacheable = ext in CACHEABLE_EXT
    cache = "public, max-age=%d, must-revalidate" % cache_max_age if cacheable else "no-store"
    last_modified = handler.date_time_string(int(st.st_mtime))
    inm = (handler.headers.get("If-None-Match") or "").strip()
    if cacheable and inm and etag in [x.strip() for x in inm.split(",")]:
        handler._headers(304, "text/plain; charset=utf-8", 0,
                         {"ETag": etag, "Last-Modified": last_modified}, cache=cache)
        return True
    extra = {"ETag": etag, "Last-Modified": last_modified}
    if st.st_size > stream_limit:
        handler._headers(200, ctype, st.st_size, extra, cache=cache)
        with open(full, "rb") as f:
            while True:
                chunk = f.read(256 * 1024)
                if not chunk:
                    break
                handler.wfile.write(chunk)
        return True
    with open(full, "rb") as f:
        data = f.read()
    handler._headers(200, ctype, len(data), extra, cache=cache)
    handler.wfile.write(data)
    return True


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    """HTTP-сервер с ограничением одновременных запросов (P1 аудита v1.38.0).

    ThreadingMixIn создаёт поток на соединение; семафор держит предел concurrency,
    а лишние запросы получают быстрый 503 вместо накопления потоков и памяти.
    """

    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 128

    def __init__(self, *args, concurrency=64, **kwargs):
        self.concurrency = max(1, int(concurrency))
        super().__init__(*args, **kwargs)
        self._slots = threading.BoundedSemaphore(self.concurrency)

    def busy_response(self, request):
        body = json.dumps({"ok": False, "error": {"code": "BUSY", "title": "Сервер занят",
                                                  "message": "Превышен предел одновременных запросов, повторите позже"}},
                          ensure_ascii=False).encode("utf-8")
        request.settimeout(5)
        request.sendall(b"HTTP/1.1 503 Service Unavailable\r\n"
                        b"Content-Type: application/json; charset=utf-8\r\n"
                        b"Cache-Control: no-store\r\nRetry-After: 5\r\nContent-Length: "
                        + str(len(body)).encode() + b"\r\nConnection: close\r\n\r\n" + body)

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):
            LOG.warning("Предел одновременных запросов (%s) достигнут: %s получает 503",
                        getattr(self, "concurrency", "?"), client_address)
            try:
                self.busy_response(request)
            except OSError:
                pass
            finally:
                self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()
