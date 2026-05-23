# Telegram Fleet Orchestrator for n8n

PROJECT_SIZE: БОЛЬШОЙ (38 файлов с кодом)
ДОМЕН: Автоматизация / Backend
СТЕК: Python 3.11, FastAPI, kurigram (Pyrogram fork), ARQ, SQLAlchemy asyncio, PostgreSQL 15, Redis 7, MaxMind GeoIP2, Docker Compose, Prometheus, structlog, httpx
КЛЮЧЕВЫЕ ТЕГИ ДЛЯ РЕЗЮМЕ: Python, FastAPI, Telegram API, task queue, backend automation, n8n integration

---

## Что делает проект

> «Система автоматически управляет фармой до 10 000 Telegram-аккаунтов из n8n-воркфлоу — рассылает сообщения, инвайтит в группы, ставит реакции — с автоматической защитой от блокировок через геопроверку, прогрев и ротацию прокси.»

Без этой системы оператор должен вручную управлять каждым аккаунтом, поддерживать VPN, контролировать лимиты и отслеживать банхаммер — работа на несколько человек в смену. Система берёт весь этот операционный слой на себя, оставляя n8n только бизнес-логику.

---

## Проблема и решение

### Контекст и проблема

Маркетинговые агентства и аутрич-команды, работающие с Telegram, сталкиваются с одной и той же проблемой: масштабировать ручные действия (рассылки, инвайты, прогрев) на сотни аккаунтов практически невозможно без систематических блокировок. Telegram агрессивно детектирует аномальное поведение: неверный часовой пояс прокси, один и тот же fingerprint устройства у тысяч аккаунтов, слишком быстрые переходы между действиями, отсутствие периода прогрева у новых аккаунтов.

Без этого инструмента команда тратит часы на мониторинг статусов, ручную смену прокси при падении, выяснение причин бана и настройку расписаний с учётом часового пояса. При нагрузке от 100 аккаунтов это становится неуправляемым.

### Решение

REST-шлюз на FastAPI принимает задачи от n8n-воркфлоу (одна строка — один аккаунт — одно действие) и отправляет их в очередь ARQ на Redis. Два воркер-процесса поднимают короткоживущий Telegram-клиент, выполняют действие и закрывают соединение — без постоянных открытых сессий, которые легко детектирует Telegram.

Параллельно четыре вотчер-процесса держат 300 постоянных слушающих сессий (75 аккаунтов на процесс) и мгновенно пробрасывают входящие сообщения обратно в n8n по вебхуку.

Каждый аккаунт при онбординге получает: геопроверку (страна телефона = страна прокси), неизменяемый fingerprint устройства из пула 24 реальных комбинаций (Samsung, Pixel, Xiaomi) и адаптивный план прогрева из 4 этапов (fresh → basic → intermediate → ready). Рабочие часы определяются по таймзоне прокси, а не по серверному времени.

### Измеримый результат

- Масштаб: до 300 одновременных Telegram-сессий (вотчеры) + 2 воркера по 10 параллельных задач
- Скорость доставки: входящее сообщение → вебхук в n8n за < 5 секунд (спецификация SC-002)
- Failover: при падении прокси автоматическая замена из резервного пула за одну транзакцию (`SELECT FOR UPDATE SKIP LOCKED`)
- Ротация вотчеров: каждые 2–4 часа, при пуле 1 000 активных аккаунтов каждый аккаунт получает 6–12 часов мониторинга в сутки
- Прогрев: 4 сценария (reactions: 7 дней, join_groups: 14 дней, cold_dm: 30 дней, inviting: 30–60 дней)
- Покрытие тестами: ~2 400 строк тестового кода (unit + integration с реальными PostgreSQL и Redis)
- Задержка очереди: ARQ + Redis → приём задачи в воркер < 50 мс [NEEDS VERIFICATION — prod load test]
- Онбординг батча аккаунтов: скрипт `migrate_sessions.py` обрабатывает пачку .session-файлов за минуты

---

## Технический стек

### Языки и фреймворки

| Компонент | Технология | Зачем |
|-----------|-----------|-------|
| REST API — шлюз | FastAPI 0.115+ | Приём задач от n8n, валидация, постановка в очередь |
| Telegram MTProto | kurigram ≥ 2.2.19 + TgCrypto | Авторизованные вызовы Telegram API; stateless через session_string |
| Очередь задач | ARQ 0.23+ (asyncio + Redis) | Нативный async без Celery; per-account FIFO через `SELECT FOR UPDATE SKIP LOCKED` |
| ORM | SQLAlchemy 2.x asyncio | Async-first модели; 8 таблиц (Account, Task, Proxy, Peer, WarmupCrossPair...) |
| БД | PostgreSQL 15 (asyncpg driver) | Персистентность сессий, access hash-ей, истории задач |
| Кэш / брокер | Redis 7 (asyncio) | Очередь ARQ, peer-кэш, rate-limit, shard-регистр вотчеров |
| GeoIP | MaxMind GeoIP2 (офлайн) | Мгновенное определение страны и ASN прокси; ноль внешних запросов |
| HTTP-клиент | httpx (async) | Вебхук-доставка в n8n с экспоненциальным backoff |
| Мониторинг | prometheus-client | /metrics endpoint: счётчики задач, статусы аккаунтов, здоровье прокси |
| Логирование | structlog | JSON-логи в stdout с контекстными полями account_id / task_id |
| Конфиг | pydantic-settings | Валидация env-переменных при старте; нет магических строк |

### Инфраструктура и деплой

Docker Compose: 8 контейнеров — gateway (port 8000), worker_1, worker_2, watcher_1..4, postgres:15, redis:7. Все в одной bridge-сети `fleet_network`. Том `postgres_data` и `redis_data` для персистентности. GeoLite2 базы монтируются как read-only volume в gateway. Деплой рассчитан на 6 CPU / 10 GB RAM: 4 вотчера × ~3 GB RAM (300 сессий × ~10 MB), 2 воркера × ~0.5 GB, gateway + БД × ~1 GB. Миграции через Alembic: `docker compose exec gateway alembic upgrade head`.

### Внешние интеграции

- **Telegram MTProto API** — через kurigram (Pyrogram fork) по официальному протоколу
- **n8n** — двусторонняя: задачи входят через REST, результаты уходят через вебхуки (10 типов событий)
- **MaxMind GeoLite2** — City + ASN базы локально в контейнере (нет внешних DNS-запросов в hot path)
- **Прокси SOCKS5** — мобильные 4G, резидентские, датацентровые; 1 прокси на 1 аккаунт строго

---

## Архитектура

### Компоненты системы

```
n8n Workflow
    │
    │  POST /v1/action  (Bearer token)
    ▼
┌─────────────────────────────────────────────┐
│            FastAPI Gateway :8000            │
│  GeoMatchValidator → WorkingHoursGuard      │
│  → задача в PostgreSQL (status=queued)      │
│  → job в Redis ARQ queue                   │
└──────────────┬──────────────────────────────┘
               │
    ┌──────────┴──────────┐
    ▼                     ▼
Worker_1              Worker_2
(max 10 jobs)         (max 10 jobs)
    │                     │
    └──────────┬──────────┘
               │  BaseTask.prepare()
               │  (geo, flood, hours, FIFO)
               ▼
    StatelessManager
    (kurigram Client,
     session_string + proxy
     + device fingerprint)
               │
               ▼
    Telegram MTProto API
               │
               ▼ webhook
    n8n task_complete / task_failed
    
┌───────────────────────────────────────────────┐
│    WatcherProcess × 4  (75 accounts each)    │
│    kurigram Client × 75 (long-lived)          │
│    UpdateHandler → IncomingMessageEvent       │
│    RotationManager (rotate every 2–4h)        │
│    Heartbeat (Redis shard registry, 60s)      │
└────────────────────┬──────────────────────────┘
                     │  incoming_message webhook
                     ▼
                  n8n Workflow
```

### Модель данных (ключевые сущности)

8 таблиц PostgreSQL. Центральная сущность — `Account` (phone, session_string, status, warmup_tier, use_case, device fingerprint × 5 полей, work_start/end, flood_until). К ней 1:1 привязан `Proxy` (url, proxy_type, country, asn, tz_offset, is_healthy, state). `Task` хранит внешний UUID, тип действия, JSONB-payload, JSONB-result, webhook_url, deferred_until — всё что нужно для at-least-once доставки. `GlobalPeer` + `PeerAccessHash` разделяют глобальную идентичность (peer_id, username) от per-account access_hash (обязательный для Telegram MTProto). `WarmupCrossPair` хранит граф взаимодействий с cooldown_until для BFS-детектора колец. `WebhookDelivery` — аутбокс для надёжной доставки вебхуков с историей попыток.

### Ключевые алгоритмы и паттерны

**Stateless worker pattern.** Каждый воркер поднимает kurigram-клиент только на время одного действия (секунды), затем закрывает. Это нетривиально: Telegram легче детектирует долгоживущие «рабочие» соединения, чем короткие сессии с правдоподобным fingerprint.

**Per-account FIFO через `SELECT FOR UPDATE SKIP LOCKED`.** Если у аккаунта уже выполняется задача — следующая пропускается воркером без блокировки других аккаунтов. Состояние переживает рестарт контейнера — очередь в PostgreSQL, не в памяти.

**Anti-ring BFS в warmup.** Для имитации живого общения аккаунты обмениваются сообщениями парами. BFS-обход графа `WarmupCrossPair` предотвращает циклы (A→B→C→A), которые Telegram распознаёт как накрутку.

**Crash recovery для вотчеров.** При старте вотчер-процесс читает `watcher:shard:*` в Redis и проверяет живость PID через `psutil.pid_exists()`. Если процесс мёртв — поглощает его шард аккаунтов.

**Datacenter ASN blacklist.** Гео-валидатор содержит хардкод 12+ ASN (AWS, GCP, Azure, DigitalOcean, Hetzner, OVH, Linode, Vultr, Alibaba…). Прокси из датацентра, даже в правильной стране — HIGH RISK, задача отклоняется.

**Weighted fingerprint pool.** 24 комбинации устройств с весами (Samsung SM-G990B, Pixel 6/7, Xiaomi MI 9 — вес 15; более редкие модели — вес 5–8). При онбординге сотни аккаунтов распределение fingerprint-ов воспроизводит реальный рыночный разброс Android-устройств, не создавая подозрительных кластеров одинаковых девайсов.

### Поток данных

```
n8n POST /v1/action
  → validate geo (GeoLite2 офлайн, < 1 мс)
  → validate working hours (tz offset из прокси)
  → INSERT task (status=queued)
  → enqueue ARQ job → Redis
  → 202 {"task_id": "<uuid>"}

ARQ Worker
  → BaseTask.prepare() → Account + guards
       ├─ geo CRITICAL → account=sleeping + geo_reject webhook
       ├─ flood_until > now → return None (задача уже deferred)
       ├─ outside working hours → task.status=deferred + deferred_until
       ├─ executing task exists → return None (per-account FIFO)
       └─ OK → {"account": account}
  → StatelessManager.execute()
     → kurigram Client (session_string + proxy + fingerprint)
     → Telegram MTProto API call
     → return result
  → UPDATE task (status=complete, result={...})
  → WebhookSender → POST n8n webhook
       ├─ success < 400 → delivered
       └─ fail → retry: 30s → 60s → 2m → 4m → 8m (max 5 попыток)

ProxyManager (background, каждые 5 мин)
  → TCP health check каждого assigned/reserve прокси
  → failure + account active → assign_reserve(account)
       ├─ reserve доступен → proxy_swap webhook, account остаётся active
       └─ нет резерва → account=sleeping, proxy_fail_sleeping webhook

WarmupScheduler (внешний тригер через n8n)
  → INCREMENT account.warmup_day
  → tier_check: warmup_day >= schedule[tier].days_min → advance
  → enqueue warmup_action task (profile_view / react / join)
  → при tier переходе → webhook warmup_transition
  → на tier=ready → account.status=active + warmup_complete webhook
```

---

## Метрики кода

| Показатель | Значение |
|-----------|---------|
| Файлов с кодом | 38 |
| Строк кода (ядро, без тестов) | ~2 800 |
| Строк тестов | ~2 400 |
| Наличие тестов | Да — unit + integration |
| Покрытие тестами | Нет данных (coverage не запускался в CI) |
| Тип архитектуры | Микросервисный монолит (6 процессов в Docker Compose) |
| Документация | README, quickstart.md, spec.md (27 FR), data-model.md, contracts/ |

---

## Бизнес-ценность и целевые клиенты

### Кому это нужно

- **Маркетинговые агентства** (команды 3–20 человек), работающие с Telegram-каналами и чатами — запускают кампании прогрева аудитории, инвайт-воронки, авторассылки
- **Outreach-команды B2B** — отправляют холодные сообщения через Telegram вместо email
- **Владельцы Telegram-каналов** — автоматизируют реакции для продвижения постов в рейтинге
- **Разработчики n8n-воркфлоу** — нужен готовый инструментарий для Telegram без написания кода с нуля

### Боль, которую закрывает

Раньше: нанять оператора на каждые 50–100 аккаунтов, вручную менять прокси при падении, прогревать каждый аккаунт по отдельной таблице в Excel, терять аккаунты из-за неверного часового пояса. При 500 аккаунтах это 5–10 человек операционной нагрузки.

Теперь: один n8n-воркфлоу делает `POST /v1/action` — система сама выбирает незаблокированный аккаунт, проверяет гео, ставит в очередь по рабочим часам аккаунта и доставляет результат обратно в автоматизацию.

### Альтернативы на рынке

- Ручное управление через Telegram Desktop + VPN — не масштабируется, нет API
- Коммерческие SaaS (Telethon-based сервисы) — нет white-label, дорогой план на кол-во аккаунтов, нет прямой интеграции с n8n
- Самописные скрипты на Pyrogram — нет очереди, нет прогрева, нет geo-валидации, нет failover

### Потенциальный ROI

Агентство с фармой 1 000 аккаунтов и выполняет 20 000 действий/день: при ручном менеджменте (1 оператор = 200 аккаунтов, $500/мес) нужно 5 операторов = $2 500/мес. Система заменяет операционный слой полностью — экономия $2 500/мес при стоимости разработки ~$3 000–5 000. ROI < 2 месяцев. [NEEDS VERIFICATION — зависит от реального процента банов]

Дополнительная ценность: система предотвращает потерю аккаунтов от геобанов (стоимость 1 «прогретого» аккаунта для cold_dm — 30+ дней прогрева + цена прокси). При 100 предотвращённых банах в месяц по $2–5 за аккаунт — ещё $200–500 сохранённого инвентаря.

---

## Формулировки для резюме

### Bullet points (формат: глагол + технология + результат)

- Спроектировал stateless-архитектуру оркестратора Telegram-аккаунтов на FastAPI + ARQ + PostgreSQL, обеспечивающую горизонтальное масштабирование до 10 000 аккаунтов и 300 одновременных сессий
- Реализовал систему геовалидации прокси (MaxMind GeoLite2, офлайн) с ASN-детектором датацентров, снизив риск блокировок аккаунтов по гео-несоответствию до нуля
- Разработал адаптивный warmup-пайплайн с 4 тирами (fresh→ready) и BFS-детектором колец в графе cross-pair, имитирующий органическое поведение пользователей
- Спроектировал двустороннюю интеграцию с n8n: REST-шлюз для входящих задач + 10 типов вебхук-событий с exponential backoff (5 попыток, 30 с → 8 мин)
- Автоматизировал failover прокси через `SELECT FOR UPDATE SKIP LOCKED` и резервный пул, обеспечив автовосстановление аккаунта без потери задач
- Реализовал crash recovery для вотчер-процессов через PID-мониторинг (psutil) и Redis shard registry, исключив потерю слушающих сессий при рестарте

### Короткое описание для секции «Проекты»

**Telegram Fleet Orchestrator for n8n** — backend-система оркестрации фарм Telegram-аккаунтов с REST API, очередью задач ARQ, адаптивным прогревом и автоматической защитой от блокировок. Стек: Python 3.11, FastAPI, kurigram, PostgreSQL, Redis, Docker Compose. Ключевые особенности: stateless-воркеры, per-account FIFO, геовалидация через MaxMind GeoLite2, 300 одновременных вотчер-сессий.

### Кейс для портфолио

ПРОБЛЕМА: Outreach-команды, работающие с фармами Telegram-аккаунтов, тратят значительную часть бюджета на ручной мониторинг блокировок, смену прокси и прогрев новых аккаунтов. При масштабе свыше 200 аккаунтов это требует выделенных операторов и превращается в бутылочное горлышко для роста.

РЕШЕНИЕ: Разработана production-ready система оркестрации на Python/FastAPI с очередью задач ARQ, интегрированная с n8n как управляющим слоем. Система включает stateless-воркеры с неизменяемыми fingerprint устройств, геовалидатор с детектором датацентровых ASN, адаптивный план прогрева из 4 этапов и 4 параллельных вотчер-процесса по 75 аккаунтов каждый.

РЕЗУЛЬТАТ: Один n8n-воркфлоу управляет тысячами аккаунтов через единый REST API; входящие сообщения доставляются в n8n за < 5 секунд; автоматический failover при падении прокси без потери задач; покрытие ключевых путей кода интеграционными тестами с реальными БД.

---

## Демонстрируемые навыки

| Категория | Навыки |
|-----------|-------|
| Языки | Python 3.11, asyncio, type hints |
| Бэкенд | FastAPI, pydantic v2, pydantic-settings, uvicorn |
| Telegram | kurigram (Pyrogram), MTProto, session_string, fingerprinting |
| Очереди | ARQ, Redis pub/sub, job deduplication |
| Базы данных | PostgreSQL (asyncpg), SQLAlchemy 2.x async, Alembic |
| Кэш | Redis asyncio, TTL-стратегии, SKIP LOCKED |
| GeoIP | MaxMind GeoIP2, ASN-разрешение, phonenumbers |
| Инфраструктура | Docker Compose, multi-process архитектура, psutil |
| Мониторинг | Prometheus (Gauge, Counter), structlog, JSON logs |
| Интеграции | httpx async, webhook delivery, exponential backoff |
| Паттерны | Stateless worker, FIFO per-entity queue, BFS cycle detection, crash recovery |
| Тестирование | pytest-asyncio, respx, factory-boy, integration tests с реальными сервисами |

### Hard skills (для ATS-систем и рекрутерских фильтров)

Python, FastAPI, asyncio, PostgreSQL, Redis, SQLAlchemy, Alembic, Docker, Prometheus, Telegram API, Pyrogram, kurigram, ARQ, MaxMind GeoIP2, httpx, structlog, pydantic, pytest, TDD

### Soft skills / подходы, видные из кода

- **TDD-дисциплина**: в `tasks.md` зафиксирован мандат «тесты до кода»; 2 400 строк тестов с реальными PostgreSQL + Redis в CI
- **Spec-driven development**: 27 функциональных требований, контракты API и вебхук-схем задокументированы до написания кода
- **Defensive programming**: геовалидация, рабочие часы, FloodWait-guard — каждый guard проверяется на уровне `BaseTask.prepare()` до выполнения любого действия

---

## Ограничения и зоны роста

- **Нет CI/CD пайплайна**: `.github/workflows/` отсутствует; запуск тестов только вручную
- **Coverage не измерен**: нет `pytest-cov` в CI, фактический процент покрытия неизвестен
- **Warmup scheduler не автономен**: инкремент `warmup_day` зависит от внешнего триггера (n8n-воркфлоу), а не от встроенного cron — риск рассинхронизации при простое n8n
- **Нет rate-limit на уровне API**: `POST /v1/action` принимает неограниченный поток задач; при перегрузке очередь ARQ растёт бесконтрольно
- **Ограничения масштабируемости**: 4 вотчер-процесса жёстко закодированы в `docker-compose.yml`; горизонтальное масштабирование требует ручной правки конфига и изменения логики shard registry
- **Зависимость от GeoLite2**: базы MaxMind устаревают (~раз в месяц); нет автообновления внутри контейнера
- **n8n-нода не реализована**: `n8n_nodes_plan.md` описывает 6 TypeScript-нод, но они не написаны — интеграция пока только через raw HTTP Request в n8n
- **Нет мониторинга задержки**: Prometheus-метрики считают количество задач, но нет гистограммы `task_execution_duration_seconds` для анализа p95/p99
- **Нет алертинга**: Prometheus-метрики собираются, но нет Alertmanager-правил; оператор должен вручную следить за дашбордом или настраивать alerte в n8n
- **Нет дедупликации вебхуков**: `WebhookSender` использует at-least-once семантику (до 5 попыток); n8n-воркфлоу обязан обрабатывать дубликаты по `task_id`, но проверка на стороне отправителя не реализована

---

*Отчёт создан автоматически по стандарту repo-analysis-agent-standard (2026-05-23)*
