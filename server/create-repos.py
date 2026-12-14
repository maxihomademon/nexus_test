#!/usr/bin/env python3
"""Create six hosted repositories. Does not accept the EULA or update existing settings."""
import base64
import getpass
import http.client
import json
from pathlib import Path
import re
import ssl
import sys
from urllib.parse import urlsplit

if len(sys.argv) != 4:
    sys.exit("python3 create-repos.py https://nexus.office.example.org bookworm /root/apt-keys")
url = urlsplit(sys.argv[1])
suite = sys.argv[2]
assert url.scheme == "https" and url.hostname and not url.username and url.path in ("","/")
assert re.fullmatch(r"[a-z0-9][a-z0-9.-]*",suite)
keydir = Path(sys.argv[3])
ctx = ssl.create_default_context()
admin = getpass.getpass("Пароль локального admin Nexus: ")
auth = base64.b64encode(("admin:"+admin).encode()).decode()

def call(method, route, obj=None):
    c = http.client.HTTPSConnection(url.hostname, url.port, context=ctx, timeout=120)
    try:
        c.request(method, "/service/rest/v1/repositories"+route,
                  json.dumps(obj) if obj is not None else None,
                  {"Authorization":"Basic "+auth,"Content-Type":"application/json"})
        r = c.getresponse()
        data = r.read()
        if r.status not in (200,201,204):
            sys.exit(f"{method} {route}: HTTP {r.status}. Проверьте права и журнал Nexus.")
        return json.loads(data) if data else None
    finally:
        c.close()

existing = {r["name"]:r for r in call("GET","")}
for channel in ("developer","testing","release"):
    for fmt in ("apt","yum"):
        name = fmt+"-"+channel
        if name in existing:
            if existing[name]["format"] != fmt or existing[name]["type"] != "hosted":
                sys.exit("Конфликт формата "+name)
            print("Уже существует. Проверьте параметры вручную:",name)
            continue
        repo = dict(name=name,online=True,storage=dict(blobStoreName="default",
                    strictContentTypeValidation=True,writePolicy="ALLOW_ONCE"))
        if fmt == "apt":
            key = (keydir/(channel+".asc")).read_text()
            if "BEGIN PGP PRIVATE KEY BLOCK" not in key:
                sys.exit("Ожидается закрытый ключ в ASCII armor")
            repo.update(apt={"distribution":suite},aptSigning={"keypair":key,
                        "passphrase":getpass.getpass("Passphrase для "+name+": ")})
        else:
            repo.update(yum={"repodataDepth":0,"deployPolicy":"STRICT"})
        call("POST","/"+fmt+"/hosted",repo)
        print("Создан",name)
