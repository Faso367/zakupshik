# Сборка Nuxt и стенд Goulash.tech

Используйте Node **24.22.3** из `.node-version`. Установите npm **11.20.0** командой `npm install --global npm@11.20.0` в выбранном окружении Node. Из корня репозитория:

```sh
cd frontend
npm ci
npm run api:check
npm run typecheck
npm run test:unit
npm run generate
cd ..
```

Команда `npm run api:generate` обновляет `app/api/generated/schema.d.ts` из `contracts/openapi.json`. `api:check` сравнивает результат с файлом на диске и работает в чистой копии без истории Git. Статическая сборка с `ssr: false` находится в `.output/public/`.

## Единый адрес для UI и API

Потребуются Python **3.12.13** из `e2e/.python-version`, `uv` и двоичные файлы **PostgreSQL 16**. Стенд использует `pg_config --bindir`. Если в PATH другая версия, задайте `GOULASH_E2E_PG_CONFIG` абсолютным путём к `pg_config` из PostgreSQL 16. На Ubuntu 24.04 установите `postgresql-16` и добавьте `/usr/lib/postgresql/16/bin` в PATH.

Команды из корня:

```sh
uv sync --locked --project e2e
export GOULASH_DEMO_ANNA_PASSWORD="$(openssl rand -hex 16)"
export GOULASH_DEMO_BORIS_PASSWORD="$(openssl rand -hex 16)"
uv run --locked --project e2e python -m e2e.stand --port 8080
```

Откройте `http://127.0.0.1:8080/`. При запуске без `--port` стенд выбирает свободный порт и печатает адрес. Остановка через `Ctrl+C` или SIGTERM закрывает HTTP-серверы и удаляет временный PostgreSQL. У каждого запуска свои каталог БД и Unix-сокет. На одном origin доступны `/api/ready`, `/api/categories` и клиентские маршруты. Сервер отдаёт файлы Nuxt и использует `200.html` для прямой загрузки клиентского маршрута. Ответы `/api` и `/api/…` проходят из FastAPI с исходным статусом и заголовками.

Логины `anna` и `boris` используют два разных пароля длиной 12–256 символов из окружения. Исходные данные берутся из контрактной фикстуры А/Б. Для E04 в стенде есть В с мукой, минимумом 250 кг и зоной Челябинска. Поэтому выбор Екатеринбурга для сценария 500 кг даёт А и Б.

Сценарии ручного обновления и недельного сбора запускаются через E08 и E12. В этих тестах воркер работает со своим кластером и контролируемыми страницами источников. [Тесты воркера](../e2e/test_worker.py)

## Pytest и Chromium

Playwright **1.59.0** устанавливает Chromium **147.0.7727.15**. Из корня, после сборки и экспорта паролей:

```sh
uv run --locked --project e2e python -m playwright install chromium
uv run --locked --project e2e python -m pytest -ra e2e --browser chromium --tracing retain-on-failure --output e2e/test-results
```

На Linux CI используйте `python -m playwright install --with-deps chromium` через то же окружение. Pytest запускает отдельный стенд на процесс и сбрасывает БД перед каждым кейсом. Фикстура `base_url` настраивает относительные адреса Playwright. Объект `stand` предоставляет `base_url`, `database_url`, `data`, `passwords` и `reset()`. Фикстура `demo_data` возвращает отдельную копию данных с UUID и датами. `database_url` указывает на Unix-сокет текущего тестового кластера. Используйте её для подготовки данных и проверки отказов выделенной БД.

## Клиент OpenAPI

```ts
import { api, readApiError } from '~/api/client'
import type { components } from '~/api/generated/schema'

type Category = components['schemas']['CategoryResponse']

const controller = new AbortController()
const { data, error, response } = await api.GET('/api/categories', {
  signal: controller.signal,
})
const categories: Category[] = data?.items ?? []
const failure = response.ok ? undefined : readApiError(response, error)
```

Запрашивайте `GET /api/session` до первой записи. Клиент хранит CSRF в памяти, добавляет его к записи и принимает новый токен после входа и выхода. Операции смены сеанса выполняйте последовательно. `readApiError` возвращает `status`, `code`, `message` и `fields`. При `invalid_csrf` обновите сеанс, сохраняя поля формы для повторной отправки пользователем. Для обновления карточки заголовки `Location` и `Retry-After` доступны в `response.headers`. На сетевом сбое или отмене fetch отклоняет promise. Сигнал и актуальность данных экрана контролирует вызывающий код. `createApiClient({ fetch })` создаёт отдельный экземпляр для тестов транспорта.

## Контрольные даты и UUID

Дата подтверждения условий А, Б и В — `2026-12-03T08:00:00Z`. Исходная заметка А создана `2026-12-04T07:30:00Z`, UUID `60000000-0000-4000-8000-000000000001`.

| Сущность | UUID |
| --- | --- |
| Анна | `20000000-0000-4000-8000-000000000001` |
| Борис | `20000000-0000-4000-8000-000000000002` |
| Поставщик А | `30000000-0000-4000-8000-000000000001` |
| Поставщик Б | `30000000-0000-4000-8000-000000000002` |
| Поставщик В | `30000000-0000-4000-8000-000000000003` |
| Мука А, Восточный | `50000000-0000-4000-8000-000000000001` |
| Мука А, Западный | `50000000-0000-4000-8000-000000000002` |
| Сахар А | `50000000-0000-4000-8000-000000000003` |
| Мука Б | `50000000-0000-4000-8000-000000000004` |
| Мука В | `50000000-0000-4000-8000-000000000005` |

UUID товаров и категорий доступны из `demo_data["products"]` и `demo_data["categories"]`. У двух складов А общий товар муки `40000000-0000-4000-8000-000000000001`. Исходные данные А/Б и порядок добавления В заданы в [контрактной фикстуре](../contracts/examples/fixtures.json) и [загрузчике стенда](../e2e/demo_data.py).
