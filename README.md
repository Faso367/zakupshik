# Креды для входа в аккаунт
anna
0_PtvNR_fx1Q7H6rwi_7C69bjqZkJuVs

boris
Fkygeo3zklYpd5_UfD-J3dxnw_QLf-t-

# Каталог поставщиков для закупщика

Закупщик выбирает товар, город и объём, сравнивает предложения по складам и открывает телефон, почту или источник. Для закупки нескольких товаров есть заказы со сметой, согласованием, приёмкой и историей. Поиск читает PostgreSQL. Проверку внешних страниц выполняет отдельный воркер.

## Локальный запуск с учебными данными

Нужны Git, uv (в CI используется 0.11.16), Python 3.12, Node.js 24.22.3, npm 11.20.0 и PostgreSQL 16 с программами `initdb`, `pg_ctl`, `createdb` и `pg_config`. Выполняйте команды из корня проекта обычным пользователем. На Ubuntu добавьте `/usr/lib/postgresql/16/bin` в PATH. На macOS можно задать `GOULASH_E2E_PG_CONFIG` путём к `pg_config` версии 16.

```bash
(cd frontend && npm ci && npm run generate)
uv sync --locked --project e2e
read -rsp 'Пароль для anna (12–256 символов): ' GOULASH_DEMO_ANNA_PASSWORD; echo
read -rsp 'Другой пароль для boris: ' GOULASH_DEMO_BORIS_PASSWORD; echo
export GOULASH_DEMO_ANNA_PASSWORD GOULASH_DEMO_BORIS_PASSWORD
uv run --locked --project e2e python -m e2e.stand --port 8080
```

Откройте [локальный каталог](http://127.0.0.1:8080/). Выберите «Мука», «Екатеринбург», 500 кг. В выдаче появятся А и Б. У А откройте условия Восточного склада, проверьте партию и контакт. Войдите под `anna`, сохраните предложение в подборку и измените статус переговоров. У `boris` своя подборка и свои статусы. Для заказа откройте «Заказы», добавьте позиции и рассчитайте смету. Пример для проверки каждого экрана есть в [эталоне закупки](e2e/reference.md).

Этот стенд создаёт временную БД с учебными А, Б и В. Остановка через Ctrl+C удаляет её вместе с изменениями. Для постоянного каталога используйте порядок развёртывания ниже. [Подробнее о стенде и Chromium](frontend/README.md)

## Что входит в решение

| Потребность | Как проверить |
| --- | --- |
| Найти поставщика | На главной выберите категорию, территорию и при необходимости объём. Смена поля обновляет выдачу. Карточка относится к конкретному товару и складу. |
| Сравнить условия | Фильтры учитывают минимальную партию, цену, документы, доставку и самовывоз, регион работы и комментарии. Когда источник не подтверждает условие, интерфейс предлагает уточнить его. |
| Связаться и проверить данные | Телефон и почта видны уже в строке. В полной карточке есть другие контакты, подробности доставки, источник и дата. При отсутствии прямого контакта доступна ссылка, если она известна. |
| Вести работу по поставщику | Комментарии общедоступны. Подборки, сравнение выбранных предложений и статусы переговоров привязаны к закупщику. Новые категории и ручные кандидаты показывают автора. |
| Обновить сведения | «Обновить» в карточке ставит проверку источника в очередь. Недельный запуск проверяет известных поставщиков и ищет новых. Ошибки источников попадают в итог прогона. |

### Что сделано дополнительно к исходному заданию

В PDF требовались поиск по категории и территории, основная информация о компании и способ связи. Все шесть предложенных там расширений реализованы, включая документы, условия доставки и заметки. Дальнейшие дополнения согласованы отдельно. [Исходное задание и решения владельца](assignment.md)

- **Заказы на несколько товаров.** Черновик хранит позиции, объёмы и адрес. Расчёт разбивает закупку на отгрузки, учитывает фасовку, ограничения и тарифы. По неполной смете видно, что уточнить у поставщика. Ответ сохраняется в контексте заказа, товара, склада и отгрузки.
- **Согласование и приёмка.** Закупщик фиксирует вариант, вносит фактические количества и стоимость при приёмке, открывает историю и может повторить закупку. Согласованные условия сохраняются снимком.
- **Совместная работа.** Два профиля с отдельными заказами и подборками, ручное добавление кандидатов и категорий, личные статусы переговоров и публичные комментарии.
- **Проверяемое наполнение.** Реестры источников и наблюдений, контроль дублей, происхождение условий и прямых контактов, повторный сбор с учётом ограничений площадок.
- **Эксплуатация и проверка.** Очередь в PostgreSQL, CLI и недельный таймер, контракт OpenAPI с генерируемым TypeScript-клиентом, автоматические сценарии Chromium и конфигурация HTTPS.

## Данные для первого запуска

В [стартовом пакете для сервера](deploy/data/catalog-0008.dump) **137 проверенных поставщиков**, 138 предложений и 37 категорий из открытых источников. У **135 компаний** есть телефон или email. Данные зафиксированы 8 декабря 2026 года. В архив входят только 13 таблиц каталога с источниками. Тестовый кандидат и личные данные закупщиков в поставку не входят. Число строк выдачи зависит от товара, склада, территории и фильтров. Сборка приложения содержит код и материалы проверки. Состояние каталога хранится в БД. [Происхождение первых 118 компаний](research/productcenter/report.md) · [Дополнительная выборка](research/catalog-expansion/report.html) · [Сводка по контактам](hotbooks/frontend.md)

Для нового сервера используйте стартовый пакет после миграций по шагу 2. Для переноса действующей установки вместе с пользователями и заказами восстановите её **полный резервный дамп в новую пустую БД до первой миграции**. Далее укажите её в конфигурации, примените миграции и проверьте выдачу. Полный дамп включает профили, сеансы, заказы и комментарии. Используйте данные, предназначенные для этого контура, и храните файл вне Git и web-каталога. Исследовательские скрипты в `research/catalog-expansion/` рассчитаны на именованную локальную preview-базу.

В двух дополнительных подборках условия и контакты собраны вручную по открытым страницам. Для этих источников в поставке установлен режим `disabled`. Автоматическое обновление карточек доступно для источников с подключённым адаптером.

Для независимого сбора из сети можно начать с пустого каталога после миграций и выполнить импорт пилота и недельный сбор. Пилот читает четыре страницы трёх поставщиков. Объём последующего наполнения зависит от доступных страниц, правил площадок и дедупликации. Результат каждого прогона содержит реальные количества и ошибки.

## Развёртывание на Ubuntu 24.04

На одном сервере Nginx принимает HTTPS, отдаёт собранный Nuxt и проксирует `/api` в Uvicorn на loopback. API и воркер подключаются к PostgreSQL 16. PostgreSQL хранит и каталог, и очередь, и данные закупщиков. Отдельный процесс Node после сборки не требуется.

### 1. Подготовить сервер и выпуск

Укажите A-запись своего домена на сервер. Если публикуете AAAA, настройте также IPv6. Для HTTP-проверки сертификата и работы сайта откройте входящие TCP 80 и 443. Воркеру нужен исходящий HTTPS к источникам. Команды установки рассчитаны на Bash, администратора с sudo и исходники выпуска в текущем каталоге. Установите uv, Node и npm указанных выше версий в окружение сборки. Готовый каталог `frontend/.output/public/` можно перенести с машины сборки.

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

Впишите в файл строку `GOULASH_DATABASE_URL=postgresql+psycopg:///goulash`. При необходимости добавьте `GOULASH_PRODUCTCENTER_SEEDS="URL1 URL2"` с одним–шестью актуальными региональными пищевыми листингами ProductCenter через пробел. По умолчанию используется свердловский листинг. Для географии пилота точные URL перечислены в поле `listings` [реестра B12](research/productcenter/evidence.json). Эти настройки читает как воркер, так и служба постановки недельного задания.

### 2. Подготовить схему и профили

При переносе данных сначала выполните восстановление из раздела ниже. Для работы оператора можно открыть оболочку от имени сервиса. Файл окружения должен содержать простые присваивания, совместимые с Bash и systemd.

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

### 3. Запустить API, воркер и недельный таймер

```bash
sudo install -m 0644 /opt/goulash/deploy/systemd/goulash-* /etc/systemd/system/
sudo systemd-analyze verify /etc/systemd/system/goulash-*.service /etc/systemd/system/goulash-weekly.timer
sudo systemctl daemon-reload
sudo systemctl enable --now goulash-api goulash-worker goulash-weekly.timer
curl -fsS http://127.0.0.1:8000/api/ready
systemctl list-timers goulash-weekly.timer
```

Ожидаемый ответ готовности — `{"status":"ready"}`. Таймер запускает сбор в понедельник в 04:00 по Екатеринбургу. Чтобы запустить его сейчас, выполните `sudo systemctl start goulash-weekly.service`. Итог и ошибки источников видны в `sudo journalctl -u goulash-weekly.service -n 50`. Запуски одной календарной недели используют один идентификатор. Порядок намеренного повторного прохода и ограничения очереди описаны в [руководстве воркера](backend/README.md#воркер-недельный-сбор-и-копия-базы).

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

## Проверки и навигация по проекту

Команды выполняются из корня. Для backend-тестов нужна отдельная БД `goulash_test` и роль с правом создавать в ней схемы. Для Chromium соберите клиент и задайте два разных пароля, как в локальном запуске.

```bash
export GOULASH_TEST_DATABASE_URL='postgresql+psycopg:///goulash_test'
uv sync --project backend --locked
uv run --project backend --locked pytest -q backend/tests
uv run --project backend --locked python -m goulash.openapi --check
uv run --project backend --locked python contracts/examples/verify.py openapi --schema contracts/openapi.json
(cd frontend && npm ci && npm run api:check && npm run typecheck && npm run test:unit && npm run generate)
uv sync --locked --project e2e
uv run --locked --project e2e python -m playwright install chromium
uv run --locked --project e2e python -m pytest -q e2e --browser chromium
```

| Материал | Где находится |
| --- | --- |
| API, миграции, контракты и запросы | [Backend](backend/README.md) · [OpenAPI](contracts/openapi.json) · [Примеры HTTP](contracts/examples/README.md) |
| Интерфейс, сборка и демонстрационные данные | [Frontend](frontend/README.md) · [Эталон А/Б](e2e/reference.md) |
| Исходные требования и принятые решения | [Задание](assignment.md) · [Архитектура](architecture.md) · [Дизайн](design.md) · [Ограничения пилота](tech-debt.md) |
| Этапы работ | [Планы](plans/) · [Память проекта](index.md) · [Метрики](metrics.md) |
| Сбор из открытых источников | [Пилот по муке](research/sources.md) · [ProductCenter](research/productcenter/report.md) · [Порядок сбора поставщиков](.agents/skills/find-suppliers/SKILL.md) |
| Ревью и установка | [Ревью от 8 декабря](research/repo-review-2026-12-08.md) · [systemd](deploy/systemd/) · [Nginx](deploy/nginx/) |
