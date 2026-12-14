#!/usr/bin/env python3
"""Push-only delivery. Requires Python 3.9+ and trusted HTTPS endpoints."""
import base64
import hashlib
import http.client
import json
import os
import re
import ssl
import time
from urllib.parse import quote, urlencode, urlsplit

CHANNELS = ("release", "testing", "developer")
FORMATS = ("apt", "yum")
BLOCK = 1024 * 1024


def check(ok, message):
    if not ok:
        raise ValueError(message)


def safe(path):
    check(isinstance(path, str) and path and
          all(p not in ("", ".", "..") and re.fullmatch(r"[a-zA-Z0-9._+~:@=-]+", p)
              for p in path.split("/")), f"Недопустимый путь {path!r}")
    return path


def relevant(fmt, path):
    return ((fmt == "apt" and path.endswith(".deb")) or
            (fmt == "yum" and path.endswith(".rpm") and "repodata" not in path.split("/")))


def digest(stream, out=None):
    h = hashlib.sha256()
    for block in iter(lambda: stream.read(BLOCK), b""):
        h.update(block)
        if out is not None:
            out.write(block)
    return h.hexdigest()


class Nexus:
    def __init__(self, site, fmt, channel):
        self.site = site
        self.fmt = fmt
        self.repo = fmt + "-" + channel
        self.root = "/repository/" + self.repo + "/"
        self.host = urlsplit(os.environ[site + "_URL"])
        check(self.host.scheme == "https" and self.host.hostname and
              self.host.path in ("", "/") and not self.host.username and
              not self.host.password and not self.host.query and not self.host.fragment,
              f"{site}_URL должен иметь вид https://host[:port]")
        user = os.environ[site + "_USER"]
        pwd = os.environ[site + "_PASS"]
        check(user and ":" not in user and pwd, "Нужны учётные данные")
        self.auth = "Basic " + base64.b64encode((user + ":" + pwd).encode()).decode()
        self.ctx = ssl.create_default_context()
        if os.getenv("NEXUS_CA_FILE"):
            self.ctx.load_verify_locations(os.environ["NEXUS_CA_FILE"])

    def call(self, method, uri, data=None, download=False, out=None):
        conn = http.client.HTTPSConnection(self.host.hostname, self.host.port,
                                           context=self.ctx, timeout=600)
        headers = {"Authorization": self.auth}
        if data is not None:
            headers["Content-Length"] = str(os.fstat(data.fileno()).st_size)
            headers["Content-Type"] = ("multipart/form-data" if self.fmt == "apt"
                                       else "application/octet-stream")
        try:
            conn.request(method, uri, data, headers)
            r = conn.getresponse()
            check(r.status == 200 if method == "GET" else 200 <= r.status < 300,
                  f"{self.site} {method} {uri.split('?')[0]} HTTP {r.status}")
            if download:
                return digest(r, out)
            return r.read()
        finally:
            conn.close()

    def get(self, path, out=None):
        return self.call("GET", self.root + quote(safe(path), safe="/"),
                         download=True, out=out)

    def index(self):
        params = {"repository": self.repo}
        seen = set()
        result = {}
        while True:
            page = json.loads(self.call("GET", "/service/rest/v1/assets?" + urlencode(params)))
            for asset in page["items"]:
                check(asset["repository"] == self.repo and asset["format"] == self.fmt,
                      "Проверьте тип и имя репозитория")
                path = asset["path"]
                if not relevant(self.fmt, path):
                    continue
                safe(path)
                sha = (asset.get("checksum") or {}).get("sha256") or self.get(path)
                check(re.fullmatch("[a-f0-9]{64}", sha), f"Нет SHA-256 для {path}")
                check(path not in result or result[path] == sha, "Состав изменился. Повторите.")
                result[path] = sha
            token = page.get("continuationToken")
            if not token:
                return result
            check(token not in seen, "API повторил continuationToken")
            seen.add(token)
            params["continuationToken"] = token

    def find(self, index, path, sha):
        if self.fmt == "apt":
            return next((p for p, h in index.items() if h == sha), None)
        if path in index:
            check(index[path] == sha, f"Конфликт SHA-256 по пути {path}, нужна новая версия")
            return path
        return None

    def put(self, path, sha, stream):
        stream.seek(0)
        if self.fmt == "apt":
            self.call("POST", self.root, stream)
        else:
            self.call("PUT", self.root + quote(safe(path), safe="/"), stream)
        for delay in (0, 2, 4, 8, 16, 30):
            time.sleep(delay)
            new = self.index()
            target = self.find(new, path, sha)
            if target:
                check(self.get(target) == sha, f"Ошибка проверки {target}")
                print("OK", self.site, self.repo, target, sha, flush=True)
                return new, target
        raise ValueError("Файл ещё не виден в API. Проверьте Nexus и повторите задание.")


