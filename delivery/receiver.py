#!/usr/bin/env python3
"""Scheduled local import. One service account and one SFTP jail per channel."""
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import zipfile
from nexus import CHANNELS, FORMATS, Nexus, check, digest, safe

def receive(file, uid, work):
    fd = os.open(file, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as stream:
        st = os.fstat(fd)
        check(stat.S_ISREG(st.st_mode) and st.st_size <= 8*1024**3, "Размер или тип файла")
        with zipfile.ZipFile(stream) as z:
            check(len(z.infolist()) <= 502 and all(x.compress_type == zipfile.ZIP_STORED
                  for x in z.infolist()), "Недопустимый ZIP")
            check(z.getinfo("manifest").file_size <= 1024**2 and
                  z.getinfo("manifest.sig").file_size < 16384, "Слишком большая подпись или манифест")
            raw = z.read("manifest")
            sig = work/"manifest.sig"
            sig.write_bytes(z.read("manifest.sig"))
            subprocess.run(["ssh-keygen","-Y","verify","-f",os.environ["ALLOWED_SIGNERS"],
                            "-I",channel,"-n","nexus-delivery","-s",str(sig)],input=raw,check=True)
            m = json.loads(raw)
            check(m["id"] == uid and m["channel"] == channel and
                  m["project"] == os.environ["SOURCE_PROJECT_ID"], "Чужая доставка")
            files = m["files"]
            check(0 < len(files) <= 500 and len(files)+2 == len(z.infolist()), "Состав доставки")
            print("Pipeline",m["pipeline"],"commit",m["commit"], flush=True)
            seen = set()
            for i, item in enumerate(files):
                fmt = item["format"]
                name = safe(item["name"])
                check(fmt in FORMATS and "/" not in name and name not in seen and
                      name.endswith(".deb" if fmt == "apt" else ".rpm"), "Имя или формат пакета")
                seen.add(name)
                check(z.getinfo(str(i)).file_size < 2*1024**3, "Пакет должен быть меньше 2 GiB")
                with z.open(str(i)) as src, (work/name).open("xb") as dst:
                    check(digest(src,dst) == item["sha256"], f"Ошибка SHA-256 {name}")
    clients = {}
    for item in files:
        fmt, sha = item["format"], item["sha256"]
        path = "packages/" + item["name"]
        if fmt not in clients:
            nx = Nexus("PROJECT",fmt,channel)
            clients[fmt] = (nx, nx.index())
        nx, idx = clients[fmt]
        target = nx.find(idx,path,sha)
        if target:
            check(nx.get(target) == sha, f"Ошибка SHA-256 {target}")
            print("SKIP",target,sha)
        else:
            with (work/item["name"]).open("rb") as stream:
                idx, target = nx.put(path,sha,stream)
                clients[fmt] = (nx,idx)
    return len(files)

def process():
    root = Path(os.environ["SPOOL"])
    for file in sorted((root/"in").glob("*.ready")):
        uid = file.stem
        if not re.fullmatch("[a-f0-9]{32}",uid):
            continue
        receipt = root/"out"/(uid+".json")
        if receipt.exists():
            if not file.is_dir():
                file.unlink(missing_ok=True)
            continue
        print("Доставка",uid, flush=True)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                n = receive(file,uid,Path(tmp))
            result = dict(id=uid,ok=True,count=n)
        except Exception as exc:
            print("Ошибка",uid,type(exc).__name__,str(exc)[:400],file=sys.stderr,flush=True)
            result = dict(id=uid,ok=False,count=0,error=type(exc).__name__)
        partial = receipt.with_suffix(".tmp")
        partial.write_text(json.dumps(result)+"\n")
        partial.chmod(0o640)
        partial.replace(receipt)
        if not file.is_dir():
            file.unlink(missing_ok=True)

if __name__ == "__main__":
    channel = sys.argv[1]
    check(channel in CHANNELS, "Канал не разрешён")
    process()
