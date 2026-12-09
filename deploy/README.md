# Развёртывание на Ubuntu 24.04

На одном сервере Nginx принимает HTTPS, отдаёт собранный Nuxt и проксирует `/api` в Uvicorn на loopback. API и воркер подключаются к PostgreSQL 16. PostgreSQL хранит и каталог, и очередь, и данные закупщиков. Отдельный процесс Node после сборки не требуется.

### 1. Подготовить сервер и выпуск

Укажите A-запись своего домена на сервер. Если публикуете AAAA, настройте также IPv6. Для HTTP-проверки сертификата и работы сайта откройте входящие TCP 80 и 443. Воркеру нужен исходящий HTTPS к источникам. Команды установки рассчитаны на Bash, администратора с sudo и исходники выпуска в текущем каталоге. Для сборки установите uv 0.11.16, Node.js 24.22.3 и npm 11.20.0. Готовый каталог `frontend/.output/public/` можно перенести с машины сборки.

```bash
sudo apt-get update
sudo apt-get install -y postgresql-16 nginx certbot rsync
sudo systemctl enable --now postgresql nginx
sudo useradd --system --user-group --home-dir /nonexistent --shell /usr/sbin/nologin goulash
sudo -u postgres createuser goulash
sudo -u postgres createdb -O goulash goulash
```

Создание пользователя Linux, роли PostgreSQL и пустой базы выполняется один раз. Подключение ниже использует локальную peer-аутентификацию для роли `goulash`. Проверьте её командой `sudo -u goulash psql -d goulash -c 'select current_user'`.

```bash
(cd frontend && npm ci && npm run api:check && npm run generate)
release_dir="/opt/goulash-releases/$(date -u +%Y%m%dT%H%M%SZ)"
sudo install -d /opt/goulash-releases
sudo install -d -m 0755 -o "$(id -un)" "$release_dir" /opt/goulash-python
mkdir -p "$release_dir/backend" "$release_dir/frontend/.output/public"
rsync -a backend/{.python-version,alembic.ini,migrations,pyproject.toml,src,uv.lock} "$release_dir/backend/"
rsync -a --chmod=D755,F644 frontend/.output/public/ "$release_dir/frontend/.output/public/"
rsync -a deploy "$release_dir/"
export UV_PYTHON_INSTALL_DIR=/opt/goulash-python
uv python install 3.12.13
uv sync --project "$release_dir/backend" --python 3.12.13 --locked --no-dev
sudo -u goulash "$release_dir/backend/.venv/bin/python" -c 'import goulash.main'
```

Сборка в постоянном каталоге выпуска сохраняет рабочие абсолютные пути в виртуальном окружении. Для первого запуска создайте ссылки. При обновлении переключайте их в порядке, описанном ниже.

```bash
sudo ln -s "$release_dir" /opt/goulash
sudo ln -s /opt/goulash/frontend/.output/public /var/www/goulash
sudo install -d -m 0750 -o root -g goulash /etc/goulash
sudo install -m 0640 -o root -g goulash /dev/null /etc/goulash/backend.env
sudoedit /etc/goulash/backend.env
```

Впишите в файл строку `GOULASH_DATABASE_URL=postgresql+psycopg:///goulash`. При необходимости добавьте `GOULASH_PRODUCTCENTER_SEEDS="URL1 URL2"` с одним–шестью актуальными региональными пищевыми листингами ProductCenter через пробел. По умолчанию используется свердловский листинг. Для географии пилота точные URL перечислены в поле `listings` [реестра B12](../research/productcenter/evidence.json). Эти настройки читает как воркер, так и служба постановки недельного задания.

### 2. Подготовить схему и профили

При переносе действующей установки сначала восстановите полный дамп в новую пустую БД, укажите её в конфигурации и только затем запустите миграции. Полный дамп содержит профили, сеансы, заказы и комментарии. Храните его вне Git и веб-каталога. [Резервная копия и восстановление](#резервная-копия-обновление-и-возврат-версии)

Для работы оператора можно открыть оболочку от имени сервиса. Файл окружения должен содержать простые присваивания, совместимые с Bash и systemd.

```bash
sudo -u goulash bash
set -a
. /etc/goulash/backend.env
set +a
cd /opt/goulash/backend
.venv/bin/alembic -c alembic.ini upgrade head
.venv/bin/alembic -c alembic.ini current
```

Чтобы установить **137 собранных поставщиков** в новую базу со схемой `0008`, выполните в этой же оболочке следующие команды. Роль подключается к локальному PostgreSQL по Unix-сокету. Замените имя базы, если выбрали другое. Загружайте стартовый архив один раз в пустой каталог. Восстановление идёт в одной транзакции с проверкой внешних ключей.

```bash
pg_restore --data-only --single-transaction --exit-on-error --no-owner --no-acl \
  -d goulash /opt/goulash/deploy/data/catalog-0008.dump
psql -d goulash -c "SELECT (SELECT count(*) FROM companies) AS suppliers,
  (SELECT count(*) FROM offers) AS offers,
  count(DISTINCT company_id) AS with_direct_contact FROM contacts WHERE kind IN ('phone','email')"
```

Контрольный результат — `137 | 138 | 135`. SHA-256 файла — `4a4e8614ba5ceb6e1426ca9954d9d5f34b31b90e84b486a9711a1cfc19dea83c`. Состав архива можно проверить через `pg_restore --list`. Этот шаг пропускают при переносе полной БД или обновлении уже работающего сервиса.

На новой базе заведите профили или задайте им новые пароли при передаче стенда. Имена для входа — `anna` и `boris`. В этой же оболочке:

```bash
read -rsp 'Пароль anna: ' GOULASH_DEMO_ANNA_PASSWORD; echo
read -rsp 'Пароль boris: ' GOULASH_DEMO_BORIS_PASSWORD; echo
export GOULASH_DEMO_ANNA_PASSWORD GOULASH_DEMO_BORIS_PASSWORD
.venv/bin/python -m goulash.management.demo_buyers
unset GOULASH_DEMO_ANNA_PASSWORD GOULASH_DEMO_BORIS_PASSWORD
```

Передайте пароли проверяющим закрытым каналом. Обычное обновление приложения сохраняет аккаунты. При намеренной смене пароля команда отзывает старые сеансы этого профиля. Если выбран самостоятельный сбор без стартового пакета, выполните `.venv/bin/python -m goulash.management.import_catalog` и проверьте результат по каждому источнику. Выйдите из оболочки командой `exit`.

Для независимого сбора из сети можно начать с пустого каталога после миграций и выполнить импорт пилота и недельный сбор. Пилот читает четыре страницы трёх поставщиков. Объём последующего наполнения зависит от доступных страниц, правил площадок и дедупликации. Результат каждого прогона содержит реальные количества и ошибки. Исследовательские скрипты в `research/catalog-expansion/` рассчитаны на именованную локальную preview-базу.

### 3. Запустить API, воркер и недельный таймер

```bash
sudo install -m 0644 /opt/goulash/deploy/systemd/goulash-* /etc/systemd/system/
sudo systemd-analyze verify /etc/systemd/system/goulash-*.service /etc/systemd/system/goulash-weekly.timer
sudo systemctl daemon-reload
sudo systemctl enable --now goulash-api goulash-worker goulash-weekly.timer
curl -fsS http://127.0.0.1:8000/api/ready
systemctl list-timers goulash-weekly.timer
```

Ожидаемый ответ готовности — `{"status":"ready"}`. Таймер запускает сбор в понедельник в 04:00 по Екатеринбургу. Чтобы запустить его сейчас, выполните `sudo systemctl start goulash-weekly.service`. Итог и ошибки источников видны в `sudo journalctl -u goulash-weekly.service -n 50`. Запуски одной календарной недели используют один идентификатор. Порядок намеренного повторного прохода и ограничения очереди описаны в [руководстве воркера](../backend/README.md#воркер-недельный-сбор-и-копия-базы).

### 4. Подключить HTTPS

Задайте свой домен вместо примера. На первом этапе включается HTTP-конфигурация с каталогом для ACME. После выпуска сертификата включается HTTPS. Подстановки меняют только имя хоста в шаблонах.

```bash
domain=catalog.example.org
sudo install -d -m 0755 /var/www/goulash-acme
sed "s/catalog\.example\.org/$domain/g" /opt/goulash/deploy/nginx/goulash-http.conf |
  sudo tee /etc/nginx/sites-available/goulash-http.conf >/dev/null
sudo ln -s /etc/nginx/sites-available/goulash-http.conf /etc/nginx/sites-enabled/goulash-http.conf
sudo nginx -t && sudo systemctl reload nginx
sudo certbot certonly --webroot -w /var/www/goulash-acme -d "$domain"
sed "s/catalog\.example\.org/$domain/g" /opt/goulash/deploy/nginx/goulash-https.conf |
  sudo tee /etc/nginx/sites-available/goulash-https.conf >/dev/null
sudo ln -s /etc/nginx/sites-available/goulash-https.conf /etc/nginx/sites-enabled/goulash-https.conf
sudo nginx -t && sudo systemctl reload nginx
printf '%s\n' '#!/bin/sh' 'systemctl reload nginx' |
  sudo tee /etc/letsencrypt/renewal-hooks/deploy/goulash-reload-nginx >/dev/null
sudo chmod 0755 /etc/letsencrypt/renewal-hooks/deploy/goulash-reload-nginx
sudo systemctl enable --now certbot.timer
sudo certbot renew --dry-run
```

### 5. Принять выпуск

```bash
curl -fsS "https://$domain/api/health"
curl -fsS "https://$domain/api/ready"
curl -fsS "https://$domain/api/categories"
curl -s -o /dev/null -w '%{http_code}\n' "https://$domain/api/missing"
curl -s -o /dev/null -w '%{http_code}\n' "https://$domain/_nuxt/missing.js"
```

Первые три запроса должны вернуть 200 и JSON, последние два — 404. Откройте главную и прямую ссылку на карточку, обновите страницу, войдите под выданным профилем, добавьте предложение в подборку и проверьте его после перезагрузки. В сформированном заказе сверьте название склада, маршрут и контакты. Swagger доступен по пути `/api/docs`.

| Симптом | Что проверить |
| --- | --- |
| 502 на запросах API | Статус `goulash-api`, журнал `journalctl -u goulash-api -n 60`, доступность `127.0.0.1:8000`. |
| `/api/health` отвечает, а `/api/ready` возвращает 503 | Доступ роли к БД из `backend.env` и вывод `alembic current`. В этом выпуске ожидается ревизия `0008`. |
| Каталог пуст | Проверьте выбранную БД, результат импорта и фильтры. На новом сервере после миграций загрузите стартовый пакет по шагу 2. |
| После входа не сохраняется подборка | Открывайте UI и API с одного HTTPS-домена. Проверьте cookie сеанса и заголовки прокси. API возвращает причину отказа, при ограничении частоты — `Retry-After`. |
| «Обновить» остаётся в очереди | Проверьте `goulash-worker`, общий для служб адрес БД и доступ к площадке. При 429 задание может ожидать паузу, указанную источником. |

## Резервная копия, обновление и возврат версии

Сохраните путь текущего выпуска (`readlink -f /opt/goulash`), конфигурацию служб и закрытую копию базы. Команды ниже выполняются администратором на сервере. Для восстановления выберите новое свободное имя, чтобы сохранить исходную БД.

```bash
backup_dir="$HOME/goulash-backups"
install -d -m 0700 "$backup_dir"
umask 077
backup="$backup_dir/goulash-$(date -u +%Y%m%dT%H%M%SZ).dump"
sudo -u goulash pg_dump -Fc -d goulash > "$backup"
sudo -u postgres createdb -O goulash goulash_restore_check
sudo -u goulash pg_restore --exit-on-error --single-transaction --no-owner --no-acl \
  -d goulash_restore_check < "$backup"
sudo -u goulash psql -d goulash_restore_check -c 'TABLE alembic_version'
```

Для копии с действующего стенда запускайте `pg_dump` с адресом его PostgreSQL и именем фактической базы-источника. На целевом сервере восстановите файл по этому же порядку и укажите выбранное имя базы в `backend.env`. Перед переключением сверьте число проверенных компаний, несколько UUID предложений, прямые контакты, принадлежность подборок и историю заказов. В рабочей базе резервные копии делайте по графику оператора и периодически проверяйте восстановление.

Для обновления подготовьте новый каталог выпуска по шагу 1. В согласованное окно остановите таймер, активный недельный запуск, воркер и API, дождитесь их остановки и сделайте финальную копию. Примените миграции из **нового** выпуска к выбранной БД. На Ubuntu переключите ссылку через `sudo ln -s "$release_dir" /opt/goulash.next && sudo mv -Tf /opt/goulash.next /opt/goulash`. Установите актуальные юниты, выполните `daemon-reload`, запустите API, воркер и таймер и повторите шаг 5. При изменении конфигурации Nginx повторите подстановку своего домена, проверку и reload. Профили и исходный каталог при обновлении повторно создавать не требуется. Сохранённые сметы и согласования остаются доступными. При пересчёте старого черновика для именованного склада ответы, записанные прежней версией без привязки к складу, потребуют повторного подтверждения.

Если предыдущий код требует прежнюю схему, восстановите предрелизный дамп в другую БД, проверьте её со старым выпуском и переключите ссылку и `GOULASH_DATABASE_URL` после остановки записывающих служб. Учтите записи, поступившие после копии, до возврата трафика. Сохраните обе базы до сверки данных.
