#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
[[ $EUID -eq 0 ]] || { echo "Запустите от root"; exit 1; }
for ch in release testing developer; do
  for u in nx-$ch import-$ch; do
    if getent passwd "$u" >/dev/null; then echo "Пользователь $u уже есть"; exit 1; fi
  done
  if getent group "nx-$ch" >/dev/null; then echo "Группа nx-$ch уже есть"; exit 1; fi
  for f in "$ch".sftp.pub "$ch".sign.pub; do
    ssh-keygen -lf "keys/$f"
  done
done
install -d -o root -g root -m 755 /srv/nx-drop /etc/ssh/nexus-keys /opt/nx-import /etc/nx-import
install -m 644 ../delivery/{receiver,nexus}.py /opt/nx-import/
install -m 644 nx-import@.{service,timer} /etc/systemd/system/
for ch in release testing developer; do
  groupadd --system "nx-$ch"
  useradd --system --no-create-home --home-dir /in --gid "nx-$ch" --shell /usr/sbin/nologin "nx-$ch"
  useradd --system --no-create-home --home-dir /nonexistent --gid "nx-$ch" --shell /usr/sbin/nologin "import-$ch"
  base="/srv/nx-drop/$ch"
  install -d -o root -g root -m 755 "$base"
  install -d -o "import-$ch" -g "nx-$ch" -m 2770 "$base/in"
  install -d -o "import-$ch" -g "nx-$ch" -m 2750 "$base/out"
  awk 'NR==1 {print "restrict",$1,$2}' "keys/$ch.sftp.pub" > "/etc/ssh/nexus-keys/nx-$ch"
  awk -v ch="$ch" 'NR==1 {print ch,$1,$2}' "keys/$ch.sign.pub" > "/etc/nx-import/$ch.signers"
  chmod 644 "/etc/ssh/nexus-keys/nx-$ch" "/etc/nx-import/$ch.signers"
  install -m 600 /dev/null "/etc/nx-import/$ch.env"
  printf 'PROJECT_URL=https://nexus.project.example.org\nPROJECT_USER=import-%s\nPROJECT_PASS=CHANGE_ME\nSOURCE_PROJECT_ID=123\n' "$ch" > "/etc/nx-import/$ch.env"
done
systemctl daemon-reload
echo 'Заполните /etc/nx-import/*.env, добавьте Match в sshd_config и включите таймеры по инструкции.'
