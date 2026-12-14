#!/usr/bin/env python3
"""Run on the office runner. Only the send command can use SFTP."""
import argparse
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from nexus import CHANNELS, FORMATS, Nexus, check, digest, safe

def build_id():
    return {"channel": args.channel, "project": os.environ["CI_PROJECT_ID"],
            "pipeline": os.environ["CI_PIPELINE_ID"], "commit": os.environ["CI_COMMIT_SHA"]}

def publish():
    base = Path("dist")
    check(base.is_dir() and not base.is_symlink(), "Нужен каталог dist")
    items = []
    clients = {}
    seen = set()
    candidates = sorted(base.rglob("*"))
    packages = [f for f in candidates if f.suffix in (".deb", ".rpm") and f.is_file()]
    check(0 < len(packages) <= 500, "В dist должно быть от 1 до 500 пакетов")
    check(all(0 < f.stat().st_size < 2*1024**3 for f in packages), "Размер пакета должен быть от 1 байта до 2 GiB (исключая границу)")
    check(sum(f.stat().st_size for f in packages) < 8*1024**3, "Слишком большая сборка")
    for f in candidates:
        check(not f.is_symlink(), "Ссылки в dist запрещены")
        if not f.is_file() or f.suffix not in (".deb", ".rpm"):
            continue
        fmt = "apt" if f.suffix == ".deb" else "yum"
        path = safe("packages/" + f.name)
        check(path not in seen, f"Дублируется имя {f.name}")
        seen.add(path)
        if fmt not in clients:
            nx = Nexus("OFFICE", fmt, args.channel)
            clients[fmt] = (nx, nx.index())
        nx, idx = clients[fmt]
        with f.open("rb") as stream:
            sha = digest(stream)
            target = nx.find(idx, path, sha)
            if target:
                check(nx.get(target) == sha, "Ошибка проверки в офисе")
                print("SKIP", target, sha)
            else:
                idx, target = nx.put(path, sha, stream)
                clients[fmt] = (nx, idx)
        items.append({"format": fmt, "office_path": target, "name": f.name, "sha256": sha})
    check(0 < len(items) <= 500, "В dist должно быть от 1 до 500 пакетов")
    Path("delivery.json").write_text(json.dumps(dict(build_id(), files=items), indent=2)+"\n")

def sftp(work, commands, quiet=False):
    host = os.environ["SFTP_HOST"]
    port = int(os.getenv("SFTP_PORT", "22"))
    check(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.-]*", host) and 1 <= port <= 65535, "SFTP_HOST/PORT")
    cmd = ["sftp", "-F", "/dev/null", "-P", str(port), "-i", str(work/"key"),
           "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
           "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=3",
           "-o", "StrictHostKeyChecking=yes", "-o", "UserKnownHostsFile="+str(work/"hosts"),
           "-b", "-", "nx-"+args.channel+"@"+host]
    return subprocess.run(cmd, input=commands+"\n", text=True, cwd=work, capture_output=quiet,
                          check=not quiet).returncode

def send(work):
    manifest = json.loads(Path("delivery.json").read_text())
    check(all(manifest[k] == v for k, v in build_id().items()), "Манифест другого pipeline")
    check(0 < len(manifest["files"]) <= 500, "Размер манифеста")
    uid = secrets.token_hex(16)
    manifest["id"] = uid
    print("ID доставки", uid, flush=True)
    for var, name in (("SFTP_KEY","key"),("SFTP_KNOWN_HOSTS","hosts"),("SIGN_KEY","sign")):
        shutil.copyfile(os.environ[var], work/name)
        (work/name).chmod(0o600)
    data = json.dumps(manifest, sort_keys=True).encode()
    check(len(data) <= 1024*1024, "Слишком большой манифест")
    (work/"manifest").write_bytes(data)
    subprocess.run(["ssh-keygen","-Y","sign","-f","sign","-n","nexus-delivery","manifest"],
                   check=True, cwd=work, stdin=subprocess.DEVNULL)
    with zipfile.ZipFile(work/"bundle.zip", "w", compression=zipfile.ZIP_STORED) as z:
        z.writestr("manifest", data)
        z.write(work/"manifest.sig","manifest.sig")
        for i, item in enumerate(manifest["files"]):
            check(item["format"] in FORMATS, "Неверный формат")
            nx = Nexus("OFFICE", item["format"], args.channel)
            with z.open(str(i),"w",force_zip64=True) as output:
                check(nx.get(item["office_path"],output) == item["sha256"], "SHA-256 офиса изменился")
    check((work/"bundle.zip").stat().st_size <= 8*1024**3, "Лимит отправления 8 GiB")
    (work/"bundle.zip").chmod(0o640)
    sftp(work, f"put bundle.zip /in/{uid}.part\nrename /in/{uid}.part /in/{uid}.ready")
    print("Передано. Ожидание квитанции", flush=True)
    deadline = time.monotonic() + int(os.getenv("WAIT_SECONDS","900"))
    while time.monotonic() < deadline:
        time.sleep(10)
        if sftp(work, f"get /out/{uid}.json receipt", quiet=True) == 0:
            receipt = json.loads((work/"receipt").read_text())
            print(json.dumps(receipt, ensure_ascii=False))
            check(receipt["id"] == uid and receipt["ok"] is True and
                  receipt["count"] == len(manifest["files"]), "Ошибка импорта на проекте")
            return
    sys.exit(f"Нет подтверждения. Проверьте /out/{uid}.json и журнал импортёра.")

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("publish","send"))
    parser.add_argument("channel", choices=CHANNELS)
    args = parser.parse_args()
    if args.action == "publish":
        publish()
    else:
        with tempfile.TemporaryDirectory() as tmp:
            send(Path(tmp).resolve())
