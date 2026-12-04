# Повний довідник, опис полів відповіді та тестування всіх 63 ендпоінтів Contexta API

Цей довідник описує **кожну з 63 операцій** на `52` маршрутах REST API v1 (`http://127.0.0.1:8001/docs`): призначення, авторизацію, вхідні параметри та JSON-шаблони, **повний розбір полів відповіді (`200` / `201` / `204` / `4xx`)** і сценарії перевірки бізнес-правил.

> **Важливі правила роботи у Swagger UI:**
> - **Без лапок і `Bearer `:** у вікно **Authorize** вставляй лише чисте значення токена (`eyJhbGci...` для користувача/адміна або `ctx_dev_...` для ESP32).
> - **Порожні query-параметри:** не залишай слово `"string"` у фільтрах дат (`due_from`, `due_to`, `from_date`, `to_date`) — залишай поля порожніми або вводь валідний ISO-формат (`2026-11-28T00:00:00Z` / `2026-11-28`).
> - **Жодних фейкових UUID:** у полях `profile_id`, `task_id`, `proposal_id`, `device_id` замість шаблонного `"3fa85f64-..."` підставляй реальні `id`, отримані з попередніх відповідей сервера (або `null`, де це дозволено).

---

## Загальний формат відповідей: заголовки, пагінація та помилки (`4xx` / `5xx`)

### Службові HTTP-заголовки (`Response headers`)
- **`x-request-id`** — унікальний UUID кожного HTTP-запиту (або переданий клієнтом `X-Request-ID`) для трасування в логах і звітах про помилки.
- **`x-process-time-ms`** — фактичний час виконання запиту на сервері у мілісекундах (напр. `220.02`).
- **`etag`** — рядок версії задачі у форматі `"v1"`, `"v2"` тощо (повертається на маршрутах задач для передачі в заголовок `If-Match`).

### Обгортка пагінації (`PaginatedResponse[T]`)
Усі спискові маршрути з пагінацією (`GET /tasks`, `GET /intents`, `GET /proposals`, `GET /events`, `GET /admin/users`, `GET /admin/devices`) повертають об’єкт:
- **`items`** *(array)* — масив об’єктів поточної сторінки;
- **`total`** *(integer)* — загальна кількість знайдених записів у БД (без урахування `limit`/`offset`);
- **`limit`** *(integer)* — розмір сторінки з запиту (`1..200`, типово `50`);
- **`offset`** *(integer)* — зсув від початку списку (`>= 0`).

### Єдиний формат помилок RFC 9457 (`application/problem+json`)
При статусах **`401`**, **`403`**, **`404`**, **`405`**, **`409`**, **`410`**, **`422`**, **`429`**, **`500`** сервер повертає стандартний об’єкт `ProblemDetails`:
- **`type`** *(string)* — URI типу проблеми (напр. `https://contexta.app/problems/conflict`);
- **`title`** *(string)* — коротка назва помилки (`Conflict`, `Authentication failed`, `Validation error`);
- **`status`** *(integer)* — HTTP-код помилки;
- **`detail`** *(string)* — детальне пояснення причини (часто із посиланням на бізнес-правило `BR-*`);
- **`instance`** *(string)* — відносний шлях ендпоінта, де виникла помилка (напр. `/api/v1/profiles`);
- **`error_code`** *(string)* — стабільний машинний код помилки (напр. `INSUFFICIENT_TOKEN_SCOPE`, `BUTTON_ALREADY_ASSIGNED`, `PROFILE_REQUIRED`, `VALIDATION_ERROR`, `OPTIMISTIC_LOCK_CONFLICT`, `PROPOSAL_EXPIRED`, `UNCERTAIN_FIELDS_UNCONFIRMED`, `LLM_QUOTA_EXCEEDED`);
- **`request_id`** *(string | null)* — UUID запиту (збігається з заголовком `x-request-id`);
- **`errors`** *(array, лише при `422 VALIDATION_ERROR`)* — перелік помилок валідації полів запиту у форматі `{field, message, type}` (напр. `field: "query.due_from"`);
- **Спеціальні додаткові поля (`extra`):**
  - при `422 UNCERTAIN_FIELDS_UNCONFIRMED` → `unconfirmed_fields` *(array[string])*;
  - при `409 OPTIMISTIC_LOCK_CONFLICT` → `conflicted_proposal_id`, `followup_proposal_id`, `expected_version`, `current_version`;
  - при `410 PROPOSAL_EXPIRED` → `proposal_id`, `expired_at`;
  - при `409 INVALID_PROPOSAL_TRANSITION` → `current_status`.

---

## Рекомендований порядок наскрізного тестування

1. `GET /api/v1/health/db` — переконатися, що API бачить PostgreSQL 16.
2. `POST /api/v1/auth/register` → скопіювати `access_token` у кнопку **Authorize**.
3. `GET /api/v1/profiles` → `POST /api/v1/profiles` (кнопка `2`) → `POST /api/v1/tasks` (`profile_id: null`) → `PATCH /api/v1/tasks/{task_id}` (із `If-Match`) → `POST /api/v1/tasks/{task_id}/subtasks`.
4. `POST /api/v1/voice/structure` → `GET /api/v1/proposals` → `POST /api/v1/proposals/{proposal_id}/approve` (перевірка **Human-in-the-Loop** `BR-C-01` і впевненості `BR-I-01`).
5. `POST /api/v1/devices/pairing-code` → `POST /api/v1/devices/pair` → переключити **Authorize** на `device_token` (`ctx_dev_...`) → перевірити `403` на `GET /api/v1/tasks` (`BR-C-02`) → надіслати `POST /api/v1/events/context` двічі з однаковим `event_id` (`201` потім `200`, `BR-F-04`).
6. Повернути **User JWT** у **Authorize** → `POST /api/v1/sync/outbox` → `POST /api/v1/analytics/recalculate` → `GET /api/v1/analytics/aggregates`.
7. Для тестування **Admin API (`/admin/*`)** підвищити тестового користувача до ролі `admin` у БД.
8. Наприкінці на окремому тестовому акаунті перевірити `GET /api/v1/users/me/export` та `DELETE /api/v1/users/me`.

---

## 1. Health (2 ендпоінти)

### 1.1 `GET /api/v1/health`
- **Доступ:** Public (токен не потрібен).
- **Пояснення:** Liveness-перевірка роботи вебсервера FastAPI + Uvicorn (без звернення до БД).
- **Як тестувати:** **Try it out** → **Execute**.
- **Поля відповіді (`200 OK`):**
  - **`status`** *(string)* — стан API-процесу, завжди `"ok"`, якщо сервер відповідає;
  - **`service`** *(string)* — назва сервісу з конфігурації (`"Contexta API"`);
  - **`version`** *(string)* — поточна версія API (`"1.0.0"`);
  - **`timestamp`** *(string, UTC ISO-8601)* — серверний час формування відповіді.

### 1.2 `GET /api/v1/health/db`
- **Доступ:** Public.
- **Пояснення:** Readiness-перевірка реального пулу з’єднань `asyncpg` + SQLAlchemy із PostgreSQL 16 (виконує `SELECT 1`). Саме цей маршрут перевіряє Docker `healthcheck`.
- **Як тестувати:** **Try it out** → **Execute**.
- **Поля відповіді (`200 OK`):**
  - **`status`** *(string)* — `"ok"` при успішному запиті до БД, `"degraded"` при збої підключення;
  - **`database`** *(string)* — тип СУБД (`"postgresql"`);
  - **`connected`** *(boolean)* — `true`, якщо PostgreSQL відповів на `SELECT 1`;
  - **`timestamp`** *(string, UTC ISO-8601)* — час перевірки.

---

## 2. Authentication (6 ендпоінтів)

### 2.1 `POST /api/v1/auth/register`
- **Доступ:** Public. Заголовок `user-agent` опційний.
- **Пояснення:** Реєструє користувача (хеш Argon2id), автоматично створює перший активний контекстний профіль `'Робота'` на кнопці `1` (`BR-F-02`) та повертає пару токенів (`access_token` на 15 хв, `refresh_token` `ctx_ref_...` на 30 днів).
- **Обмеження:** `password` мінімум 8 символів; `locale` лише `"uk"` або `"en"`.
- **Приклад JSON:**
```json
{
  "email": "pavlo.test@contexta.app",
  "password": "StrongPassword2026!",
  "full_name": "Павло Жук",
  "locale": "uk",
  "timezone": "Europe/Kyiv"
}
```
- **Поля відповіді (`201 Created` — `AuthTokensResponse`):**
  - **`access_token`** *(string)* — JWT Access Token для авторизації запитів (вставляти у **Authorize**);
  - **`refresh_token`** *(string)* — токен оновлення сесії (формат `ctx_ref_...`);
  - **`token_type`** *(string)* — схема токена, завжди `"Bearer"`;
  - **`expires_in`** *(integer)* — час життя `access_token` у секундах (`900` = 15 хв);
  - **`user`** *(object — `UserPublic`)* — публічні дані створеного акаунта:
    - **`user.id`** *(UUID)* — унікальний ідентифікатор користувача;
    - **`user.email`** *(string)* — email акаунта;
    - **`user.full_name`** *(string)* — ім’я та прізвище користувача;
    - **`user.role`** *(enum: `"user"` | `"admin"`)* — роль доступу;
    - **`user.subscription_tier`** *(enum: `"free"` | `"pro"`)* — тарифний план (новий акаунт стартує з `"free"`);
    - **`user.locale`** *(string)* — мова інтерфейсу (`"uk"` або `"en"`);
    - **`user.timezone`** *(string)* — часовий пояс IANA (`"Europe/Kyiv"`);
    - **`user.transcript_retention_days`** *(integer: `0` | `7` | `30`)* — політика зберігання голосових транскриптів у днях (типово `30`);
    - **`user.is_active`** *(boolean)* — чи активний акаунт (`true`);
    - **`user.created_at`** *(datetime, UTC)* — дата й час створення акаунта.
- **Перевірки помилок:** повтор із тим самим `email` → `409 EMAIL_ALREADY_EXISTS`; пароль коротший за 8 символів → `422 VALIDATION_ERROR`.

### 2.2 `POST /api/v1/auth/login`
- **Доступ:** Public. Заголовок `user-agent` опційний.
- **Пояснення:** Перевіряє email і пароль (Argon2id) та видає нову пару `access_token` + `refresh_token` (нове сімейство `family_id` у таблиці `refresh_tokens`).
- **Приклад JSON:**
```json
{
  "email": "pavlo.test@contexta.app",
  "password": "StrongPassword2026!"
}
```
- **Поля відповіді (`200 OK` — `AuthTokensResponse`):** ті самі поля, що й у п. 2.1 (`access_token`, `refresh_token`, `token_type`, `expires_in`, `user`).
- **Перевірки помилок:** невірний пароль або неіснуючий email → `401 AUTHENTICATION_FAILED`.

### 2.3 `POST /api/v1/auth/google`
- **Доступ:** Public.
- **Пояснення:** Федеративний вхід або автореєстрація за Google OAuth2 ID Token (`MF-1`). Верифікує токен через `GoogleOAuthVerifier`.
- **Приклад JSON:**
```json
{
  "id_token": "google-id-token-string-here",
  "locale": "uk",
  "timezone": "Europe/Kyiv"
}
```
- **Поля відповіді (`200 OK` — `AuthTokensResponse`):** ті самі поля, що й у п. 2.1 (`access_token`, `refresh_token`, `token_type`, `expires_in`, `user`).
- **Особливість тестування:** без налаштованого `GOOGLE_CLIENT_ID` у `.env` сервер детерміновано повертає `401` (`error_code: "GOOGLE_OAUTH_NOT_CONFIGURED"`).

### 2.4 `POST /api/v1/auth/refresh`
- **Доступ:** Public (але потребує валідного `refresh_token`).
- **Пояснення:** Ротація refresh-токена (`MF-1`): старий токен позначається відкликаним, видається нова пара `access_token` + `refresh_token`. При повторному використанні вже відпрацьованого токена (підозра на компрометацію) сервер відкликає все сімейство токенів.
- **Приклад JSON:**
```json
{
  "refresh_token": "ВСТАВ_СЮДИ_ctx_ref_..."
}
```
- **Поля відповіді (`200 OK` — `AuthTokensResponse`):** нова пара `access_token`, новий ротований `refresh_token`, `token_type`, `expires_in`, `user`.
- **Перевірки помилок:** повторне відправлення вже використаного `refresh_token` → `401 Unauthorized` + анулювання всього сімейства сесії.

### 2.5 `POST /api/v1/auth/logout`
- **Доступ:** Public.
- **Пояснення:** Відкликає одну конкретну сесію за переданим `refresh_token`.
- **Приклад JSON:**
```json
{
  "refresh_token": "ВСТАВ_СЮДИ_ctx_ref_..."
}
```
- **Поля відповіді (`204 No Content`):** тіло відповіді порожнє; повертається лише HTTP-статус `204` і службові заголовки. Після цього цей `refresh_token` більше не приймається в `/auth/refresh` (`401`).

### 2.6 `POST /api/v1/auth/logout-all`
- **Доступ:** User JWT (`Authorize`). Тіло запиту відсутнє.
- **Пояснення:** Глобальний вихід із усіх пристроїв (`MF-1`) — відкликає всі активні `refresh_tokens` користувача в БД.
- **Як тестувати:** Авторизуйся через JWT → **Execute**.
- **Поля відповіді (`200 OK` — `LogoutAllResponse`):**
  - **`revoked_sessions`** *(integer)* — точна кількість активних refresh-токенів, які щойно було відкликано в БД.

---

## 3. Users & Privacy (4 ендпоінти)

### 3.1 `GET /api/v1/users/me`
- **Доступ:** User JWT.
- **Пояснення:** Повертає дані профілю, активний контекстний профіль і використання місячної AI-квоти.
- **Поля відповіді (`200 OK` — `UserMeResponse`):**
  - **`user`** *(object — `UserPublic`)* — повна картка користувача (`id`, `email`, `full_name`, `role`, `subscription_tier`, `locale`, `timezone`, `transcript_retention_days`, `is_active`, `created_at`);
  - **`active_profile_id`** *(UUID | null)* — ідентифікатор поточного активного контекстного профілю (або `null`, якщо жоден не активний);
  - **`llm_used_this_month`** *(integer)* — кількість викликів `/voice/structure` користувачем з початку поточного UTC-місяця;
  - **`llm_monthly_limit`** *(integer | null)* — місячний ліміт для тарифу (`30` для `"free"`, `null` — безліміт для `"pro"`).

### 3.2 `PATCH /api/v1/users/me`
- **Доступ:** User JWT.
- **Пояснення:** Оновлює ім’я, мову (`"uk"` / `"en"`), часовий пояс або політику зберігання голосових транскриптів `transcript_retention_days` (`CR-6`: дозволені значення лише **`0`**, **`7`** або **`30`** днів; при зменшенні терміну сервер одразу очищує старіші транскрипти).
- **Приклад JSON:**
```json
{
  "full_name": "Павло Жук (Оновлено)",
  "locale": "uk",
  "timezone": "Europe/Kyiv",
  "transcript_retention_days": 7
}
```
- **Поля відповіді (`200 OK` — `UserPublic`):** оновлені `id`, `email`, `full_name`, `role`, `subscription_tier`, `locale`, `timezone`, `transcript_retention_days`, `is_active`, `created_at`.
- **Перевірки помилок:** некоректне число днів (напр. `15`) або невалідний IANA timezone → `422 DOMAIN_VALIDATION_ERROR`.

### 3.3 `GET /api/v1/users/me/export`
- **Доступ:** User JWT.
- **Пояснення:** Повний GDPR-експорт персональних даних (`CR-6`) одним структурованим JSON-документом.
- **Поля відповіді (`200 OK` — `GdprExportResponse`):**
  - **`exported_at`** *(string, UTC ISO)* — момент формування експорту;
  - **`user`** *(object)* — обліковий запис (`id`, `email`, `full_name`, `role`, `subscription_tier`, `locale`, `timezone`, `transcript_retention_days`, `created_at`);
  - **`context_profiles`** *(array[object])* — список профілів (`id`, `name`, `color_hex`, `physical_button_number`, `is_active`, `notification_policy`);
  - **`desk_devices`** *(array[object])* — модулі ESP32 (`id`, `name`, `hardware_uid`, `status`, `light_threshold_lux`, `inactivity_timeout_minutes`);
  - **`tasks`** *(array[object])* — усі завдання, включно з м’яко-видаленими (`deleted_at`), та вкладеним масивом `subtasks` (`id`, `title`, `is_completed`);
  - **`intents`** *(array[object])* — зафіксовані наміри (`id`, `intent_type`, `source`, `raw_input`, `execution_status`, `created_at`);
  - **`change_proposals`** *(array[object])* — усі пропозиції змін та їхні `previous_payload` / `proposed_payload` / `applied_payload` (`BR-F-03`);
  - **`domain_events`** *(array[object])* — події користувача, контексту та команд;
  - **`execution_aggregates`** *(array[object])* — розраховані агрегати (`period_type`, `period_start`, `period_end`, `on_time_rate_pct`, `profile_duration_seconds`).

### 3.4 `DELETE /api/v1/users/me`
- **Доступ:** User JWT. Тіло відсутнє.
- **Пояснення:** Повне безповоротне GDPR-видалення акаунта (`CR-6`): атомарно видаляє завдання (обходячи `ON DELETE RESTRICT` від профілів) і каскадно очищає всі дані користувача з таблиці `users`.
- **Як тестувати (у самому кінці, на окремому тестовому акаунті `delete_me@contexta.app`!):** **Execute**.
- **Поля відповіді (`204 No Content`):** тіло порожнє. Повторна спроба `POST /api/v1/auth/login` поверне `401`.

---

## 4. Desk Devices — ESP32 (6 ендпоінтів)

### 4.1 `POST /api/v1/devices/pairing-code`
- **Доступ:** User JWT.
- **Пояснення:** Генерує одноразовий 6-значний код прив’язки ESP32 з TTL 10 хвилин (`MF-1`). Ліміт: максимум **3** активних пристрої на користувача.
- **Приклад JSON:**
```json
{
  "device_name": "Мій стіл ESP32"
}
```
- **Поля відповіді (`201 Created` — `PairingCodeResponse`):**
  - **`code`** *(string, 6 цифр)* — одноразовий код прив’язки (скопіюй його для `POST /devices/pair`);
  - **`device_name`** *(string)* — назва, з якою буде зареєстровано модуль;
  - **`expires_at`** *(datetime, UTC)* — час закінчення строку дії коду.
- **Перевірки помилок:** після прив’язки 3 пристроїв 4-та спроба → `429 DEVICE_LIMIT_EXCEEDED`.

### 4.2 `POST /api/v1/devices/pair`
- **Доступ:** Public (викликає сам модуль ESP32 з одноразовим `pairing_code`).
- **Пояснення:** Обмінює 6-значний код + `hardware_uid` на ревокабельний **`device_token` (`ctx_dev_...`)**, суворо обмежений скоупом `context:write` (`BR-C-02`).
- **Приклад JSON:**
```json
{
  "pairing_code": "482910",
  "hardware_uid": "ESP32-S3-DESK-001",
  "firmware_version": "1.0.0"
}
```
- **Поля відповіді (`201 Created` — `PairDeviceResponse`):**
  - **`device`** *(object — `DeskDeviceResponse`)* — зареєстрований пристрій (`id`, `user_id`, `name`, `hardware_uid`, `firmware_version`, `token_scope`, `status`, `light_threshold_lux`, `inactivity_timeout_minutes`, `last_seq_num`, `is_user_present`, `last_lux`, `last_seen_at`, `created_at`, `updated_at`);
  - **`device_token`** *(string)* — токен модуля формату `ctx_dev_...` (**показується лише один раз** — далі в БД зберігається тільки хеш);
  - **`scope`** *(string)* — примусово `"context:write"`.
- **Перевірки:** повторно тим самим кодом → `401`; при підстановці `device_token` у `GET /api/v1/tasks` → `403 INSUFFICIENT_TOKEN_SCOPE` (`BR-C-02`).

### 4.3 `GET /api/v1/devices`
- **Доступ:** User JWT (поверни свій JWT у **Authorize**).
- **Пояснення:** Повертає всі прив’язані модулі ESP32 користувача.
- **Поля відповіді (`200 OK` — `list[DeskDeviceResponse]`):** масив об’єктів, у кожному:
  - **`id`** *(UUID)* — ідентифікатор пристрою;
  - **`user_id`** *(UUID)* — власник;
  - **`name`** *(string)* — назва модуля;
  - **`hardware_uid`** *(string)* — апаратний UID ESP32;
  - **`firmware_version`** *(string)* — версія прошивки;
  - **`token_scope`** *(string)* — `"context:write"`;
  - **`status`** *(enum: `"active"` | `"blocked"` | `"revoked"`)* — стан допуску токена;
  - **`light_threshold_lux`** *(number)* — поріг освітленості в люксах для `BR-I-03` (типово `30.0`);
  - **`inactivity_timeout_minutes`** *(integer)* — таймаут неактивності у хвилинах для `BR-I-03` (типово `10`);
  - **`last_seq_num`** *(integer)* — останній прийнятий `sequence_number` від модуля;
  - **`is_user_present`** *(boolean)* — поточний виведений стан присутності за столом;
  - **`last_lux`** *(number | null)* — останнє зафіксоване значення освітленості (лк);
  - **`last_seen_at`** *(datetime | null)* — час останньої телеметрії;
  - **`created_at`**, **`updated_at`** *(datetime, UTC)*.

### 4.4 `PATCH /api/v1/devices/{device_id}`
- **Доступ:** User JWT. Path: `device_id`.
- **Пояснення:** Оновлює назву, `light_threshold_lux` (`0..100000`) та `inactivity_timeout_minutes` (`1..240`).
- **Приклад JSON:**
```json
{
  "name": "Робочий стіл (Офіс)",
  "light_threshold_lux": 25.0,
  "inactivity_timeout_minutes": 15
}
```
- **Поля відповіді (`200 OK` — `DeskDeviceResponse`):** повний оновлений об’єкт пристрою (див. поля в п. 4.3).

### 4.5 `POST /api/v1/devices/{device_id}/revoke`
- **Доступ:** User JWT. Path: `device_id`. Тіло відсутнє.
- **Пояснення:** Миттєво відкликає токен модуля ESP32.
- **Поля відповіді (`200 OK` — `DeskDeviceResponse`):** об’єкт пристрою зі значенням **`status: "revoked"`** та оновленим `updated_at`.

### 4.6 `DELETE /api/v1/devices/{device_id}`
- **Доступ:** User JWT. Path: `device_id`. Тіло відсутнє.
- **Пояснення:** Відв’язує та видаляє пристрій (історичні події залишаються в `domain_events` із `device_id = NULL`).
- **Поля відповіді (`204 No Content`):** тіло порожнє.

---

## 5. Context Profiles (6 ендпоінтів)

### 5.1 `GET /api/v1/profiles`
- **Доступ:** User JWT.
- **Пояснення:** Повертає всі контекстні профілі користувача (`MF-4`). Після реєстрації тут вже є `'Робота'` на кнопці `1` з `is_active: true`.
- **Поля відповіді (`200 OK` — `list[ContextProfileResponse]`):** масив об’єктів, у кожному:
  - **`id`** *(UUID)* — ідентифікатор профілю (`profile_id`);
  - **`user_id`** *(UUID)* — власник;
  - **`name`** *(string)* — назва контексту (напр. `"Робота"`, `"Навчання"`);
  - **`color_hex`** *(string)* — HEX-колір (`#RRGGBB`);
  - **`physical_button_number`** *(integer `1..4` | null)* — закріплена фізична кнопка ESP32 (або `null`);
  - **`is_active`** *(boolean)* — чи є профіль активним зараз (рівно один у користувача за `BR-F-02`);
  - **`notification_policy`** *(enum: `"silent"` | `"normal"` | `"urgent_only"`)* — політика сповіщень;
  - **`quiet_hours_start`**, **`quiet_hours_end`** *(time `HH:MM:SS` | null)* — межі тихих годин (`BR-COMP-01`);
  - **`working_hours_start`**, **`working_hours_end`** *(time `HH:MM:SS` | null)* — робочі години профілю;
  - **`filter_rules`** *(object)* — JSON-правила фільтрації інтерфейсу;
  - **`ambient_behavior`** *(object)* — параметри поведінки підсвітки/стола;
  - **`created_at`**, **`updated_at`** *(datetime, UTC)*.

### 5.2 `POST /api/v1/profiles`
- **Доступ:** User JWT.
- **Пояснення:** Створює новий контекстний профіль. На тарифі **Free** ліміт — **2** профілі; кнопка `1..4` унікальна на користувача.
- **Приклад JSON:**
```json
{
  "name": "Навчання",
  "color_hex": "#10B981",
  "physical_button_number": 2,
  "notification_policy": "urgent_only",
  "quiet_hours_start": "22:00:00",
  "quiet_hours_end": "07:00:00",
  "working_hours_start": "09:00:00",
  "working_hours_end": "18:00:00",
  "filter_rules": {"hide_tags": ["personal"]},
  "ambient_behavior": {"led_brightness": 60}
}
```
- **Поля відповіді (`201 Created` — `ContextProfileResponse`):** усі поля профілю (див. п. 5.1); новий профіль створюється з **`is_active: false`**.
- **Перевірки помилок:** зайнята кнопка → `409 BUTTON_ALREADY_ASSIGNED`; 3-й профіль на Free → `429 PROFILE_LIMIT_EXCEEDED`.

### 5.3 `GET /api/v1/profiles/{profile_id}`
- **Доступ:** User JWT. Path: `profile_id`.
- **Пояснення:** Отримання одного контекстного профілю.
- **Поля відповіді (`200 OK` — `ContextProfileResponse`):** усі поля профілю (див. п. 5.1). Для чужого/неіснуючого UUID → `404`.

### 5.4 `PATCH /api/v1/profiles/{profile_id}`
- **Доступ:** User JWT. Path: `profile_id`.
- **Пояснення:** Часткове оновлення налаштувань профілю.
- **Приклад JSON:**
```json
{
  "notification_policy": "silent",
  "quiet_hours_start": "21:30:00",
  "quiet_hours_end": "08:00:00"
}
```
- **Поля відповіді (`200 OK` — `ContextProfileResponse`):** оновлений об’єкт профілю (див. п. 5.1).

### 5.5 `POST /api/v1/profiles/{profile_id}/activate`
- **Доступ:** User JWT. Path: `profile_id`. Query `source` (опційно): `web` | `mobile` | `device` | `voice` | `sync`. Тіло відсутнє.
- **Пояснення:** Атомарно деактивує старий профіль, активує цільовий (`BR-F-02`) і фіксує інтервали `ProfileActivityInterval` (`BR-COMP-02`).
- **Поля відповіді (`200 OK` — `ContextProfileResponse`):** активований профіль зі значенням **`is_active: true`**.

### 5.6 `DELETE /api/v1/profiles/{profile_id}`
- **Доступ:** User JWT. Path: `profile_id`. Тіло відсутнє.
- **Пояснення:** Видаляє профіль, лише якщо він не активний (`BR-F-02`) і не має прив’язаних завдань (`BR-F-01`).
- **Поля відповіді (`204 No Content`):** тіло порожнє. (При порушенні умов → `409 Conflict`).

---

## 6. Tasks & Subtasks (10 ендпоінтів)

### 6.1 `GET /api/v1/tasks/focus`
- **Доступ:** User JWT.
- **Query-фільтри (усі опційні):** `limit` (`1..50`, типово `10`), `include_other_profiles` (`false`/`true` — чи включати відкриті завдання неактивних профілів).
- **Пояснення:** Пріоритизує відкриті завдання (`todo` / `in_progress`) за детермінованою формулою скорингу (пріоритет + активний профіль `+25` + близькість дедлайну + прогрес підзавдань) та визначає канал доставлення сповіщень з урахуванням `notification_policy`, тихих годин `BR-COMP-01` і присутності користувача за ESP32 (`BR-I-03`).
- **Поля відповіді (`200 OK` — `FocusQueueResponse`):**
  - **`generated_at`** *(datetime, UTC)* — час формування черги фокусу;
  - **`active_profile_id`** *(UUID | null)*, **`active_profile_name`** *(string | null)* — поточний активний контекстний профіль;
  - **`desk_user_present`** *(boolean)* — чи зафіксована присутність користувача за столом на хоча б одному активному ESP32;
  - **`in_quiet_hours`** *(boolean)* — чи тривають зараз тихі години активного профілю;
  - **`total_open_tasks`** *(integer)* — загальна кількість оцінених відкритих задач (до обрізання за `limit`);
  - **`items`** *(array[`FocusTaskItemResponse`])* — відсортований за спаданням рейтингу список:
    - **`items[].task`** *(object — `TaskResponse`)* — повна картка завдання з підзавданнями;
    - **`items[].focus_score`** *(number)* — обчислений числовий бал релевантності;
    - **`items[].delivery_channel`** *(string)* — обраний канал (`"desk_and_mobile"` | `"mobile_only"` | `"deferred_quiet_hours"` | `"suppressed_policy"` | `"suppressed_silent"`);
    - **`items[].is_overdue`** *(boolean)* — чи прострочений дедлайн `due_at`;
    - **`items[].score_reasons`** *(array[string])* — перелік застосованих чинників рейтингу (напр. `["priority:urgent", "active_profile_match", "overdue"]`).

### 6.2 `GET /api/v1/tasks`
- **Доступ:** User JWT.
- **Query-фільтри (усі опційні):** `profile_id`, `active_profile_only`, `status` (`todo`/`in_progress`/`done`/`cancelled`), `priority` (`low`/`medium`/`high`/`urgent`), `due_from` / `due_to` (ISO-час), `search`, `limit`, `offset`.
- **Поля відповіді (`200 OK` — `PaginatedResponse[TaskResponse]`):** `{items, total, limit, offset}`, де кожен елемент **`TaskResponse`** містить:
  - **`id`** *(UUID)* — ідентифікатор завдання;
  - **`user_id`** *(UUID)* — власник;
  - **`profile_id`** *(UUID)* — прив’язаний контекстний профіль (`BR-F-01`);
  - **`title`** *(string)* — заголовок завдання;
  - **`description`** *(string | null)* — детальний опис;
  - **`status`** *(enum: `"todo"` | `"in_progress"` | `"done"` | `"cancelled"`)* — стан виконання;
  - **`priority`** *(enum: `"low"` | `"medium"` | `"high"` | `"urgent"`)* — пріоритет;
  - **`due_at`** *(datetime | null, UTC)* — крайній термін (дедлайн);
  - **`lead_time_minutes`** *(integer)* — за скільки хвилин до `due_at` планувати нагадування;
  - **`reminder_at`** *(datetime | null, UTC)* — фактичний час нагадування, розрахований сервером із урахуванням тихих годин і `notification_policy` (`BR-COMP-01`);
  - **`recurrence_rule`** *(string | null)* — правило повторення (напр. `"FREQ=WEEKLY;INTERVAL=1"`);
  - **`completed_at`** *(datetime | null, UTC)* — фактичний час завершення (для `"done"`);
  - **`version`** *(integer)* — монотонний лічильник версії для оптимістичного блокування (`BR-A-01`);
  - **`created_at`**, **`updated_at`** *(datetime, UTC)*;
  - **`subtasks`** *(array[`SubtaskResponse`])* — вкладені кроки чеклісту (поля див. у п. 6.8).

### 6.3 `POST /api/v1/tasks`
- **Доступ:** User JWT. Query `source` (опційно, типово `web`).
- **Пояснення:** Пряме ручне створення завдання власником (`MF-2`) з перевіркою профілю (`BR-F-01`) та розрахунком `reminder_at` (`BR-COMP-01`).
- **Приклад JSON:**
```json
{
  "title": "Захистити лабораторну роботу №2",
  "description": "Показати Docker, Swagger UI та PostgreSQL",
  "profile_id": null,
  "priority": "high",
  "due_at": "2026-11-29T10:00:00Z",
  "lead_time_minutes": 30,
  "recurrence_rule": "FREQ=WEEKLY;INTERVAL=1"
}
```
- **Поля відповіді (`201 Created` — `TaskResponse` + header `ETag`):**
  - Тіло відповіді — об’єкт **`TaskResponse`** (див. п. 6.2) із **`version: 1`**, обчисленим **`reminder_at`** і порожнім масивом `subtasks: []`;
  - У **Response headers** додається **`etag: "v1"`**.
- **Перевірки помилок:** неіснуючий `profile_id` → `422 PROFILE_REQUIRED`.

### 6.4 `GET /api/v1/tasks/{task_id}`
- **Доступ:** User JWT. Path: `task_id`.
- **Поля відповіді (`200 OK` — `TaskResponse` + header `ETag`):** одне завдання разом із його масивом `subtasks` та заголовком `etag: "v{version}"`. (Видалене або чуже → `404`).

### 6.5 `PATCH /api/v1/tasks/{task_id}`
- **Доступ:** User JWT. Path: `task_id`. Опційний заголовок `If-Match` (`"v1"` або `v1`).
- **Пояснення:** Оновлює завдання з оптимістичним контролем версій (`BR-A-01`).
- **Приклад JSON:**
```json
{
  "title": "Підготувати квартальний звіт (оновлено)",
  "status": "in_progress",
  "priority": "urgent",
  "expected_version": 1
}
```
- **Поля відповіді (`200 OK` — `TaskResponse` + header `ETag`):** оновлений об’єкт **`TaskResponse`** з інкрементованою **`version`** (`2`) та оновленим **`etag: "v2"`** у заголовках.
- **Перевірки помилок:** застарілі `expected_version` / `If-Match` → `409 Conflict`.

### 6.6 `POST /api/v1/tasks/{task_id}/complete`
- **Доступ:** User JWT. Path: `task_id`. Опційний query `expected_version`. Тіло відсутнє.
- **Пояснення:** Завершує завдання; якщо задано `recurrence_rule`, атомарно створює наступний екземпляр задачі (`MF-2`).
- **Поля відповіді (`200 OK` — `TaskCompleteResponse` + header `ETag`):**
  - **`task`** *(object — `TaskResponse`)* — завершене завдання зі `status: "done"`, заповненим `completed_at` і оновленою `version`;
  - **`next_recurring_task`** *(object `TaskResponse` | null)* — автоматично заплановане наступне повторюване завдання (якщо в задачі був `recurrence_rule`), інакше `null`.

### 6.7 `DELETE /api/v1/tasks/{task_id}`
- **Доступ:** User JWT. Path: `task_id`. Опційний query `expected_version`. Тіло відсутнє.
- **Пояснення:** М’яке видалення (`deleted_at`) із повним збереженням історії `change_proposals` (`BR-F-03`).
- **Поля відповіді (`204 No Content`):** тіло порожнє. Після видалення `GET /api/v1/tasks/{task_id}` поверне `404`.

### 6.8 `POST /api/v1/tasks/{task_id}/subtasks`
- **Доступ:** User JWT. Path: `task_id`.
- **Приклад JSON:**
```json
{
  "title": "Перевірити діаграми draw.io у звіті",
  "position": 0
}
```
- **Поля відповіді (`201 Created` — `SubtaskResponse`):**
  - **`id`** *(UUID)* — ідентифікатор підзавдання (`subtask_id`);
  - **`task_id`** *(UUID)* — ID батьківського завдання;
  - **`title`** *(string)* — текст пункту чеклісту;
  - **`is_completed`** *(boolean)* — статус виконання (`false` при створенні);
  - **`position`** *(integer)* — порядковий індекс у списку (`>= 0`);
  - **`created_at`**, **`updated_at`** *(datetime, UTC)*.

### 6.9 `PATCH /api/v1/tasks/{task_id}/subtasks/{subtask_id}`
- **Доступ:** User JWT. Path: `task_id`, `subtask_id`.
- **Приклад JSON:**
```json
{
  "is_completed": true
}
```
- **Поля відповіді (`200 OK` — `SubtaskResponse`):** оновлене підзавдання (`id`, `task_id`, `title`, `is_completed: true`, `position`, `created_at`, `updated_at`).

### 6.10 `DELETE /api/v1/tasks/{task_id}/subtasks/{subtask_id}`
- **Доступ:** User JWT. Path: `task_id`, `subtask_id`. Тіло відсутнє.
- **Поля відповіді (`204 No Content`):** тіло порожнє.

---

## 7. Intents & Voice LLM (3 ендпоінти)

### 7.1 `POST /api/v1/voice/structure`
- **Доступ:** User JWT.
- **Пояснення:** Приймає лише текст транскрипту (`BR-C-04`), структурує намір через LLM (`GeminiLlmGateway` або fallback без API-ключа) та створює пропозицію в статусі `pending` (TTL 24 год), **не** змінюючи таблицю `tasks` напряму (`BR-C-01`).
- **Приклад JSON:**
```json
{
  "transcript": "Завтра о 14:00 підготувати презентацію до курсу",
  "active_profile_id": null
}
```
- **Поля відповіді (`201 Created` — `VoiceStructureResponse`):**
  - **`intent`** *(object — `IntentResponse`)* — зафіксований намір у журналі:
    - **`intent.id`** *(UUID)*, **`intent.user_id`** *(UUID)*;
    - **`intent.intent_type`** *(enum: `create_task` | `update_task` | `reschedule_task` | `complete_task` | `delete_task` | `switch_profile`)* — розпізнаний тип дії;
    - **`intent.source`** *(enum)* — завжди `"voice"`;
    - **`intent.raw_input`** *(string | null)* — текст транскрипту (буде `null`, якщо у користувача `transcript_retention_days == 0`);
    - **`intent.structured_payload`** *(object)* — структуровані LLM поля майбутньої задачі;
    - **`intent.target_task_id`**, **`intent.target_profile_id`** *(UUID | null)* — знайдені цільове завдання (для оновлень) та профіль;
    - **`intent.requires_approval`** *(boolean)* — завжди `true` для голосу;
    - **`intent.execution_status`** *(enum: `received` | `applied_directly` | `proposal_created` | `rejected` | `failed`)* — для голосу `"proposal_created"`;
    - **`intent.error_message`** *(string | null)*, **`intent.created_at`** *(datetime, UTC)*.
  - **`proposal`** *(object — `ChangeProposalResponse`)* — створена пропозиція для погодження (повний опис полів див. у п. 8.2); її **`proposal.id`** потрібен для `/approve` або `/reject`.
  - **`llm_status`** *(enum: `"success"` | `"fallback"` | `"quota_exceeded"` | `"error"`)* — реальний результат звернення до Gemini (`"fallback"`, якщо локально не заданий `GEMINI_API_KEY`).
  - **`llm_model`** *(string)* — використана модель (напр. `gemini-3.5-flash-lite` / `gemini-3.1-flash-lite` або fallback-режим).
  - **`uncertain_fields`** *(array[string])* — перелік полів із `confidence < 0.7`, які обов’язково треба підтвердити або виправити при погодженні (`BR-I-01`).
- **Перевірки помилок:** перевищення 30 запитів/міс на тарифі Free → `429 LLM_QUOTA_EXCEEDED`.

### 7.2 `GET /api/v1/intents`
- **Доступ:** User JWT. Query-фільтри (опційні): `intent_type`, `source`, `limit`, `offset`.
- **Поля відповіді (`200 OK` — `PaginatedResponse[IntentResponse]`):** `{items, total, limit, offset}`, де кожен елемент — `IntentResponse` (усі поля див. у п. 7.1).

### 7.3 `POST /api/v1/intents`
- **Доступ:** User JWT.
- **Пояснення:** Уніфікований конвеєр намірів (`MF-3`): `switch_profile` спрацьовує одразу (`BR-A-02`), ручні дії `web`/`mobile` виконуються одразу, а будь-які зміни задач із `voice`/`device`/`sync` створюють `Pending ChangeProposal` (`BR-C-01`).
- **Приклад JSON (тест `BR-I-01` через `source: "voice"`):**
```json
{
  "intent_type": "create_task",
  "source": "voice",
  "raw_input": "Купити каву",
  "payload": {
    "title": "Купити каву",
    "priority": "medium"
  },
  "target_task_id": null,
  "target_profile_id": null,
  "field_confidences": {
    "title": 0.92,
    "due_at": 0.45
  }
}
```
- **Поля відповіді (`201 Created` — `SubmitIntentResponse`):**
  - **`intent`** *(object — `IntentResponse`)* — збережений намір (`execution_status`: `"proposal_created"` або `"applied_directly"`);
  - **`proposal`** *(object `ChangeProposalResponse` | null)* — створена пропозиція (заповнена, коли `source` вимагає погодження, інакше `null`);
  - **`task`** *(object `TaskResponse` | null)* — створене/оновлене завдання (якщо ручна дія виконалась одразу, інакше `null`);
  - **`active_profile_id`** *(UUID | null)* — ID щойно активованого профілю (заповнюється при `intent_type: "switch_profile"`).

---

## 8. Change Proposals — Approval Workflow (4 ендпоінти)

> **Зверни увагу (`BR-F-03`):** Ендпоінта `DELETE /api/v1/proposals/{id}` **навмисно не існує** — журнал погоджень незмінний, спроба DELETE повертає `405 Method Not Allowed`.

### 8.1 `GET /api/v1/proposals`
- **Доступ:** User JWT. Query-фільтри (опційні): `status`, `source`, `from_date`, `to_date`, `search`, `limit`, `offset`.
- **Поля відповіді (`200 OK` — `PaginatedResponse[ChangeProposalResponse]`):** `{items, total, limit, offset}`, де кожен елемент — `ChangeProposalResponse` (повний опис полів у п. 8.2). Прострочені понад 24 год пропозиції автоматично переходять у `"expired"` (`BR-C-03`).

### 8.2 `GET /api/v1/proposals/{proposal_id}`
- **Доступ:** User JWT. Path: `proposal_id`.
- **Поля відповіді (`200 OK` — `ChangeProposalResponse`):**
  - **`id`** *(UUID)* — ідентифікатор пропозиції (`proposal_id`);
  - **`user_id`** *(UUID)* — власник;
  - **`intent_id`** *(UUID)* — посилання на початковий намір;
  - **`target_task_id`** *(UUID | null)* — цільова задача (`null` для новостворюваної задачі до моменту `/approve`);
  - **`target_task_version`** *(integer | null)* — очікувана версія задачі на момент створення пропозиції (`BR-A-01`);
  - **`source`** *(enum: `voice` | `device` | `web` | `mobile` | `sync`)* — канал походження змін;
  - **`intent_type`** *(enum)* — тип дії (`create_task`, `update_task`, тощо);
  - **`original_request_text`** *(string | null)* — вихідний текст запиту / опису конфлікту;
  - **`previous_payload`** *(object | null)* — знімок стану задачі ДО змін (`null` для `create_task`);
  - **`proposed_payload`** *(object)* — запропоновані поля змін;
  - **`applied_payload`** *(object | null)* — фактично застосовані поля ПІСЛЯ `/approve` (з урахуванням правок `overrides`);
  - **`field_confidences`** *(dict[string, float])* — мапа оцінок впевненості по полях (`0.0..1.0`);
  - **`uncertain_fields`** *(array[string])* — поля з оцінкою `< 0.7`, які блокують погодження без явного підтвердження (`BR-I-01`);
  - **`status`** *(enum: `"pending"` | `"approved"` | `"applied"` | `"rejected"` | `"expired"` | `"conflicted"`)* — поточний стан життєвого циклу;
  - **`decided_by_user_id`** *(UUID | null)* — хто ухвалив рішення;
  - **`decided_at`** *(datetime | null, UTC)* — час рішення;
  - **`decision_reason`** *(string | null)* — коментар при затвердженні або відхиленні;
  - **`expires_at`** *(datetime, UTC)* — кінцевий термін дії (`created_at + 24h`);
  - **`supersedes_proposal_id`** *(UUID | null)* — посилання на попередню конфліктну пропозицію, якщо цю створено як актуальне продовження;
  - **`created_at`**, **`updated_at`** *(datetime, UTC)*.

### 8.3 `POST /api/v1/proposals/{proposal_id}/approve`
- **Доступ:** User JWT. Path: `proposal_id`.
- **Як тестувати:**
  - Для тесту `BR-I-01` спершу відправ `{}` — отримаєш `422 UNCERTAIN_FIELDS_UNCONFIRMED` зі списком `unconfirmed_fields`.
  - Потім підтвердь або перевизнач сумнівні поля:
```json
{
  "overrides": {
    "title": "Підготувати презентацію (підтверджено)",
    "priority": "high"
  },
  "confirmed_uncertain_fields": ["due_at", "title"],
  "decision_reason": "Перевірив і погодив"
}
```
- **Поля відповіді (`200 OK` — `ApproveProposalResponse`):**
  - **`proposal`** *(object — `ChangeProposalResponse`)* — пропозиція зі **`status: "applied"`**, заповненим **`applied_payload`**, `decided_by_user_id`, `decided_at`, `decision_reason`;
  - **`task`** *(object `TaskResponse` | null)* — створене/оновлене/завершене/видалене завдання з новою `version` та обчисленим `reminder_at`;
  - **`next_recurring_task`** *(object `TaskResponse` | null)* — наступний екземпляр задачі, якщо затверджена пропозиція завершувала повторювану задачу (`recurrence_rule`).
- **Перевірки помилок:** після 24 год → `410 PROPOSAL_EXPIRED`; якщо задача змінилась у БД → `409 OPTIMISTIC_LOCK_CONFLICT` + створюється `followup_proposal_id`.

### 8.4 `POST /api/v1/proposals/{proposal_id}/reject`
- **Доступ:** User JWT. Path: `proposal_id`.
- **Приклад JSON:**
```json
{
  "reason": "Неактуально"
}
```
- **Поля відповіді (`200 OK` — `ChangeProposalResponse`):** пропозиція зі **`status: "rejected"`**, `decided_by_user_id`, `decided_at` і `decision_reason: "Неактуально"`. Повторна дія над нею → `409 INVALID_PROPOSAL_TRANSITION`.

---

## 9. Offline Synchronization (1 ендпоінт)

### 9.1 `POST /api/v1/sync/outbox`
- **Доступ:** User JWT.
- **Пояснення:** Хронологічна (`client_timestamp`, `client_sequence`) синхронізація черги офлайн-операцій (`MF-17`, `BR-A-03`). При розбіжності `base_version` на телефоні й `task.version` на сервері створює `Pending ChangeProposal` замість сліпого перезапису (`BR-I-02`).
- **Приклад JSON:**
```json
{
  "operations": [
    {
      "operation_id": "11111111-1111-4111-8111-111111111111",
      "intent_type": "create_task",
      "task_id": "22222222-2222-4222-8222-222222222222",
      "base_version": null,
      "payload": {
        "title": "Офлайн-завдання з Android",
        "priority": "medium"
      },
      "client_timestamp": "2026-11-28T06:00:00Z",
      "client_sequence": 1
    }
  ]
}
```
- **Поля відповіді (`200 OK` — `SyncOutboxResponse`):**
  - **`processed`** *(integer)* — загальна кількість оброблених операцій у пачці;
  - **`applied`** *(integer)* — кількість операцій, застосованих одразу (включно з ідемпотентним повтором `create_task`);
  - **`conflicts`** *(integer)* — кількість операцій, для яких виник конфлікт версій (`BR-I-02`);
  - **`results`** *(array[`SyncOperationResultItem`])* — поопераційний звіт:
    - **`results[].operation_id`** *(UUID)* — ID операції з запиту клієнта;
    - **`results[].status`** *(string: `"applied"` | `"conflict_proposal_created"` | `"skipped_not_found"`)* — підсумок обробки;
    - **`results[].task_id`** *(UUID | null)* — ID створеного або цільового завдання;
    - **`results[].new_version`** *(integer | null)* — актуальна версія завдання на сервері після синхронізації;
    - **`results[].proposal_id`** *(UUID | null)* — ID створеної `pending`-пропозиції при конфлікті версій (`status == "conflict_proposal_created"`);
    - **`results[].detail`** *(string | null)* — додаткове пояснення (напр. про ідемпотентність або конфлікт `BR-I-02`).

---

## 10. Events & IoT Context Stream (3 ендпоінти)

> Маршрути `POST /events/context` та `POST /events/context/batch` приймають **як `Device Token` (`ctx_dev_...`), так і `User JWT`**.

### 10.1 `POST /api/v1/events/context`
- **Доступ:** `Device Token (context:write)` або `User JWT`.
- **Пояснення:** Ідемпотентний прийом події контексту за `event_id` (`BR-F-04`) з миттєвим перемиканням профілю (`BR-A-02`) або виведенням відсутності за низькою освітленістю + простоєм (`BR-I-03`).
- **Приклад JSON (надішли двічі з однаковим `event_id`, щоб побачити `201` → `200`):**
```json
{
  "event_id": "33333333-3333-4333-8333-333333333333",
  "event_type": "context.profile_switched",
  "source": "device",
  "occurred_at": "2026-11-28T06:15:00Z",
  "sequence_number": 10,
  "payload": {
    "button_number": 2
  }
}
```
- **Поля відповіді (`201 Created` вперше / `200 OK` при дублі — `ContextEventIngestionResponse`):**
  - **`event`** *(object — `DomainEventResponse`)* — збережений запис події:
    - **`event.id`** *(UUID)* — ідентифікатор події (збігається з `event_id`);
    - **`event.user_id`** *(UUID)* — власник;
    - **`event.device_id`** *(UUID | null)* — ID ESP32 (якщо надіслано через `Device Token`, інакше `null`);
    - **`event.category`** *(enum: `"user"` | `"context"` | `"command"`)* — категорія (тут `"context"`);
    - **`event.event_type`** *(string)* — тип події (`context.profile_switched` тощо);
    - **`event.source`** *(enum)* — джерело (`device`, `mobile`, `web`, ...);
    - **`event.sequence_number`** *(integer | null)* — апаратний порядковий номер пакета;
    - **`event.payload`** *(object)* — довільні JSON-дані датчиків/кнопки;
    - **`event.occurred_at`** *(datetime, UTC)* — коли подія сталася на пристрої;
    - **`event.received_at`** *(datetime, UTC)* — коли сервер прийняв подію;
    - **`event.archived_at`** *(datetime | null)* — дата архівації (`null` для актуальних подій);
  - **`deduplicated`** *(boolean)* — `false` при першому записі (`201 Created`), `true` при повторному надходженні того ж `event_id` (`200 OK`);
  - **`active_profile_id`** *(UUID | null)* — поточний активний контекстний профіль користувача після обробки події;
  - **`presence_inferred`** *(boolean | null)* — виведений стан присутності (`true` при натисканні кнопки/виявленні руху, `false` при втраті присутності чи спрацюванні `BR-I-03`).

### 10.2 `POST /api/v1/events/context/batch`
- **Доступ:** `Device Token (context:write)` або `User JWT`.
- **Пояснення:** Пакетний прийом буфера з флеш-пам’яті ESP32 (до 200 подій) із сортуванням за `sequence_number` (`BR-A-03`).
- **Приклад JSON:**
```json
{
  "events": [
    {
      "event_id": "44444444-4444-4444-8444-444444444444",
      "event_type": "context.light_changed",
      "source": "device",
      "occurred_at": "2026-11-28T06:20:00Z",
      "sequence_number": 12,
      "payload": {"lux": 10.0, "inactive_minutes": 20}
    },
    {
      "event_id": "55555555-5555-4555-8555-555555555555",
      "event_type": "context.presence_detected",
      "source": "device",
      "occurred_at": "2026-11-28T06:18:00Z",
      "sequence_number": 11,
      "payload": {"sensor": "capacitive"}
    }
  ]
}
```
- **Поля відповіді (`200 OK` — `ContextEventBatchResponse`):**
  - **`total_received`** *(integer)* — усього подій отримано в запиті;
  - **`newly_stored`** *(integer)* — скільки з них збережено вперше;
  - **`deduplicated`** *(integer)* — скільки було дублів за `event_id`;
  - **`results`** *(array[`ContextEventIngestionResponse`])* — детальний статус по кожній події у порядку її `sequence_number` (поля див. у п. 10.1).

### 10.3 `GET /api/v1/events`
- **Доступ:** User JWT (не `Device Token`).
- **Query-фільтри (опційні):** `category` (`user`/`context`/`command`), `event_type`, `from_date`, `to_date`, `limit`, `offset`.
- **Поля відповіді (`200 OK` — `PaginatedResponse[DomainEventResponse]`):** `{items, total, limit, offset}`, де кожен елемент — `DomainEventResponse` (поля див. у п. 10.1).

---

## 11. Analytics & Batch Aggregates (2 ендпоінти)

### 11.1 `POST /api/v1/analytics/recalculate`
- **Доступ:** User JWT.
- **Пояснення:** Перераховує добові (`daily`) або тижневі (`weekly`) агрегати по кожному профілю окремо та загалом по користувачу (`profile_id: null`).
- **Приклад JSON:**
```json
{
  "period_type": "daily",
  "period_start": "2026-11-28"
}
```
- **Поля відповіді (`200 OK` — `list[ExecutionAggregateResponse]`):** масив розрахованих агрегатів (1 запис на кожен профіль + 1 загальний підсумок), у кожному об’єкті:
  - **`id`** *(UUID)* — ідентифікатор агрегату;
  - **`user_id`** *(UUID)* — власник;
  - **`profile_id`** *(UUID | null)* — ID конкретного профілю або **`null`** для сумарного агрегату по всьому користувачу;
  - **`period_type`** *(enum: `"daily"` | `"weekly"`)* — гранулярність періоду;
  - **`period_start`**, **`period_end`** *(date `YYYY-MM-DD`)* — календарні межі розрахункового вікна;
  - **`tasks_created`** *(integer)* — задач створено за період;
  - **`tasks_completed`** *(integer)* — задач завершено (`done`) за період;
  - **`tasks_with_deadline`** *(integer)* — задач із дедлайном `due_at` у цьому періоді (знаменник формули `BR-COMP-03`);
  - **`tasks_completed_on_time`** *(integer)* — із них виконано не пізніше `due_at` (чисельник `BR-COMP-03`);
  - **`on_time_rate_pct`** *(string / decimal | null)* — відсоток вчасного виконання від `0.00` до `100.00` (або `null`, якщо `tasks_with_deadline == 0`);
  - **`profile_duration_seconds`** *(integer)* — сумарний час активності профілю в секундах за інтервалами `BR-COMP-02`;
  - **`proposals_total`** *(integer)* — пропозицій змін створено за період;
  - **`proposals_approved`** *(integer)* — схвалено/застосовано пропозицій;
  - **`proposals_rejected`** *(integer)* — відхилено пропозицій;
  - **`avg_approval_seconds`** *(number | null)* — середній час ухвалення рішення по пропозиціях у секундах (або `null`, якщо рішень ще не було);
  - **`calculated_at`** *(datetime, UTC)* — час останнього перерахунку.

### 11.2 `GET /api/v1/analytics/aggregates`
- **Доступ:** User JWT.
- **Query-фільтри (опційні):** `period_type` (`daily`/`weekly`), `profile_id`, `from_date` (`YYYY-MM-DD`), `to_date` (`YYYY-MM-DD`).
- **Поля відповіді (`200 OK` — `list[ExecutionAggregateResponse]`):** список збережених агрегатів із тими самими полями, що й у п. 11.1.

---

## 12. Administration — No Private Task Access (16 ендпоінтів)

> **Як протестувати адмін-ендпоінти:**
> 1. Звичайний користувач (`role: "user"`) отримує **`403 Forbidden`** на будь-якому `/admin/*`.
> 2. Підвищ акаунт у БД:
>    ```powershell
>    docker exec -it contexta_postgres psql -U contexta -d contexta -c "UPDATE users SET role = 'admin' WHERE email = 'admin@contexta.app';"
>    ```
> 3. Залогінься знову через `POST /api/v1/auth/login` і встав новий `access_token` у **Authorize**. Приватні тексти задач адміну тут недоступні!

### 12.1 `GET /api/v1/admin/health`
- **Доступ:** Admin JWT.
- **Поля відповіді (`200 OK` — `AdminHealthResponse`):**
  - **`status`** *(string)* — `"healthy"` (БД доступна) або `"degraded"`;
  - **`database_connected`** *(boolean)* — результат `SELECT 1` у PostgreSQL;
  - **`users_total`** *(integer)* — загальна кількість зареєстрованих користувачів;
  - **`devices_by_status`** *(dict[string, integer])* — лічильники ESP32 за статусами (напр. `{"active": 1, "blocked": 0, "revoked": 0}`);
  - **`events_total`** *(integer)* — усього подій у `domain_events`;
  - **`pending_proposals_total`** *(integer)* — кількість поточних пропозицій у статусі `pending` по системі;
  - **`llm_model`** *(string)* — сконфігурована назва моделі Gemini;
  - **`llm_configured`** *(boolean)* — `true`, якщо в `.env` заданий непустий `GEMINI_API_KEY`;
  - **`checked_at`** *(datetime, UTC)* — час перевірки.

### 12.2 `GET /api/v1/admin/users`
- **Доступ:** Admin JWT. Query: `limit`, `offset`.
- **Поля відповіді (`200 OK` — `PaginatedResponse[AdminUserMetadataResponse]`):** `{items, total, limit, offset}`, де кожен елемент містить виключно не-приватні метадані (без доступу до задач):
  - **`id`** *(UUID)*, **`email`** *(string)*, **`full_name`** *(string)*;
  - **`role`** *(enum: `"user"` | `"admin"`)*, **`subscription_tier`** *(enum: `"free"` | `"pro"`)*, **`is_active`** *(boolean)*;
  - **`locale`** *(string)*, **`timezone`** *(string)*;
  - **`device_count`** *(integer)* — кількість прив’язаних модулів ESP32 у цього користувача;
  - **`llm_calls_this_month`** *(integer)* — скільки LLM-запитів використав користувач у поточному місяці;
  - **`created_at`** *(datetime, UTC)*.

### 12.3 `PATCH /api/v1/admin/users/{user_id}/tier`
- **Доступ:** Admin JWT. Path: `user_id`.
- **Приклад JSON:**
```json
{
  "subscription_tier": "pro",
  "is_active": true
}
```
- **Поля відповіді (`200 OK` — `UserPublic`):** оновлена картка користувача (`id`, `email`, `full_name`, `role`, `subscription_tier`, `locale`, `timezone`, `transcript_retention_days`, `is_active`, `created_at`).

### 12.4 `GET /api/v1/admin/devices`
- **Доступ:** Admin JWT. Query (опційно): `status` (`active`/`blocked`/`revoked`), `limit`, `offset`.
- **Поля відповіді (`200 OK` — `PaginatedResponse[DeskDeviceResponse]`):** `{items, total, limit, offset}` із пристроями всіх користувачів (поля `DeskDeviceResponse` див. у п. 4.3).

### 12.5 `POST /api/v1/admin/devices/{device_id}/block`
- **Доступ:** Admin JWT. Path: `device_id`. Тіло відсутнє.
- **Поля відповіді (`200 OK` — `DeskDeviceResponse`):** заблокований модуль зі значенням **`status: "blocked"`** (його `device_token` негайно перестає прийматися API).

### 12.6 `GET /api/v1/admin/llm-usage`
- **Доступ:** Admin JWT. Query: `days` (`1..365`, за замовчуванням `30`).
- **Поля відповіді (`200 OK` — `AdminLlmUsageSummaryResponse`):**
  - **`window_days`** *(integer)* — тривалість вікна моніторингу в днях;
  - **`total_calls`** *(integer)* — сумарна кількість LLM-викликів за вікно;
  - **`active_users`** *(integer)* — кількість унікальних користувачів, які робили виклики;
  - **`total_input_tokens`**, **`total_output_tokens`** *(integer)* — витрата вхідних і вихідних токенів;
  - **`total_estimated_cost_usd`** *(number)* — орієнтовна загальна вартість у USD;
  - **`cost_per_active_user_usd`** *(number)* — середня вартість на 1 активного користувача (USD);
  - **`avg_latency_ms`** *(number)* — середня затримка LLM-запитів у мілісекундах;
  - **`bo5_budget_per_user_usd`** *(number)* — цільовий бюджет за бізнес-вимогою **BO-5** (`0.30` USD/користувач/місяць);
  - **`within_bo5_budget`** *(boolean)* — `true`, якщо `cost_per_active_user_usd <= bo5_budget_per_user_usd`.

### 12.7 `POST /api/v1/admin/events/archive`
- **Доступ:** Admin JWT. Тіло відсутнє.
- **Поля відповіді (`200 OK` — `AdminArchiveEventsResponse`):**
  - **`archived_events_count`** *(integer >= 0)* — кількість записів `domain_events` старших за налаштований поріг `event_archive_days` (типово `90` днів), яким проставлено `archived_at`. У таблиці `admin_audit_logs` фіксується запис `maintenance.events_archived`.

### 12.8 `PATCH /api/v1/admin/users/{user_id}/role`
- **Доступ:** Admin JWT. Path: `user_id`.
- **Пояснення:** Змінює RBAC-роль користувача (`user` ↔ `admin`) із захистом від самозниження (`409 SELF_ROLE_CHANGE_FORBIDDEN`) та зниження останнього активного адміна (`409 LAST_ADMIN_PROTECTED`).
- **Приклад JSON:**
```json
{
  "role": "admin",
  "reason": "Надання прав оператора підтримки"
}
```
- **Поля відповіді (`200 OK` — `UserPublic`):** оновлена картка користувача з новим значенням `role`.

### 12.9 `POST /api/v1/admin/users/{user_id}/force-logout`
- **Доступ:** Admin JWT. Path: `user_id`. Тіло опційне (`{"reason": "..."}`).
- **Пояснення:** Миттєво відкликає всі активні `refresh_tokens` користувача й записує `user.force_logout` в аудит.
- **Поля відповіді (`200 OK` — `AdminForceLogoutResponse`):**
  - **`user_id`** *(UUID)* — цільовий користувач;
  - **`revoked_sessions`** *(integer >= 0)* — кількість відкликаних refresh-сесій.

### 12.10 `POST /api/v1/admin/devices/{device_id}/unblock`
- **Доступ:** Admin JWT. Path: `device_id`. Тіло опційне (`{"reason": "..."}`).
- **Пояснення:** Повертає заблокований (`blocked`) ESP32 у статус `active`. Відкликані користувачем (`revoked`) модулі не можуть бути розблоковані (`409 DEVICE_REVOKED_REPAIR_REQUIRED`).
- **Поля відповіді (`200 OK` — `DeskDeviceResponse`):** об’єкт пристрою зі `status: "active"`.

### 12.11 `GET /api/v1/admin/settings`
- **Доступ:** Admin JWT.
- **Поля відповіді (`200 OK` — `list[AdminSystemSettingResponse]`):** масив усіх 7 динамічних параметрів бізнес-правил:
  - **`key`** *(string)* — ключ параметра (`llm_confidence_threshold`, `proposal_ttl_hours`, `free_max_profiles`, `free_monthly_llm_quota`, `max_devices_per_user`, `event_archive_days`, `monthly_cost_budget_per_user_usd`);
  - **`value`** — чинне значення (з БД або дефолт із конфігурації);
  - **`default_value`** — початкове значення з `.env` / `Settings`;
  - **`is_overridden`** *(boolean)* — чи перевизначено параметр у таблиці `system_settings`;
  - **`value_type`** (`"int"` | `"float"`), **`min_value`**, **`max_value`**, **`description`**, **`updated_by_user_id`**, **`updated_at`**.

### 12.12 `PATCH /api/v1/admin/settings/{key}`
- **Доступ:** Admin JWT. Path: `key`.
- **Приклад JSON:**
```json
{
  "value": 3,
  "reason": "Підвищення ліміту профілів для Free-користувачів"
}
```
- **Поля відповіді (`200 OK` — `AdminSystemSettingResponse`):** оновлений параметр з `is_overridden: true` (поза межами `min_value..max_value` чи невірний тип → `422 INVALID_SETTING_VALUE`, невідомий ключ → `404`).

### 12.13 `GET /api/v1/admin/activity`
- **Доступ:** Admin JWT. Query: `days` (`1..90`, типово `7`).
- **Пояснення:** Агрегований моніторинг активності платформи без доступу до приватних текстів задач і транскриптів.
- **Поля відповіді (`200 OK` — `AdminActivitySummaryResponse`):**
  - **`window_days`**, **`since`** *(datetime, UTC)*;
  - **`total_events`**, **`active_users_count`**, **`active_devices_count`** *(integer)*;
  - **`events_by_category`** *(dict[string, int])*, **`top_event_types`** *(array[{event_type, count}])*;
  - **`intents_by_source`**, **`intents_by_status`**, **`proposals_by_status`** *(dict[string, int])*;
  - **`proposal_approval_rate_pct`**, **`proposal_conflict_rate_pct`**, **`proposal_expiration_rate_pct`** *(number | null)*.

### 12.14 `GET /api/v1/admin/audit-logs`
- **Доступ:** Admin JWT. Query (опційні): `action`, `target_type`, `admin_user_id`, `from_date`, `to_date`, `limit`, `offset`.
- **Поля відповіді (`200 OK` — `PaginatedResponse[AdminAuditLogResponse]`):** `{items, total, limit, offset}`, де кожен запис `AdminAuditLogResponse` містить `id`, `admin_user_id`, `action`, `target_type`, `target_id`, `old_value`, `new_value`, `reason`, `request_id`, `created_at`.

### 12.15 `GET /api/v1/admin/llm-logs`
- **Доступ:** Admin JWT. Query (опційні): `status` (`success`/`fallback`/`quota_exceeded`/`error`), `days` (`1..365`), `limit`, `offset`.
- **Поля відповіді (`200 OK` — `PaginatedResponse[AdminLlmLogItemResponse]`):** операційні логи викликів LLM без текстів транскриптів (`id`, `user_id`, `intent_id`, `provider`, `model_name`, `prompt_version`, `status`, `input_tokens`, `output_tokens`, `latency_ms`, `estimated_cost_usd`, `created_at`).

### 12.16 `POST /api/v1/admin/maintenance/run`
- **Доступ:** Admin JWT.
- **Приклад JSON:**
```json
{
  "jobs": ["all"]
}
```
- **Пояснення:** Запускає регламентне обслуговування (підтримуються `expire_proposals`, `scrub_transcripts`, `archive_events`, `recalculate_aggregates`, або `all`) та записує підсумок до `admin_audit_logs`.
- **Поля відповіді (`200 OK` — `AdminMaintenanceRunResponse`):**
  - **`executed_jobs`** *(array[string])* — виконані задачі;
  - **`expired_proposals_count`**, **`scrubbed_intents_count`**, **`scrubbed_proposals_count`**, **`archived_events_count`**, **`recalculated_users_count`**, **`recalculated_aggregates_count`** *(integer)*;
  - **`executed_at`** *(datetime, UTC)*.
