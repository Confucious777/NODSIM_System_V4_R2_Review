"""Serve the local NODSIM preview read-only on a selected campus interface."""

import argparse
import http.client
import ipaddress
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import re
import shutil
from urllib.parse import unquote, urlsplit


PRIVATE_NETWORKS = tuple(ipaddress.IPv4Network(cidr) for cidr in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",
))
PRIVATE_FILES = re.compile(
    r"^/api/v1/(?:system(?:/|$)|health$|assets/[^/]+/download$|artifacts/[^/]+/download$|"
    r"workflows/[^/]+/artifacts/[^/]+/download$|projects/[^/]+/(?:v2-)?export$|"
    r"models/[^/]+/field-files/(?:source_mapping|network|vtp)$)"
)
RESPONSE_HEADERS = {"content-type", "content-length", "content-encoding", "content-disposition"}


class CampusPreview(BaseHTTPRequestHandler):
    server_version = "NODSIM-Campus"
    timeout = 20

    def reply(self, status, message):
        data = json.dumps({"message": message}, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def preview(self):
        self.close_connection = True
        origin = f"http://{self.server.public_host}"
        peer = ipaddress.IPv4Address(self.client_address[0])
        if not any(peer in network for network in PRIVATE_NETWORKS):
            return self.reply(403, "校园网内部访问")
        if self.headers.get("Host") != self.server.public_host:
            return self.reply(403, "请使用校园网入口地址")
        if self.headers.get("Origin") not in (None, origin):
            return self.reply(403, "只允许同源访问")
        target = urlsplit(self.path)
        path = unquote(target.path)
        parts = path.split("/")
        if (target.netloc or target.scheme or not path.startswith("/") or "\\" in path
                or any(part in (".", "..") for part in parts) or "//" in path):
            return self.reply(400, "请求地址无效")
        if PRIVATE_FILES.match(path.rstrip("/")):
            return self.reply(403, "该资料仅在本机工作台开放")
        upstream = http.client.HTTPConnection("127.0.0.1", self.server.upstream_port, timeout=60)
        try:
            upstream.request(self.command, self.path, headers={
                "Accept-Encoding": self.headers.get("Accept-Encoding", "identity"),
            })
            response = upstream.getresponse()
        except (OSError, http.client.HTTPException):
            upstream.close()
            return self.reply(502, "NODSIM 本机服务暂不可用")
        try:
            self.send_response(response.status)
            for name, value in response.getheaders():
                if name.lower() in RESPONSE_HEADERS:
                    self.send_header(name, value)
            self.send_header("X-Robots-Tag", "noindex, nofollow")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if self.command == "GET":
                shutil.copyfileobj(response, self.wfile, 128 * 1024)
        except OSError:
            pass
        finally:
            upstream.close()

    do_GET = do_HEAD = preview

    def reject_write(self):
        self.close_connection = True
        return self.reply(405, "校园网入口为只读，请在本机工作台运行计算或编辑数据")

    do_POST = do_PATCH = do_PUT = do_DELETE = do_OPTIONS = reject_write

    def log_message(self, fmt, *args):
        if len(args) > 1 and str(args[1]).startswith("5"):
            super().log_message(fmt, *args)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind", required=True, type=ipaddress.IPv4Address)
    parser.add_argument("--port", default=8873, type=int)
    parser.add_argument("--upstream", default=8863, type=int)
    args = parser.parse_args()
    if not any(args.bind in network for network in PRIVATE_NETWORKS):
        parser.error("--bind must be the private IPv4 address of the campus adapter")
    with ThreadingHTTPServer((str(args.bind), args.port), CampusPreview) as server:
        server.public_host = f"{args.bind}:{server.server_port}"
        server.upstream_port = args.upstream
        print(f"NODSIM campus preview http://{server.public_host}/#v3/01", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
