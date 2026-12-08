# Запуск серверной части каталога

Нужны `uv`, Python 3.12 и PostgreSQL 16. Команды ниже выполняются из корня репозитория. `uv` использует версию Python из `backend/.python-version` и создаёт `backend/.venv`.

```sh
uv sync --project backend --locked
```

Создайте две базы в локальном PostgreSQL. Пример использует Unix-сокет PostgreSQL и текущую локальную роль с правом создавать базы.

```sh
createdb goulash_dev
createdb goulash_test
export GOULASH_DATABASE_URL='postgresql+psycopg:///goulash_dev'
export GOULASH_TEST_DATABASE_URL='postgresql+psycopg:///goulash_test'
uv run --project backend --locked alembic -c backend/alembic.ini upgrade head
uv run --project backend --locked uvicorn goulash.main:create_app --factory --host 127.0.0.1 --port 8000
```

Для TCP-подключения передайте свои реквизиты в URL формата `postgresql+psycopg://USER:PASSWORD@HOST:PORT/DATABASE`. Специальные символы в логине и пароле кодируются как компоненты URL. Передавайте строки подключения через окружение. Имена переменных перечислены в [примере окружения](.env.example). Для тестов используйте отдельную роль с правом создавать схемы в выделенной тестовой БД.

| Адрес | Результат |
| --- | --- |
| `http://127.0.0.1:8000/api/health` | `200`, процесс принимает запросы. |
| `http://127.0.0.1:8000/api/ready` | `200`, когда доступный PostgreSQL сообщает ожидаемую ревизию Alembic этого выпуска. При недоступной базе, отсутствующих миграциях или несовпадающей ревизии возвращается `503`. |
| `http://127.0.0.1:8000/api/docs` | Swagger UI собранного API. |
| `http://127.0.0.1:8000/api/openapi.json` | Схема фактически подключённых роутеров. |

При добавлении миграции обновите ожидаемую ревизию `SCHEMA_REVISION` в [фабрике приложения](src/goulash/main.py). Тест готовности поднимает базу до текущей вершины Alembic и обращается к `/api/ready`.

## Точки стыка

- HTTP-обработчик получает синхронный SQLAlchemy 2 `Session` через `db: Annotated[Session, Depends(get_db)]` из `goulash.api.dependencies`. Сеанс закрывается после запроса и откатывает незавершённую транзакцию. Записывающая операция отвечает за `commit()` в своей транзакционной границе.
- `goulash.main.create_app()` явно подключает шесть роутеров `goulash.api.routers.{catalog,session,selection,community,refresh,purchase}`. Каждый модуль экспортирует `router: APIRouter` с путями относительно `/api`. Фабрика добавляет общий префикс.
- ORM-модели наследуют `goulash.infrastructure.postgres.base.Base`. Alembic регистрирует метаданные каталога, сеансов и задач в `migrations/env.py`. Autogenerate сравнивает зарегистрированные таблицы. Для SQL-таблиц без метаданных и удаления таблиц пишите явные операции. Ревизии в `migrations/versions/` образуют одну цепочку. Используйте имена таблиц без указания `public`, чтобы ревизии работали в изолированных тестовых схемах.
- Фоновый процесс может использовать `Settings.from_env()`, `create_db_engine(settings.database_url)` и `create_session_factory(engine)` из `goulash.bootstrap`. Новый сеанс создаётся для каждой операции. Владелец переданного в `create_app(engine=...)` движка освобождает его сам.

## Контракт для Nuxt

Браузер обращается к API того же домена по путям `/api/…`. Источник типов — `contracts/openapi.json`. Ошибка содержит `error.code`, `error.message` и, при наличии ошибок полей, `error.fields[]` с `field` и `code`. Для ветвления используйте HTTP-статус и `error.code`. Успешная пустая выдача приходит с HTTP 200 и пустым `items`. Ошибка чтения приходит с HTTP 503. API возвращает `Cache-Control: no-store`.

Сначала получите токен из `GET /api/session`. Браузер сохраняет cookie сеанса. Для входа и защищённых записей передавайте `X-CSRF-Token`. Вход и выход возвращают новый токен. Примеры запросов и ответов находятся в `contracts/examples/`.

Для входа действует общее для процессов API пятиминутное окно. На одну учётную запись допускается 5 попыток, на адрес клиента — 12. При превышении лимита сервер возвращает 429 и `Retry-After` до следующей попытки. За обратным прокси Uvicorn должен принимать сведения об адресе клиента только от доверенного прокси. PostgreSQL хранит счётчики с ограниченным сроком действия и ключи, вычисленные HMAC.

## Демо-профили и исходные данные

После миграций передайте через окружение два разных пароля длиной от 12 до 256 символов в `GOULASH_DEMO_ANNA_PASSWORD` и `GOULASH_DEMO_BORIS_PASSWORD`. Имена для входа — `anna` и `boris`. Повтор с тем же паролем сохраняет профиль и выбор. При смене пароля прежние сеансы этого профиля отзываются.

```sh
uv run --project backend --locked python -m goulash.management.demo_buyers
uv run --project backend --locked python -m goulash.management.import_catalog
```

Импорт читает четыре открытые страницы трёх поставщиков. Для контрольной закупки получите UUID муки в `GET /api/categories?q=пшеничная мука`, код города в `GET /api/territories` и передайте их в `GET /api/suppliers` вместе с `quantity=500&quantity_unit=kg`. В карточке поставщика сравните минимум, зону и ссылку на источник. Фиксированные ID двух товаров и двух складов для клиентских тестов лежат в [примерах контракта](../contracts/examples/README.md).

## Воркер, недельный сбор и копия базы

В первом терминале запустите воркер, во втором поставьте недельный сбор в очередь. Передайте обоим процессам настройки одной базы. Для повторения географии пилота в `GOULASH_PRODUCTCENTER_SEEDS` передайте через пробел URL из поля `listings` [реестра B12](../research/productcenter/evidence.json). Например, из корня проекта:

```sh
export GOULASH_PRODUCTCENTER_SEEDS="$(python3 -c 'import json; print(" ".join(json.load(open("research/productcenter/evidence.json"))["listings"]))')"
uv run --project backend --locked python -m goulash.worker serve
```

```sh
uv run --project backend --locked python -m goulash.worker weekly --wait
```

CLI печатает ID, даты, число проверенных, изменившихся и новых компаний, объединения и ошибки источников. Повтор команды в той же календарной неделе возвращает тот же прогон. `--new-run` запускает отдельный проход при намеренной повторной проверке. Для ручной проверки одной карточки отправьте `POST /api/suppliers/{id}/refresh` с cookie и CSRF. Прочитайте состояние по адресу из заголовка `Location`. Пока задание выполняется, повтор возвращает его ID. В течение минуты после окончания API возвращает 429, ссылку на результат и `Retry-After` в секундах. Один инициатор может поставить 4 новых задания за 10 минут. Одновременно в ручной очереди допускается 16 незавершённых заданий. Повторное получение активного задания сохраняет бюджет. Ответы `refresh_initiator_limited` и `refresh_queue_full` содержат `Retry-After`. Заголовок `Location` есть при наличии задания.

На Linux [юниты systemd](../deploy/systemd/) ожидают приложение в `/opt/goulash/backend`, системного пользователя `goulash` и окружение в `/etc/goulash/backend.env`. Порядок установки API, воркера, таймера и HTTPS приведён в [README проекта](../README.md#развёртывание-на-ubuntu-2404). Таймер запускается в понедельник в 04:00 по Екатеринбургу. Журнал доступен через `journalctl -u goulash-weekly.service`. [Результаты наполнения](../research/productcenter/report.md)

Резервная копия содержит в том числе закрытые данные профилей. Для локальной проверки восстановления выберите новое свободное имя базы на своём экземпляре PostgreSQL. Задайте `BACKUP_DIR` как абсолютный путь к существующему закрытому каталогу. Следующие команды используют стандартные настройки подключения `PGHOST`, `PGPORT`, `PGUSER` PostgreSQL. Сохраните копию в закрытом каталоге вне репозитория.

```sh
umask 077
pg_dump --format=custom --file="$BACKUP_DIR/goulash.dump" goulash_dev
createdb goulash_restore_check
pg_restore --exit-on-error --no-owner --no-acl --dbname=goulash_restore_check "$BACKUP_DIR/goulash.dump"
```

Сверьте ревизию Alembic, ID предложений, позиции подборок, статусы, публичные комментарии и авторство ручных записей с исходной базой. Для проверки чтения запустите отдельный экземпляр API с `GOULASH_DATABASE_URL` восстановленной базы.

## Тесты и OpenAPI

```sh
uv run --project backend --locked pytest -ra backend/tests/unit
uv run --project backend --locked pytest -ra backend/tests/api backend/tests/integration
uv run --project backend --locked python -m goulash.openapi
uv run --project backend --locked python -m goulash.openapi --check
uv run --project backend --locked python contracts/examples/verify.py openapi --schema contracts/openapi.json
```

| Фикстура | Интерфейс |
| --- | --- |
| `app` | Экземпляр `FastAPI` для текущего теста. Используйте для подмены зависимостей или запуска нескольких независимых клиентов. |
| `client` | Синхронный `TestClient` с выполнением жизненного цикла приложения. Cookie хранятся в экземпляре клиента. |
| `db` | Независимый синхронный `Session` в той же тестовой схеме. Выполните `db.commit()`, чтобы данные стали видны HTTP-запросам. |
| `test_engine` | Движок изолированной схемы для дополнительных соединений и сеансов. |

Фикстуры PostgreSQL требуют явный `GOULASH_TEST_DATABASE_URL` и имя `goulash_test` или `goulash_<name>_test`. Имя должно отличаться от базы в `GOULASH_DATABASE_URL`. Для каждого теста создаётся случайная схема с собственными миграциями, а после теста удаляется эта схема. В тесте закрывайте самостоятельно открытые сеансы и подключения до выхода из него.

Экспорт собирает приложение без соединения с БД и сохраняет `contracts/openapi.json`. Обновляйте файл после изменения маршрутов или схем ответов. CI устанавливает зависимости по lock-файлу, запускает набор с отдельным контейнером PostgreSQL и проверяет актуальность экспорта.
