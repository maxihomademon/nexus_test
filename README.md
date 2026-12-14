# GitLab и два Nexus для DEB и RPM

**Инструкция для администратора и оператора выпуска** · 14 декабря 2026 г.  
Две независимые установки Nexus Repository Community Edition в Docker. Между площадками доступен только SSH/SFTP из офиса. Оператор выбирает сборку в GitLab. В этом комплекте нет паролей, ключей, сертификатов или образов.

## 1. Как будет работать доставка

```text
ОФИС
  GitLab → тесты → publish_office → Nexus в Docker + PostgreSQL
                                       │
  Оператор → send_project ← DEB и RPM ─┘
                  │
                  │ SFTP · TCP/22 · соединение открывает Runner
                  ▼
ПРОЕКТ
  OpenSSH → входящий ZIP → проверка подписи и SHA-256
                                      │
                                      ▼
       Квитанция в SFTP ← импортёр → Nexus в Docker + PostgreSQL
                                      │
                                      ├── APT → Debian / Ubuntu / Astra
                                      └── YUM → RHEL / Rocky / AlmaLinux
```

1. GitLab собирает и тестирует пакеты. Успешный job сборки сохраняет их в артефакте `dist/`. RPM подписывают до публикации.
2. Задание `publish_office` автоматически отправляет файлы в соответствующий канал офиса. После проверки байтов оно сохраняет `delivery.json` со списком пакетов, их путями в Nexus, SHA-256, ID проекта, pipeline и commit.
3. Оператор открывает **нужный pipeline** и нажимает **Play** у `send_project`. Runner скачивает именно эти файлы из офисного Nexus, сверяет контрольные суммы, подписывает манифест и отправляет комплект через SFTP. Повторной сборки нет.
4. На проекте каждые 15 секунд после окончания предыдущей проверки локальный таймер проверяет входящие файлы. Служба проверяет подпись, канал, ID исходного проекта, список и хеши всех файлов. Затем публикует их в локальный Nexus, повторно скачивает опубликованные файлы для проверки и кладёт квитанцию в `/out`.
5. Runner читает квитанцию новым **исходящим** SFTP-подключением. Зелёное задание означает, что подтверждены файлы в Nexus. Обновление индексов может закончиться позже. Установка на клиентские машины — отдельная операция.

**Направление сети.** Соединения открывает офис. Требуются ответные пакеты внутри TCP-сеанса и права SFTP на чтение квитанции. При физическом диоде без ответов SSH невозможен. Для такого случая понадобится отдельное средство односторонней передачи файлов. Если разрешён только SFTP с правом записи, без чтения, эта версия не получит подтверждение. Понадобится локальный контроль импорта на проекте.

**Почему так.** У Nexus APT и YUM разные форматы индексов, методы загрузки и модель подписей. Создаём по три репозитория каждого формата. Встроенная Content Replication требует лицензии и использует прокси, который должен обращаться к источнику. Здесь проекту доступ в офис не нужен. Не копируйте рабочие каталоги Nexus, PostgreSQL, blob store, `dists/`, `repodata/` или контейнеры с данными между площадками. Каждый Nexus сам строит свои индексы.

| Ветка GitLab | DEB на обеих площадках | RPM на обеих площадках | SFTP-пользователь |
|---|---|---|---|
| `developer` | `apt-developer` | `yum-developer` | `nx-developer` |
| `testing` | `apt-testing` | `yum-testing` | `nx-testing` |
| `release` | `apt-release` | `yum-release` | `nx-release` |

На одной площадке шесть репозиториев, на двух — двенадцать. Это три логических канала на каждой площадке. Если сборка содержит только DEB или только RPM, второй формат останется без изменений. Другие ветки и теги задания публикации не запускают. Канал фиксирован в сборке, при отправке его поменять нельзя. Удаления, пользователи и настройки не переносятся.

## 2. Что подставить до начала

В примере серверы работают под Debian 12 amd64 с systemd, обычным Docker Engine от root и Compose v2. Клиенты в примерах — Debian 12 и совместимая с RHEL 9 система x86_64. Локальный GitLab и его сборка уже существуют. Доступ администратора нужен отдельно на обоих серверах. Пример рассчитан на свежую установку, один проект GitLab и два выделенных хоста. SFTP и импортёр находятся на проектном сервере Nexus. Если есть только внешний SFTP-шлюз, согласуйте общий входящий каталог или локальный перенос из него на проект, права и обратную выдачу квитанций.

| В примере | Заменить своим значением |
|---|---|
| `nexus.office.example.org` | DNS-имя офисного сервера, доступное Runner и офисным клиентам |
| `nexus.project.example.org` | DNS-имя сервера на проекте, доступное местным клиентам и импортёру |
| `drop.project.example.org` | SSH-имя проектного сервера, доступное Runner, допускается отдельный NAT |
| `123` | Числовой Project ID из GitLab, не ID группы и не номер pipeline |
| `bookworm` | Distribution APT. Для Ubuntu 24.04 примером будет `noble`. Для Astra Linux проверьте совместимость сборки и выбранное имя дистрибутива |
| `build_packages`, `nexus-office` | Имя текущей сборочной задачи и тег доверенного Runner |

Для одной линейки DEB достаточно одной Distribution в каждом APT-канале. Если один и тот же пакет отдельно собирается под Debian, Ubuntu и Astra или под EL8 и EL9, выделите раздельные наборы репозиториев по совместимости. Пример не разделяет несовместимые ОС. Не помещайте несовместимые пакеты с одинаковыми именами и версиями в общий канал.

### Сеть и ресурсы

| Кто открывает соединение | Куда | Назначение |
|---|---|---|
| Runner в офисе | офисный Nexus TCP 443 | загрузка и скачивание пакетов |
| Runner в офисе | проектный SFTP TCP 22 | отправка файлов и чтение квитанций |
| Импортёр проекта | свой Nexus TCP 443 | публикация и проверка через Nginx |
| Клиенты и администраторы | свой Nexus TCP 443 | APT, DNF и веб-интерфейс |
| Nginx на хосте | 127.0.0.1 TCP 8081 | внутренний HTTP Nexus |
| Nexus в Docker | db TCP 5432 в сети Compose | локальный PostgreSQL |

На межсетевом экране проекта разрешите TCP 22 только с адреса Runner после NAT и с разрешённых адресов администрирования. Не публикуйте 5432 и 8081 в локальную сеть. Между площадками 443 не нужен. Оставьте разрешённый административный SSH, проверьте DNS, время NTP, локальные центры сертификации и доступ к зависимости пакетов. Для изолированного проекта предусмотрите локальные зеркала штатных репозиториев ОС. В примере хранятся только собственные пакеты.

Для пилота с небольшой нагрузкой можно начать с 4–8 vCPU, 16–24 ГиБ RAM и SSD на сервер, измерить нагрузку обоих контейнеров и запас памяти. Это ориентир для совместного размещения. Для промышленной нагрузки используйте таблицы Sonatype по Nexus и БД. Расчёт места для каждой площадки — средний суммарный объём сборки × сборок в сутки × дней хранения плюс БД, индексы, временные файлы и запас. Например, 300 МБ × 15 × 90 ≈ 405 ГБ до запаса. На проекте считайте только отправленные сборки. Выделите квоты для SFTP, место под входящий ZIP и его распаковку, отдельное хранилище резервных копий. Следите за inode и сроком сертификатов.

У Community Edition по документации на дату подготовки лимиты составляют 40 000 компонентов и 100 000 запросов в сутки на экземпляр. Следите за Usage Center. Скрипт последовательно читает страницы списка assets и выполняет проверочные скачивания. Для очень больших репозиториев оцените нагрузку до внедрения. В контейнерах используем PostgreSQL. Sonatype указывает, что встроенная H2 для контейнерных развёртываний не поддерживается.

### Состав комплекта

- `server/` копируется на оба сервера **до** инициализации. Каждый сервер генерирует свои секреты.
- `project/` и соседняя `delivery/` нужны администраторам проектного сервера для настройки приёма.
- В GitLab достаточно `delivery/office.py`, `delivery/nexus.py` и `gitlab-ci.yml`. Не добавляйте секреты или подготовленные каталоги серверов в Git.
- Дальнейшие команды для серверов выполняйте из root-shell, открытой через `sudo -i`. Сначала распакуйте ZIP и для удобства укажите в `KIT` абсолютный путь к каталогу, содержащему README.md. На обоих хостах используйте исходный чистый комплект.

## 3. Установка Docker и Nexus на двух серверах

### 3.1. Подготовить Debian

Если актуальные Docker Engine и Compose v2 уже есть, переходите к проверкам. На чистом Debian с доступом к разрешённым зеркалам выполните следующее. Для Ubuntu используйте репозиторий Docker для Ubuntu из раздела ссылок. Не подключайте к нему репозиторий Debian.

```bash
KIT=/root/nexus-kit
apt-get update
apt-get install -y ca-certificates curl gnupg openssl nginx python3 unzip openssh-client
install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/debian/gpg -o /etc/apt/keyrings/docker.asc
chmod a+r /etc/apt/keyrings/docker.asc
. /etc/os-release
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/debian $VERSION_CODENAME stable" > /etc/apt/sources.list.d/docker.list
apt-get update
apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
systemctl enable --now docker nginx
docker version
docker compose version
ss -lntp | grep -E ':(443|8081|5432) ' || true
df -h /opt /var/lib/docker /tmp
```

Если есть занятые порты, ранее установленный Docker, Podman или прокси, согласуйте сосуществование с текущей конфигурацией. Не удаляйте рабочие контейнеры. Для закрытой сети подготовьте ещё и системные пакеты с зависимостями через внутреннее зеркало. Команды для переноса образов ниже не устанавливают сам Docker.

### 3.2. Запустить контейнеры

```bash
install -d -m 700 /opt/nexus
cp -a "$KIT/server/." /opt/nexus/
cd /opt/nexus
bash init.sh
docker compose config --quiet
docker compose pull
docker compose up -d
docker compose ps
docker compose logs --tail=80 db nexus
```

`init.sh` запускается один раз. Он создаёт каталог `data` для UID/GID 200, два случайных пароля в `.env` и уникальный ключ шифрования секретов в `nexus-secrets.json`. Последний доступен процессу Nexus только для чтения. Не меняйте ключ после запуска без процедуры re-encryption. Храните зашифрованную резервную копию. Доступ к Docker равнозначен административному доступу к секретам. Команда `docker compose config` без `--quiet` может раскрыть пароли.

В `compose.yaml` образы Nexus 3.99.2 и PostgreSQL 16 Bookworm закреплены по digest. База хранится в именованном томе Compose `pgdata`, данные Nexus в `/opt/nexus/data`. Сохраняйте имя каталога проекта Compose. При смене имени может создаться пустой том. Скрипт `init-db.sql` отрабатывает только при первом запуске пустого тома и создаёт БД, схему, роль-владельца `nexus` без superuser и расширение `pg_trgm`. Healthcheck проверяет подключение и работу расширения. Не запускайте `docker compose down -v` для действующего экземпляра.

При первом старте подождите несколько минут. Ожидается HTTP 200 по обоим адресам. Код готовности не означает завершения лицензионной настройки.

```bash
cd /opt/nexus
curl -fsS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8081/service/rest/v1/status
curl -fsS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8081/service/rest/v1/status/writable
docker compose exec -T db psql -U postgres -d nexus -c "SELECT count(*) FROM pg_tables WHERE schemaname='nexus';"
docker compose exec -T db psql -U postgres -d nexus -c 'SELECT extname,extowner::regrole FROM pg_extension;'
docker compose exec -T nexus sh -c 'id; ulimit -n'
```

Если Docker сообщает об ошибке `rlimit`, проверьте hard limit процесса Docker, ограничения хоста и контейнерной среды. Шаблон задаёт 65536. Для промышленного контура настройте хост по требованиям Sonatype. Переменную `NEXUS_NOFILE` используйте для согласованного с хостом значения.

### 3.3. Перенести образы без интернета

Вместо `docker compose pull` на проекте выполните эти действия. Используйте одинаковую архитектуру процессора. В офисе после успешного pull создайте переносимые локальные теги.

```bash
cd /opt/nexus
docker tag "$(docker compose images -q nexus)" local/nexus:3.99.2
docker tag "$(docker compose images -q db)" local/pg:nexus16
docker save -o /root/nexus-images.tar local/nexus:3.99.2 local/pg:nexus16
cd /root
sha256sum nexus-images.tar > nexus-images.tar.sha256
```

Перенесите два файла по разрешённому административному каналу и отдельно сверьте хеш у отправителя. Используйте выделенную административную передачу, поскольку приёмник пакетов образы не загружает. На проекте после `bash init.sh` выполните следующее.

```bash
cd /root
sha256sum -c nexus-images.tar.sha256
docker load -i nexus-images.tar
cd /opt/nexus
printf '%s\n' 'NEXUS_IMAGE=local/nexus:3.99.2' 'PG_IMAGE=local/pg:nexus16' >> .env
docker compose config --quiet
docker compose up -d --pull never
```

### 3.4. Настроить HTTPS на каждом хосте

Получите в корпоративном УЦ сертификат с SAN соответствующего DNS-имени, цепочку и закрытый ключ. Файл `fullchain.pem` должен содержать сертификат сервера и промежуточные сертификаты. Корневой сертификат УЦ, доверенный вашей организацией, установите на сервер, Runner и клиенты. На проектном хосте собственное DNS-имя должно разрешаться в доступный ему адрес.

```bash
cd /opt/nexus
FQDN=nexus.office.example.org       # на проекте nexus.project.example.org
install -d -m 700 /etc/nginx/nexus
install -m 644 /root/pki/fullchain.pem /etc/nginx/nexus/fullchain.pem
install -m 600 /root/pki/privkey.pem /etc/nginx/nexus/privkey.pem
install -m 644 /root/pki/company-root.crt /usr/local/share/ca-certificates/company-root.crt
update-ca-certificates
sed "s/nexus.office.example.org/$FQDN/g" nexus.conf > /etc/nginx/conf.d/nexus.conf
nginx -t && systemctl reload nginx
curl -fsS -o /dev/null -w '%{http_code}\n' "https://$FQDN/service/rest/v1/status"
```

Для публично доверенного сертификата установка собственного CA не нужна. Не отключайте проверку TLS. В шаблоне Nginx задаются `X-Forwarded-Proto`, размер тела 2 ГиБ и тайм-ауты 600 секунд. Если меняете внутренний порт, исправьте и `proxy_pass`. На свежем сервере проверьте, что стандартный виртуальный хост Nginx не открывает ненужный HTTP-доступ. Закройте лишние порты на сетевом экране.

### 3.5. Первый вход

```bash
cd /opt/nexus
docker compose exec -T nexus cat /nexus-data/admin.password
```

Откройте в браузере `https://<имя-сервера>/`, войдите под `admin`, замените временный пароль, ознакомьтесь с EULA и завершите мастер Community Edition уполномоченной учётной записью. Если условия не приняты, операции с пакетами могут вернуть 403. Выключите Anonymous Access. Проверьте разделы **Security → Anonymous Access**, **Repositories**, **System → Tasks**, **Support → Status** или их аналоги в вашей версии. После первого входа файл временного пароля может исчезнуть. На каждом сервере свои пароли.

## 4. Подпись пакетов и создание шести репозиториев

### 4.1. Ключи APT на обеих площадках

Nexus подписывает метаданные APT. Клиент проверяет подпись индекса и затем хеш пакета по индексу. На каждой площадке используйте свои ключи для каждого из трёх каналов. В офисе и на проекте закрытые ключи друг другу не передаются. Ниже пример для обычного режима без FIPS. Для режима FIPS следуйте специальным требованиям Sonatype к ключам и паролям.

На защищённом административном хосте соответствующей площадки запустите в интерактивном терминале. Задайте пароли в окнах GnuPG и сохраните их в менеджере секретов. При необходимости замените домен в UID. Повторите с другим `SITE` на второй площадке.

```bash
umask 077
export GPG_TTY=$(tty)
SITE=office                         # на проекте project
install -d -m 700 /root/apt-keys
for ch in developer testing release; do
  uid="Nexus $SITE $ch <apt-$SITE-$ch@example.org>"
  gpg --quick-generate-key "$uid" rsa3072 sign 2y || break
  fpr=$(gpg --with-colons --list-secret-keys "$uid" | awk -F: '$1=="fpr"{print $10; exit}')
  test -n "$fpr" || break
  echo "$SITE $ch $fpr"
  gpg --armor --output "/root/apt-keys/$ch.asc" --export-secret-keys "$fpr" || break
  gpg --output "/root/apt-keys/$SITE-$ch.gpg" --export "$fpr" || break
done
```

Закрытые `*.asc` в этом каталоге предназначены для импорта в Nexus и защищённой резервной копии. Открытые бинарные `*.gpg` распространяйте клиентам вместе с проверяемыми отпечатками. Заранее поставьте уведомление об истечении ключей. При ротации сначала распространите новый открытый ключ вместе со старым, затем замените закрытый в Nexus, выполните задачу **Apt – Rebuild Apt metadata**, проверьте клиентов и только потом выводите старый ключ.

### 4.2. RPM подписывается в офисе

Для RPM нужна собственная подпись пакета. Используйте существующую доверенную инфраструктуру подписи RPM либо отдельный ключ на защищённом узле подписи. Перед публикацией проверьте имя, Epoch, Version, Release и Architecture. Пример для EL9 с GnuPG и rpm-sign, под отдельной учётной записью подписанта. Создание ключа выполняется один раз.

```bash
# От администратора на хосте подписи
dnf install -y rpm-sign gnupg2
# Далее под учётной записью подписанта
export GPG_TTY=$(tty)
gpg --quick-generate-key 'Company RPM <rpm-sign@example.org>' rsa3072 sign 2y
gpg --list-secret-keys --fingerprint
FPR=ПОЛНЫЙ_ОТПЕЧАТОК_КЛЮЧА
gpg --armor --export "$FPR" > RPM-GPG-KEY-company
rpmsign --define "_gpg_name $FPR" --addsign dist/*.rpm
rpm -qp --qf '%{NAME} %{EPOCH}:%{VERSION}-%{RELEASE}.%{ARCH}\n' dist/*.rpm
```

На доверенной машине проверки после независимой сверки отпечатка импортируйте открытый ключ и убедитесь, что вывод содержит успешную проверку подписи RSA, без NOKEY, NOT OK или BAD.

```bash
gpg --show-keys --fingerprint RPM-GPG-KEY-company
sudo rpmkeys --import RPM-GPG-KEY-company
rpmkeys -Kv dist/*.rpm
```

В автоматической сборке подключите защищённый сервис подписи или используйте уже подписанные пакеты. Интерактивная команда выше нужна для первичной проверки. Не кладите приватный RPM-ключ в репозиторий Git или на принимающую сторону. Формируйте артефакт `dist/` **после** подписания. На проект передаётся неизменённый RPM. Скрипт проверяет подпись доставки и хеши, криптографическую подпись каждого RPM проверяет DNF с `gpgcheck=1`. Если политика требует проверять её и до публикации, сделайте проверку обязательным блокирующим этапом сборки с доверенной базой ключей. При необходимости разделите ключи RPM по каналам.

### 4.3. Создать репозитории через API

После принятия EULA на каждой площадке из каталога сервера выполните один раз, с её адресом и файлами ключей. Самоподписанный корневой УЦ должен быть в системном хранилище. Скрипт использует локальный blob store `default`. Пароли вводятся без отображения. При повторном запуске существующие репозитории пропускаются, их параметры проверьте вручную.

```bash
cd /opt/nexus
FQDN=nexus.office.example.org       # на проекте nexus.project.example.org
python3 create-repos.py "https://$FQDN" bookworm /root/apt-keys
curl -fsS -u admin "https://$FQDN/service/rest/v1/repositories" | python3 -m json.tool
```

Локальная документация API доступна в **Administration → System → API** или по `/service/rest/swagger.json`. Скрипт вызывает `POST /service/rest/v1/repositories/apt/hosted` и `POST /service/rest/v1/repositories/yum/hosted`.

### 4.4. Создать вручную или проверить результат

**Administration → Repository → Repositories → Create repository**. Повторите для всех строк таблицы в разделе 1.

| Поле | APT | YUM |
|---|---|---|
| Recipe | apt (hosted) | yum (hosted) |
| Name | apt-release, apt-testing, apt-developer | yum-release, yum-testing, yum-developer |
| Online | включено | включено |
| Blob store | default | default |
| Deployment policy | Disable redeploy (`ALLOW_ONCE`) | Disable redeploy (`ALLOW_ONCE`) |
| Strict content type validation | включено | включено |
| Distribution | bookworm | не применяется |
| Signing key / Passphrase | весь приватный ASCII-блок соответствующего канала и его пароль | подпись самого RPM выполнена до загрузки |
| Repodata Depth / Layout Policy | не применяется | 0 / Strict |

**Depth 0** нужен для адреса DNF в корне `/repository/yum-release/`. RPM размещаются в подкаталоге `packages/`. Не добавляйте `/packages` к `baseurl`. В APT клиент использует Distribution `bookworm` и компонент `main`. Канал выбирается именем репозитория в URL. Переход между каналами определяется ветками Git. Не объединяйте их в одну группу на рабочих машинах, иначе клиент может установить тестовую сборку.

**Версии неизменяемы.** Меняйте внутреннюю версию при любой пересборке с изменением байтов. Для Debian пример порядка — `1.4.0~dev.101-1` < `1.4.0~rc.1-1` < `1.4.0-1`. Для RPM можно использовать Version 1.4.0 и Release `0.1.dev101.el9`, `0.2.rc1.el9`, `1.el9`. Применяйте каноническое уникальное имя RPM с версией, Release и архитектурой. Переименование файла не меняет версию внутри. Произвольные имена с пробелами и кириллицей в шаблоне запрещены. Не используйте перезапись для исправления релиза.

## 5. Роли и технические учётные записи Nexus

В каждом Nexus откройте **Security → Roles → Create role → Nexus role**. Для каждого канала создайте роль чтения и роль публикации. Привилегии автоматически появятся после создания репозитория. Например, для `testing` роль чтения `read-testing` должна включать четыре привилегии.

```text
nx-repository-view-apt-apt-testing-browse
nx-repository-view-apt-apt-testing-read
nx-repository-view-yum-yum-testing-browse
nx-repository-view-yum-yum-testing-read
```

Роль `write-testing` наследует `read-testing`. Добавьте права POST для APT и PUT для YUM. Для совместимости с проверками добавления в YUM также укажите add.

```text
nx-repository-view-apt-apt-testing-add
nx-repository-view-yum-yum-testing-add
nx-repository-view-yum-yum-testing-edit
```

Повторите с `developer` и `release`. Не используйте `delete`, шаблоны `*`, администрирование или `nx-admin` для CI. Загрузка идёт непосредственно в URL репозитория, графический компонент Upload скрипту не нужен. Если конкретная версия Nexus предъявляет дополнительные требования, проверьте отказ по журналу и выдайте только соответствующую привилегию на один канал.

В **Security → Users → Create local user** создайте активных пользователей со случайными паролями. Для строки ниже `CH` означает каждый из трёх каналов.

| Где | Пользователь | Роль | Где хранится пароль |
|---|---|---|---|
| Офис | ci-CH | write-CH | переменные GitLab для office/CH |
| Офис | export-CH | read-CH | переменные GitLab для project/CH |
| Проект | import-CH | write-CH | только локальный файл окружения systemd |
| Обе площадки | client-CH | read-CH | локальные клиенты своего канала |

Локальные Linux-пользователи `import-CH` и одноимённые аккаунты Nexus независимы. У Linux-пользователей нет интерактивного входа. Для скриптов удобны длинные случайные пароли без пробелов, кавычек, знака доллара и переводов строк, например результат `openssl rand -hex 32`. Храните их в вашем менеджере секретов.

Проверка из офиса, curl запросит пароль. Результат должен быть JSON с массивом `items`, который на пустом репозитории будет пустым. Для проверки ограничений попробуйте известный существующий файл другого канала. Ожидается отказ или скрытие файла.

```bash
curl -fsS -u export-testing 'https://nexus.office.example.org/service/rest/v1/assets?repository=apt-testing'
curl -fsS -u export-testing 'https://nexus.office.example.org/service/rest/v1/assets?repository=yum-testing'
```

### Можно проверить отдельно от GitLab

Выберите тестовые, ранее не опубликованные версии. Не выполняйте это под admin. Примеры показывают точные HTTP-методы, которыми пользуется скрипт. При проверке проекта выполняйте команды **на проекте** с локальным адресом и `import-testing`.

```bash
BASE=https://nexus.office.example.org
curl -fsS -u ci-testing -H 'Content-Type: multipart/form-data' \
  --data-binary '@./demo_1.0-1_amd64.deb' "$BASE/repository/apt-testing/"
curl -fsS -u ci-testing --upload-file ./demo-1.0-1.el9.x86_64.rpm \
  "$BASE/repository/yum-testing/packages/demo-1.0-1.el9.x86_64.rpm"
```

## 6. Передача из офиса по SFTP

### 6.1. Создать отдельные ключи

На доверенной административной машине с OpenSSH 8.8+ создайте **две пары на канал**. Первая открывает только SFTP, вторая подписывает манифест через `ssh-keygen -Y sign`. Подпись нужна, чтобы одной утечки SFTP-ключа было недостаточно для публикации. Это отдельные ключи от подписей APT и RPM. В автоматическом примере ключи без интерактивной парольной фразы, доступ к ним должен быть строго ограничен.

```bash
umask 077
install -d -m 700 /root/nx-deploy-keys
cd /root/nx-deploy-keys
for ch in release testing developer; do
  ssh-keygen -t ed25519 -N '' -C "gitlab-$ch-sftp" -f "$ch.sftp"
  ssh-keygen -t ed25519 -N '' -C "gitlab-$ch-sign" -f "$ch.sign"
done
for key in *.pub; do ssh-keygen -lf "$key"; done
```

На проект разрешённым административным способом передайте **только шесть файлов `*.pub`**. В примере они находятся в `/root/nexus-kit/project/keys/`. Приватные файлы без .pub загрузите в защищённые переменные GitLab, как описано в разделе 7. Сверьте отпечатки перед установкой.

### 6.2. Настроить сервер проекта

Выполняйте на проекте в действующем сеансе администратора с доступной аварийной консолью. Потребуется разрешение на настройку OpenSSH и локальной службы. Если хост уже обслуживает пользователей, проверьте текущие `Match`, `AllowUsers`, `AllowGroups`, PAM и локальные правила.

```bash
KIT=/root/nexus-kit
apt-get update
apt-get install -y openssh-server openssh-client python3 ca-certificates
systemctl enable --now ssh
cd "$KIT/project"
ls -l keys/*.pub
bash setup.sh
```

Установщик предназначен для первого запуска. Он проверит ключи, создаст шесть непривилегированных системных учётных записей, три группы, каталоги, файлы окружения и установит службы. Существующие учётные записи не переиспользуются. При неполном запуске сначала проверьте, что было создано. Не запускайте установку повторно поверх работающего сервера.

| Путь на проекте | Назначение |
|---|---|
| `/srv/nx-drop/testing` | корень chroot, root:root, 0755, не должен быть доступен на запись группе |
| `/srv/nx-drop/testing/in` | загрузка, группа nx-testing, 2770 |
| `/srv/nx-drop/testing/out` | квитанции, группа может только читать, 2750 |
| `/etc/ssh/nexus-keys/nx-testing` | ограниченный открытый ключ SFTP |
| `/etc/nx-import/testing.signers` | доверенный открытый ключ подписи канала |
| `/etc/nx-import/testing.env` | секреты импорта, root:root, 0600 |
| `/opt/nx-import/` | Python-код только для чтения службой |

Для каждого из файлов `/etc/nx-import/{developer,testing,release}.env` укажите локальный URL, своего пользователя, пароль и разрешённый **числовой ID** проекта GitLab. В файле используются обычные строки без `export`. Пример для testing.

```ini
PROJECT_URL=https://nexus.project.example.org
PROJECT_USER=import-testing
PROJECT_PASS=ЗАМЕНИТЕ_СЛУЧАЙНЫМ_ПАРОЛЕМ
SOURCE_PROJECT_ID=123
```

При необходимости добавьте `NEXUS_CA_FILE=/etc/nx-import/company-root.crt` с читаемым PEM-сертификатом УЦ. Не размещайте секреты среди публичных ключей. Проверьте владельцев и права.

```bash
namei -l /srv/nx-drop/testing/in
ls -l /etc/nx-import/
grep -l 'CHANGE_ME' /etc/nx-import/*.env || true
curl -fsS -u import-testing 'https://nexus.project.example.org/service/rest/v1/assets?repository=apt-testing'
```

Проверьте содержимое `sshd-match.conf`. Добавьте блоки ровно один раз **в самый конец** основного файла sshd_config после глобальных директив. Так область действия Match не затронет следующие глобальные директивы. Убедитесь, что все родительские каталоги chroot принадлежат root и запрещают запись остальным.

```bash
cd "$KIT/project"
cp -a /etc/ssh/sshd_config /root/sshd_config.before-nexus
cat sshd-match.conf >> /etc/ssh/sshd_config
/usr/sbin/sshd -t
/usr/sbin/sshd -T -C user=nx-testing,host=runner.example.org,addr=192.0.2.10 \
  | grep -E 'forcecommand|authorizedkeysfile|chrootdirectory|disableforwarding|authenticationmethods'
```

Подставьте фактический адрес Runner. Ожидаются `internal-sftp`, `/srv/nx-drop/testing`, `publickey` и `disableforwarding yes`. При ошибке восстановите сохранённую конфигурацию и исправьте совпадающие правила. Только после успешной проверки выполните перезагрузку конфигурации и проверьте отдельный вход администратора, сохраняя прежний сеанс открытым.

```bash
/usr/sbin/sshd -t && systemctl reload ssh
systemctl daemon-reload
systemctl enable --now nx-import@developer.timer nx-import@testing.timer nx-import@release.timer
systemctl list-timers 'nx-import@*'
systemctl start nx-import@testing.service
journalctl -u nx-import@testing.service -n 40 --no-pager
```

Тип службы `oneshot`. После успешного завершения статус `inactive (dead)` нормален, таймер остаётся активным. Интервал проверок не отправляет новые сборки из офиса. Единственный источник новых отправлений — ручная задача GitLab.

### 6.3. Проверить ключ хоста SSH

На консоли проектного сервера получите отпечаток ключа хоста по доверенному каналу.

```bash
ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
```

На административном узле офиса, имеющем тот же сетевой доступ, получите предлагаемый ключ, **сравните отпечаток** с консолью и только после совпадения добавляйте его в GitLab. Для нестандартного порта задайте его и в `ssh-keyscan -p`, и в `sftp -P`.

```bash
cd /root/nx-deploy-keys
ssh-keyscan -p 22 -t ed25519 drop.project.example.org > known_hosts
ssh-keygen -lf known_hosts
sftp -P 22 -o IdentitiesOnly=yes -o StrictHostKeyChecking=yes \
  -o UserKnownHostsFile="$PWD/known_hosts" -i testing.sftp nx-testing@drop.project.example.org
```

Внутри SFTP выполните `pwd`, `ls /in`, `ls /out`, `bye`. Начальный каталог должен быть `/in`. Доступа к файлам других каналов, командной оболочке и туннелям у ключа нет. Если системная политика блокирует вход системного пользователя, проверьте журнал SSH, PAM и разрешения публичного ключа. Не включайте парольный вход для передачи.

## 7. Подключить существующий GitLab

### 7.1. Подготовить Runner и права запуска

Пример предполагает уже зарегистрированный доверенный Linux Runner в офисе с тегом `nexus-office` и Shell executor. Не допускайте на него сторонние проекты и непроверенный код. Для Docker executor подготовьте свой образ с теми же программами и CA. Доступ к Docker socket серверов Nexus этим заданиям не нужен. Runner должен разрешать DNS офиса и адрес SFTP проекта.

```bash
apt-get update
apt-get install -y python3 openssh-client ca-certificates
python3 --version
ssh -V
# Если используется свой УЦ
install -m 644 /root/pki/company-root.crt /usr/local/share/ca-certificates/company-root.crt
update-ca-certificates
curl -fsS -o /dev/null -w '%{http_code}\n' https://nexus.office.example.org/service/rest/v1/status
```

Используйте Python 3.9+ и OpenSSH 8.8+ с `ssh-keygen -Y`. Библиотеки pip не требуются. К HTTPS скрипт обращается напрямую без внешнего прокси. Сетевой доступ к проектному Nexus с Runner отсутствует по замыслу.

В GitLab выполните следующие настройки.

1. В **Settings → Repository → Branch rules / Protected branches** защитите `release`, `testing`, `developer`. Уберите прямую запись посторонних. Токены защищённых веток доступны исполняемому там коду. Установите обязательное ревью изменений CI и `delivery/`. Если developer доступна всем разработчикам без ревью, вынесите публикацию с ключами в отдельный доверенный проект.
2. В **Settings → CI/CD → Runners** привяжите Runner к доверенному проекту, задайте тег и включите Protected. Проверьте, что соответствующие jobs попадают на него.
3. Если редакция поддерживает **Protected environments**, ограничьте право Deploy для `project/release` утверждёнными операторами, аналогично для остальных каналов. При отсутствии этой функции используйте изолированный проект выпуска с ограниченным составом участников. Ручная кнопка сама по себе не разграничивает права.
4. Ограничьте право вводить дополнительные CI/CD variables при запуске. Не вводите пароли в форму ручного job. Не включайте `CI_DEBUG_TRACE`, `set -x` и вывод окружения в логи.

### 7.2. Переменные

В **Settings → CI/CD → Variables → Add variable** используйте Environment scope. Одинаковые имена с разными областями намеренны. Замените `CH` отдельными значениями `release`, `testing`, `developer`. Например, для `office/testing` выберите `ci-testing`, для `project/testing` выберите `export-testing`. Оба обращаются к офисному Nexus.

| Key | Тип | Environment scope | Значение |
|---|---|---|---|
| OFFICE_URL | Variable | * | https://nexus.office.example.org без /repository |
| OFFICE_USER | Variable | office/CH | ci-CH |
| OFFICE_PASS | Variable | office/CH | пароль ci-CH |
| OFFICE_USER | Variable | project/CH | export-CH |
| OFFICE_PASS | Variable | project/CH | пароль export-CH |
| SFTP_HOST | Variable | project/* | drop.project.example.org без схемы и порта |
| SFTP_PORT | Variable | project/* | 22 |
| SFTP_KNOWN_HOSTS | File | project/* | содержимое проверенного known_hosts |
| SFTP_KEY | File | project/CH | содержимое приватного CH.sftp |
| SIGN_KEY | File | project/CH | содержимое приватного CH.sign |
| WAIT_SECONDS | Variable | project/* | 900 по умолчанию, при необходимости 1800 |
| NEXUS_CA_FILE | File | * | необязательно, доверенный PEM корневого УЦ офиса |

Включите **Protected** для секретов. Отключите раскрытие ссылок на переменные. Пароли сделайте Masked и Hidden, если поддерживается. Для File скопируйте всё содержимое ключа с переводом строки LF в конце, без CRLF. GitLab передаст скрипту путь к временному файлу. Многострочные SSH-ключи могут не соответствовать требованиям Masked. В этом случае используйте защищённые переменные типа File с ограниченными правами, никогда не печатайте их содержимое. Секреты проектного Nexus в GitLab не нужны.

### 7.3. Подключить задания

В корень репозитория поместите `delivery/office.py`, `delivery/nexus.py` и шаблон `gitlab-ci.yml` под именем `ci/nexus.yml`. В имеющемся `.gitlab-ci.yml` добавьте локальный include и две стадии после успешно завершённых тестов. Объедините список с существующим, не создавайте два одноимённых ключа stages или include.

```yaml
include:
  - local: '/ci/nexus.yml'

stages:
  - build
  - test
  - nexus_publish
  - nexus_send
```

Текущая сборка должна сохранять результаты как артефакты. Если имя job другое, измените `dependencies` у `publish_office`. Пример фрагмента внутри существующего `build_packages`, где команды сборки уже создают файлы.

```yaml
  artifacts:
    paths:
      - dist/
    expire_in: 7 days
```

Пример вывода сборки.

```text
dist/
  demo_1.4.0-1_amd64.deb
  demo-1.4.0-1.el9.x86_64.rpm
```

При разных задачах укажите `dependencies: [build_deb, build_rpm]` и сохраняйте уникальные имена. Не помещайте туда лишние отладочные или исходные пакеты, если их не нужно передавать на проект. Скрипт рекурсивно берёт все файлы `.deb` и `.rpm`. Одинаковые имена в разных подкаталогах запрещены. Если GitLab ограничивает размер артефактов, проверьте лимит проекта и обратного прокси.

Рабочий шаблон из комплекта приведён ниже.

```yaml
.nexus_common:
  tags: [nexus-office]
  rules:
    - if: '$CI_COMMIT_REF_PROTECTED == "true" && $CI_COMMIT_BRANCH =~ /^(release|testing|developer)$/'
  resource_group: nexus-$CI_COMMIT_REF_SLUG
  interruptible: false

publish_office:
  extends: .nexus_common
  stage: nexus_publish
  dependencies: [build_packages]
  environment:
    name: office/$CI_COMMIT_BRANCH
    action: prepare
  script:
    - python3 delivery/office.py publish "$CI_COMMIT_BRANCH"
  artifacts:
    paths: [delivery.json]
    expire_in: 180 days

send_project:
  extends: .nexus_common
  stage: nexus_send
  dependencies: [publish_office]
  environment:
    name: project/$CI_COMMIT_BRANCH
  when: manual
  allow_failure: true
  timeout: 1h
  script:
    - python3 delivery/office.py send "$CI_COMMIT_BRANCH"
```

Выполните проверку **CI Lint** на своём GitLab и проверьте граф pipeline. Должны учитываться правила существующих `workflow`, `default`, `before_script`, `needs` и условия создания сборочных заданий. Не подменяйте обычные зависимости на `needs: [build_packages]` без включения обязательных тестов, иначе публикация может стартовать раньше этих тестов.

`resource_group` выполняет задания публикации и отправки одного канала последовательно в пределах проекта GitLab. При недоступной площадке ручное задание не мешает результату сборки. Из-за `allow_failure: true` общий pipeline может остаться успешным при ошибке передачи. Всегда смотрите статус **самого send_project**. Если требуется обязательное подтверждение для завершения pipeline, используйте `allow_failure: false`, тогда он будет ожидать ручного запуска.

## 8. Регламент обновления удалённого репозитория

### Действия оператора при каждом выпуске

1. В GitLab откройте **Build → Pipelines** или **CI/CD → Pipelines**. Отфильтруйте ветку. Выберите строку по ID pipeline и commit, например testing №987. Не запускайте новую сборку для доставки уже проверенной версии.
2. Убедитесь, что тесты и `publish_office` успешны. В артефактах этого задания откройте `delivery.json`, сравните канал, перечень имён, версии и SHA-256 с заявкой на выпуск. Каждый запуск переносит **весь список выбранной сборки**.
3. Откройте `send_project` и нажмите **Play**. Не передавайте дополнительные переменные. Сохраните ID доставки из лога. Результат с `"ok": true` и ожидаемым `count` означает, что все файлы проверены на проекте.
4. В веб-интерфейсе проектного Nexus откройте **Browse → apt-testing / yum-testing** и проверьте версию. Дождитесь обновления метаданных. Для YUM по умолчанию возможна задержка порядка минуты. Убедитесь, что версия видна клиенту из соответствующей сети.
5. Зафиксируйте pipeline, commit, версию, SHA-256, ID доставки и результат проверки. Установка на серверы приложения не выполняется автоматически.

Отправка `testing` не изменит `release` и `developer`. Если нужны несколько пропущенных сборок, выберите их pipeline по очереди. Если новая версия зависит от пакета предыдущего выпуска, сначала доставьте зависимости. Первичное наполнение делается тем же способом. Для старых пакетов без pipeline создайте контролируемую задачу, которая собирает каталог `dist/` из проверенных исходных бинарных файлов, сверяет их хеши и публикует по тому же маршруту.

### Повтор после обрыва

Файл приходит как `/in/<id>.part`, затем одним переименованием становится `/in/<id>.ready`. Импортёр читает только готовые файлы. Готовая квитанция `/out/<id>.json` создаётся с атомарным переименованием. ZIP после обработки удаляется даже при ошибке. Исходные пакеты остаются в офисе. Срок ожидания квитанции по умолчанию 900 секунд после загрузки архива. При тайм-ауте сначала проверьте локальный результат.

```bash
# На проекте от root
CH=testing
ID=ВСТАВЬТЕ_32_СИМВОЛА_ИЗ_ЛОГА
ls -lh /srv/nx-drop/$CH/in/
cat "/srv/nx-drop/$CH/out/$ID.json"
journalctl -u "nx-import@$CH.service" --since '2 hours ago' --no-pager
systemctl list-timers 'nx-import@*'
```

Квитанцию можно получить и с офисного компьютера с разрешённым ключом для этого канала в интерактивном SFTP командой `get /out/ID.json`, заменив ID. Если файл ещё `.ready`, проверьте, что Nexus работает, и однократно запустите `systemctl start nx-import@testing.service`. Если квитанция отрицательная или передача оборвалась на `.part`, устраните причину и повторите **только send_project** через Retry. Новая попытка получит новый ID.

Скрипт сверяет уже имеющийся DEB по SHA-256 и RPM по пути и SHA-256. Идентичные файлы проверяются и пропускаются. Для RPM конфликт пути с другим хешем вызывает ошибку. Для APT расположение определяет Nexus из данных DEB, а перезапись запрещена политикой. При конфликте выпускайте новую внутреннюю версию. Для разных файлов операции не транзакционные. Если импорт третьего пакета упал, первые два могут остаться видимыми. Исправьте причину и повторите доставку. Если требуется одновременное переключение целого набора, необходима отдельная схема подготовки и переключения источников клиентов.

### Как сохранить возможность отправки старой сборки

`delivery.json` хранится 180 дней в примере. Для важных релизов используйте **Keep** у артефактов или установите требуемый срок. Не удаляйте соответствующие байты в офисном Nexus. Срок хранения исходных артефактов сборки `dist/` не ограничивает отправку при наличии манифеста и офисных пакетов. Точное восстановление после потери обоих источников без резервной копии невозможно.

Если политика GitLab **Prevent outdated deployment jobs** блокирует старые pipeline, не отключайте защиту всего проекта ради одной отправки. До внедрения задайте отдельное окружение каждой поставке, например `project/$CI_COMMIT_BRANCH/$CI_PIPELINE_ID`. Одновременно измените области переменных на `project/testing/*`, `project/release/*`, `project/developer/*` и соответствующие правила Protected environments. Проверьте, какие права будут у оператора. Уже созданные pipeline используют старую конфигурацию.

## 9. Подключение клиентов на проекте

В офисе действуйте аналогично с офисным DNS-именем, учётными данными и ключами. Для рабочих машин подключайте только release. Для испытательных машин выбирайте testing, для разработчика developer. По умолчанию менеджер пакетов может выбрать старшую версию из всех доступных источников. Перед установкой проверяйте происхождение и зависимости.

### 9.1. Debian, Ubuntu, Astra Linux с APT

Получите `project-release.gpg` и корневой сертификат проекта по доверенному каналу, сверьте отпечаток. Не используйте `trusted=yes` или отключение проверки TLS. Здесь и далее подставьте имя своего пакета. Для систем со старыми версиями APT проверьте поддержку `signed-by` и `auth.conf.d`.

```bash
install -m 644 /root/pki/company-root.crt /usr/local/share/ca-certificates/company-root.crt
update-ca-certificates
gpg --show-keys --fingerprint /root/project-release.gpg
install -d -m 755 /etc/apt/keyrings
install -m 644 /root/project-release.gpg /etc/apt/keyrings/company-release.gpg
install -d -m 755 /etc/apt/auth.conf.d
install -m 600 /dev/null /etc/apt/auth.conf.d/company-release.conf
editor /etc/apt/auth.conf.d/company-release.conf
```

Содержимое файла учётных данных, доступного только root.

```text
machine nexus.project.example.org/repository/apt-release/
login client-release
password ПАРОЛЬ_ЧТЕНИЯ
```

```bash
echo 'deb [signed-by=/etc/apt/keyrings/company-release.gpg] https://nexus.project.example.org/repository/apt-release/ bookworm main' > /etc/apt/sources.list.d/company-release.list
apt-get update
apt-cache policy demo
apt-cache madison demo
apt-get -s install demo=1.4.0-1
# После проверки
apt-get install demo=1.4.0-1
dpkg-query -W demo
```

Для обновления отдельно установленного пакета используйте `apt-get update` и `apt-get install --only-upgrade demo`, убедившись в подходящей версии. Не добавляйте один и тот же источник с разными ключами несколько раз.

### 9.2. RHEL, Rocky Linux, AlmaLinux с DNF

Передайте открытый ключ подписи RPM из офиса и сверьте его отпечаток. В качестве примера используется DNF 4 в EL9. Настройте доступ к базовым пакетам дистрибутива.

```bash
install -m 644 /root/pki/company-root.crt /etc/pki/ca-trust/source/anchors/company-root.crt
update-ca-trust
gpg --show-keys --fingerprint /root/RPM-GPG-KEY-company
install -m 644 /root/RPM-GPG-KEY-company /etc/pki/rpm-gpg/RPM-GPG-KEY-company
rpmkeys --import /etc/pki/rpm-gpg/RPM-GPG-KEY-company
install -m 600 /dev/null /etc/yum.repos.d/company-release.repo
vi /etc/yum.repos.d/company-release.repo
```

```ini
[company-release]
name=Company Release
baseurl=https://nexus.project.example.org/repository/yum-release/
enabled=1
username=client-release
password=ПАРОЛЬ_ЧТЕНИЯ
sslverify=1
gpgcheck=1
gpgkey=file:///etc/pki/rpm-gpg/RPM-GPG-KEY-company
repo_gpgcheck=0
metadata_expire=60
```

В этой схеме подписаны RPM. Отдельная подпись `repomd.xml` не настроена, поэтому `repo_gpgcheck=0`. Установка проверяет подпись RPM, транспорт защищён TLS. Если политика требует подписи и метаданных YUM, до ввода в эксплуатацию настройте поддерживаемый вашей версией способ их подписания и только после проверки включите `repo_gpgcheck=1`.

```bash
dnf --disablerepo='*' --enablerepo=company-release makecache --refresh
dnf --disablerepo='*' --enablerepo=company-release list --showduplicates demo
dnf install --assumeno demo-1.4.0-1.el9.x86_64
# После проверки источника и списка зависимостей
dnf install demo-1.4.0-1.el9.x86_64
rpm -q demo
```

В дальнейшем `dnf upgrade --refresh demo` обновит установленный пакет с учётом всех включённых источников. Конфигурация с паролем 0600 предназначена для запуска пакетного менеджера от root.

## 10. Приёмка, диагностика и откат

### Контрольный прогон перед release

1. Создайте тестовую сборку в developer с известными DEB и подписанным RPM. Сверьте `sha256sum dist/*.deb dist/*.rpm` с `delivery.json`. Проверьте появление только в офисных `apt-developer` и `yum-developer`.
2. До нажатия Play на проекте версия не должна появиться. Нажмите Play и дождитесь положительной квитанции. Сравните хеши через API и проверьте установку на чистых тестовых машинах.
3. Повторите отправку той же сборки. Ожидается SKIP для совпадающих байтов. Проверьте, что релизный и тестовый каналы не изменились.
4. На тестовой площадке приостановите таймер, отправьте сборку, проверьте наличие .ready. Возобновите таймер, убедитесь в получении квитанции. Проверьте отказ для чужого ID или неправильной подписи на отдельном стенде.
5. Проверьте, что export-пользователь не пишет, клиент не может публиковать пакеты, ключ developer не попадает в другие каталоги, на проекте нельзя открыть соединение в офис. Подтвердите сохранение данных после штатного перезапуска.
6. Повторите с testing, затем с первым разрешённым release. Лишь после подтверждения работоспособности и пробного восстановления подключайте рабочие машины.

### Что проверить при ошибке

| Признак | Диагностика и действие |
|---|---|
| Нет задания GitLab | Проверьте имя ветки, её защиту, workflow, rules, наличие сборки, stage, тег и режим Runner, CI Lint |
| В pipeline предупреждение вместо ошибки | Ручной job необязателен. Откройте лог send_project и квитанцию |
| HTTP 401 или 403 | Сверьте EULA, Anonymous Access, scope переменных, пользователя, browse/read/add и edit для PUT. Проверьте Usage Center |
| HTTP 400 или 409 | Проверьте валидность DEB/RPM и конфликт версии. Не открывайте перезапись. Сверьте имеющийся хеш |
| HTTP 413, 502, 504 | Размер тела Nginx, готовность Nexus, тайм-аут, DNS, логи Nginx и Docker |
| Не появляется версия APT | Сверьте suite с Distribution, main, ключ, часы, подпись, код доступа и результат apt-get update. При необходимости запустите в Tasks восстановление APT metadata |
| Не появляется версия DNF | Подождите генерацию repodata, проверьте Depth 0, путь baseurl и makecache --refresh. Если нужно, запустите Repair – Rebuild Yum repository metadata |
| SSH host key verification failed | Сверьте реальный отпечаток с администратором проекта, затем обновите File переменную. Не используйте StrictHostKeyChecking=no |
| Permission denied (publickey) | Проверьте LF в File, пару ключей, права на /etc/ssh/nexus-keys, Match, AllowUsers и журнал ssh |
| Файл пришёл, квитанции нет | Проверьте расширение .ready, права группы на чтение ZIP (0640), timer, свободное место в /tmp и /srv, доступ к проектному HTTPS |
| Квитанция отрицательная | Смотрите журнал импортёра по ID. Проверяйте SOURCE_PROJECT_ID, ключ signers, канал, сертификат и состояние Nexus. Повторяйте после исправления |
| База не готова | Проверьте docker compose logs db, права 0644 на init-db.sql, владельца базы и pg_trgm. При частично подготовленной БД сохраните данные и восстановите недостающее вручную. init-скрипт не выполняется повторно на заполненном томе |

```bash
cd /opt/nexus
docker compose ps
docker compose logs --tail=120 db nexus
tail -n 60 data/log/nexus.log
journalctl -u ssh -n 80 --no-pager
journalctl -u nx-import@release.service -n 100 --no-pager
df -h /opt /var/lib/docker /srv /tmp
df -i /opt /var/lib/docker /srv /tmp
```

**Ограничения шаблона.** Не более 500 пакетов, имя пакета без пробелов и не-ASCII символов, файл строго меньше 2 ГиБ, ZIP без сжатия до 8 ГиБ, манифест до 1 МиБ. Оставляйте место в TMPDIR Runner и на диске проекта, включая приватный /tmp службы. Серверный тайм-аут службы — 2 часа. Квитанции не подписываются отдельно, их защищают ключ хоста SSH и запрет записи для SFTP-пользователя. Инструмент рассчитан на доверенный хост проекта. Для массовых загрузок потребуется нагрузочный тест. После обновления скриптов переносят их и на проект в /opt/nx-import и повторяют приёмку.

### Как откатываться

Отправка старой версии повторно не меняет порядок версий в индексах. Если более новая уже есть, APT и DNF по умолчанию могут предпочесть её. До отката проверьте резервные копии приложения, миграции БД, совместимость и зависимости. Убедитесь, что старая версия доступна, и сначала посмотрите план на тестовой машине.

```bash
apt-cache policy demo
apt-get -s install demo=1.3.2-1 --allow-downgrades
# После согласования
apt-get install demo=1.3.2-1 --allow-downgrades
# Для EL9
dnf list --showduplicates demo
dnf downgrade --assumeno demo-1.3.2-1.el9.x86_64
# После согласования
dnf downgrade demo-1.3.2-1.el9.x86_64
```

Чтобы следующий автоапдейт не вернул проблемную версию, временно зафиксируйте пакет штатным механизмом управления конфигурацией. Обычно безопаснее выпустить исправление с большей версией. Не удаляйте опубликованные пакеты автоматически при отправке другой сборки.

## 11. Эксплуатация Nexus

### Резервные копии

Для **каждого** сервера запланируйте окно обслуживания. Приостановите публикации и ручную отправку. На проекте остановите таймеры и дождитесь конца уже запущенных обработчиков. Не останавливайте PostgreSQL до снятия дампа. Каталог для копий — отдельное доверенное зашифрованное хранилище, смонтированное только для администратора.

```bash
# Только на проекте
systemctl stop nx-import@{developer,testing,release}.timer
systemctl list-units 'nx-import@*.service' --state=activating,running
# Когда обработчиков нет, на каждом сервере
cd /opt/nexus
bash backup.sh /mnt/secure-backups
docker compose ps
curl -fsS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8081/service/rest/v1/status/writable
# После готовности на проекте
systemctl start nx-import@{developer,testing,release}.timer
```

Скрипт штатно останавливает Nexus, создаёт логический дамп PostgreSQL, проверяет читаемость оглавления, архивирует каталог данных и конфигурацию, пишет контрольные суммы и запускает Nexus при выходе. После старта дайте сервису время. При сбое убедитесь, что он снова работает. Архив содержит секреты. При дополнительных blob store вне `data` также сохраните их в то же окно. Сохраняйте отдельно конфигурацию nginx и TLS, ключи подписи и их пароли, файлы шаблонов, GitLab, настройки SSH и systemd, `/etc/nx-import`, `/etc/ssh/nexus-keys`, `/srv/nx-drop` и журнал поставок. Не восстанавливайте старые .ready автоматически.

### Проверка восстановления на чистом изолированном хосте

Восстанавливайте резервную копию только на чистой машине с теми же версиями и архитектурой. Не подключайте её к рабочим клиентам. Убедитесь в отсутствии старых томов. Предполагаются штатный каталог /opt/nexus, те же образы, исходные учётные данные из архива, порты и рабочий Docker. Не запускайте init.sh. Для примера каталог резервной копии смонтирован в /mnt/restore.

```bash
cd /mnt/restore
sha256sum -c SHA256SUMS
install -d -m 700 /opt/nexus
tar --numeric-owner -xpf files.tar -C /opt/nexus
cd /opt/nexus
docker compose up -d db
docker compose ps
# Дождитесь healthy. Только на пустом тестовом экземпляре.
docker compose exec -T db pg_restore -U nexus --exit-on-error \
  --clean --if-exists -d nexus < /mnt/restore/nexus.dump
docker compose up -d nexus
docker compose logs --tail=80 nexus
```

Если восстановление не прошло, не запускайте Nexus с частично восстановленной БД. Проверьте ошибки, соответствие версий, учетные записи, доступ к ключу и права UID 200. При пробном восстановлении дампа на стенде от имени nexus восстановились 215 таблиц, у расширения pg_trgm сохранился владелец nexus. Сверьте владельца запросом из раздела 3.2. Проверьте несколько пакетов каждого формата по хешам, индексы, вход, ключи и тестовую публикацию. Убедитесь, что восстановление не затронуло оригинал. Задокументируйте время восстановления. Регулярно повторяйте проверку.

### Очистка и обновление ПО

- Храните несколько подтверждённых рабочих выпусков и все обещанные к повторной отправке пакеты. Для testing и developer задайте отдельные сроки только после оценки зависимостей. Сначала просмотр результатов Cleanup Policies, затем выполнение. Планируйте очистку blob store в отдельное окно.
- Периодически просматривайте `find /srv/nx-drop -name '*.part' -mtime +2 -ls`. Удаляйте только подтверждённые заброшенные загрузки вне активной передачи. Квитанции архивируйте по регламенту. Следите за квотами и свободным местом.
- Проверяйте сроки сертификатов и ключей, журнал 4xx/5xx, очередь .ready, Usage Center и ошибки импортёра. Для временного запрета выпуска отключите соответствующий доступ в GitLab, при необходимости ключ SFTP и таймер. Выполнение уже стартовавшей службы проверяйте отдельно.
- Для обновления Nexus изучите release notes и обязательные промежуточные версии. На тестовом восстановлении проверьте новый образ, затем сделайте свежую согласованную копию рабочего экземпляра. В .env установите NEXUS_IMAGE с выбранным тегом и digest, выполните `docker compose pull nexus`, затем `docker compose up -d --no-deps nexus`. В закрытой сети сначала загрузите согласованный образ и используйте `--pull never`. Проверьте статусы, лог миграции и оба формата.
- Не совмещайте обновление Nexus с ротацией ключей и сменой major-версии PostgreSQL. Для major-версии БД требуется отдельная миграция. После миграции схемы простой возврат старого образа может не работать. Для возврата используйте согласованную копию с прежней версией ПО.

## 12. Границы проверки и документация

На локальном стенде запущены Nexus Repository Community Edition 3.99.2 и PostgreSQL 16.16. Проверены готовность чтения и записи, схема PostgreSQL, владелец pg_trgm и создание тестовых APT и YUM через REST API. В rootless-тесте изменены порт, права временных монтирований и лимит nofile под ограничения стенда. Для конфигурации Nginx выполнен nginx -t, для правил SSH — sshd -t и sshd -T, для unit-файлов — systemd-analyze --user verify. На стенде не принимались лицензионные условия. Пробная загрузка DEB в реальный Nexus вернула HTTP 403 до принятия EULA.

Для проверки публикации, передачи и повторной отправки использованы два имитатора HTTPS API Nexus, локальный OpenSSH sftp-server в режиме прямого подключения, тестовый DEB и файл, имитирующий RPM. Проверены подпись манифеста, SHA-256, квитанции, пагинация, совпадающий повтор, конфликт и отказ при неверном ID. Полному циклу на реальном GitLab, SSH с chroot, импорту настоящих подписанных RPM, индексированию, установке клиентами и восстановлению из резервной копии нужна приёмка по разделу 10 в вашей сети. В рабочую инфраструктуру изменений не вносилось.

### Первоисточники

- [Образы Sonatype Nexus Repository](https://github.com/sonatype/docker-nexus3) · [Community Edition и EULA](https://help.sonatype.com/en/ce-onboarding.html)
- [Требования Sonatype](https://help.sonatype.com/en/sonatype-nexus-repository-system-requirements.html) · [Установка с PostgreSQL](https://help.sonatype.com/en/install-nexus-repository-with-a-postgresql-database.html)
- [APT](https://help.sonatype.com/en/apt-repositories.html) · [YUM](https://help.sonatype.com/en/yum-repositories.html) · [Права доступа](https://help.sonatype.com/en/privileges.html)
- [Обратный прокси](https://help.sonatype.com/en/run-behind-a-reverse-proxy.html) · [Status API](https://help.sonatype.com/en/status-api.html) · [Content Replication](https://help.sonatype.com/en/content-replication.html)
- [Шифрование секретов](https://help.sonatype.com/en/re-encryption-in-nexus-repository.html) · [Резервирование PostgreSQL и Nexus](https://help.sonatype.com/en/back-up-and-restore-postgresql-backed-deployments.html)
- [Docker Engine для Debian](https://docs.docker.com/engine/install/debian/) · [Docker Engine для Ubuntu](https://docs.docker.com/engine/install/ubuntu/)
- [Переменные GitLab CI/CD](https://docs.gitlab.com/ci/variables/) · [SSH-ключи в GitLab](https://docs.gitlab.com/ci/jobs/ssh_keys/) · [Ручной запуск и ограничения доступа](https://docs.gitlab.com/ci/jobs/job_control/) · [Синтаксис CI](https://docs.gitlab.com/ci/yaml/)
- [Параметры sshd_config](https://man.openbsd.org/sshd_config) · [Подпись и проверка ssh-keygen](https://man.openbsd.org/ssh-keygen) · [APT auth.conf](https://manpages.debian.org/bookworm/apt/apt_auth.conf.5.en.html)
