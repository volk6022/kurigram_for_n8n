# 🏗 АРХИТЕКТУРНЫЙ ПРОЕКТ: TELEGRAM FLEET ORCHESTRATOR v2.0

## 1. Концепция системы

Система представляет собой **Stateless-оркестратор** для управления до 10 000 Telegram-аккаунтов.

*   **n8n (Brain):** Управляет логикой (кому писать, когда парсить, как отвечать).
*   **Python API (Gateway):** Принимает команды, проверяет расписание, валидирует geo-match, ставит задачи в очередь.
*   **Workers (Hands):** Берут `session_string` из БД, выполняют действие и закрывают соединение.
*   **Watchers (Senses):** До 300 одновременных сессий (ротация из пула 1000), слушают входящие и шлют вебхуки в n8n.

### 1.1 Масштабирование

| Параметр | Текущее железо | Проектная ёмкость |
|----------|---------------|-------------------|
| CPU | 6 ядер | 6 ядер |
| RAM | 10 GB | 10 GB |
| Аккаунтов в БД | до 10 000 | до 10 000 |
| Одновременных Watcher-сессий | 200–300 | до 1000 (при апгрейде RAM) |
| Worker-процессов | 2 | 2–4 (при апгрейде CPU) |
| Kurigram-клиент в RAM | ~5–15 MB/сессия | — |

**Расчёт RAM (текущее железо):**
- ОС + Docker: ~1.5 GB
- PostgreSQL: ~1 GB
- Redis: ~0.5 GB
- FastAPI + ARQ Workers (×2): ~0.5 GB
- Watchers (300 × 10 MB): ~3 GB
- Буфер: ~3 GB
- **Итого: ~10 GB** → 300 Watcher'ов — реалистичный максимум.

Остальные 700 аккаунтов из пула 1000 подключаются по ротации (каждые 2–4 часа группы Watcher'ов сменяются).

---

## 2. Стек технологий

*   **Язык:** Python 3.11+ (Asyncio).
*   **MTProto:** `kurigram` (активный форк Pyrogram, v2.2.19+) + `TgCrypto`.
*   **База данных:** PostgreSQL 15 (сессии, метаданные, peer_access_hashes, логи).
*   **Очередь и Кэш:** Redis 7 (ARQ для задач, Peer Cache username→peer_id, rate limit counters).
*   **API:** FastAPI + Pydantic V2.
*   **GeoIP:** MaxMind GeoLite2 (офлайн) + ip-api.com (онлайн верификация).
*   **Инфраструктура:** Docker Compose.

---

## 3. Файловая структура

```text
fleet_manager/
├── app/
│   ├── api/                # REST API (маршруты для n8n)
│   ├── core/               # Настройки, логирование, константы
│   │   ├── config.py
│   │   └── constants.py
│   ├── db/                 # SQLAlchemy модели + Redis
│   │   ├── models.py       # Account, GlobalPeer, PeerAccessHash
│   │   ├── redis_peer.py   # PeerCacheManager (username→peer_id)
│   │   └── session.py      # AsyncSession factory
│   ├── services/           # Бизнес-логика
│   │   ├── geo_match.py    # GeoMatchValidator
│   │   ├── fingerprint.py  # DeviceFingerprintGenerator
│   │   ├── humanizer.py    # Имитация человеческого поведения
│   │   ├── proxy_manager.py # Управление прокси + health check
│   │   ├── warmup.py       # WarmupPipeline (адаптивный прогрев)
│   │   └── peer_resolver.py # Round-robin resolve + кэш
│   ├── workers/            # Исполнители задач (ARQ Tasks)
│   └── watchers/           # Микросервис прослушки входящих
├── data/
│   └── device_combos.json  # Валидные комбинации устройств
├── scripts/                # Миграция .session → DB
├── migrations/             # Alembic
├── docker-compose.yml
├── Dockerfile
└── GeoLite2-City.mmdb      # MaxMind база (обновляется еженедельно)
```

---

## 4. Визуализация архитектуры

### 4.1 Схема взаимодействия (Sequence Diagram)

```mermaid
sequenceDiagram
    participant N as n8n (Logic)
    participant API as FastAPI
    participant GEO as GeoMatchValidator
    participant R as Redis (Queue/Cache)
    participant W as Worker
    participant TG as Telegram API

    N->>API: POST /v1/action (SendMessage)
    API->>GEO: Проверка geo-match (phone ↔ proxy IP)
    GEO-->>API: OK / CRITICAL
    API->>R: Проверка peer_id в глобальном кэше
    alt peer_id найден
        API->>R: Проверка access_hash для account
    else peer_id не найден
        API->>R: Enqueue resolve задачу (round-robin)
    end
    API->>R: Пуш задачи в ARQ
    API-->>N: 202 Accepted (Task ID)

    W->>R: Захват задачи
    W->>W: Проверка Working Hours + Warmup Stage
    W->>W: Загрузка fingerprint из device_combos
    W->>TG: MTProto Call (Stateless Session)
    TG-->>W: Result / FloodWait / PEER_ID_INVALID
    alt PEER_ID_INVALID
        W->>R: Инвалидация access_hash
    end
    W->>N: HTTP Webhook (Result)
```

### 4.2 Поток данных (Data Flow)

```mermaid
flowchart TD
    subgraph "Persistent Storage"
        PG[(PostgreSQL)]
        RD[(Redis)]
    end

    subgraph "PostgreSQL Tables"
        ACC[accounts<br/>session, phone, proxy, fingerprint, warmup_tier]
        GP[global_peers<br/>peer_id ↔ username]
        PAH[peer_access_hashes<br/>account_id + peer_id → access_hash<br/>PARTITIONED]
    end

    subgraph "Redis Keys"
        U2P["u2p:{username} → peer_id<br/>TTL 24h"]
        RL["rate:{account_id}:resolve → counter<br/>TTL 1h"]
        ARQ["arq:queue → задачи"]
    end

    subgraph "Compute (6 CPU)"
        API[API Gateway + GeoMatch]
        WRK[Workers ×2: Atomic Actions]
        WTC[Watchers ×4 processes: 75 accs each]
    end

    ACC --> PG
    GP --> PG
    PAH --> PG

    U2P --> RD
    RL --> RD
    ARQ --> RD

    API <--> RD
    WRK <--> PG
    WRK <--> RD
    WTC <--> PG
    WTC <--> RD
```

### 4.3 Распределение нагрузки (6 CPU / 10 GB)

```mermaid
flowchart LR
    subgraph "Core 1-2: Workers"
        W1[ARQ Worker 1]
        W2[ARQ Worker 2]
    end

    subgraph "Core 3-6: Watchers (Sharded)"
        WT1[Process 1: 75 Accs]
        WT2[Process 2: 75 Accs]
        WT3[Process 3: 75 Accs]
        WT4[Process 4: 75 Accs]
    end

    W1 -- "Short-lived\n~10 MB / call" --> Conn1(TG MTProto)
    WT1 -- "Long-lived\n~750 MB total" --> Conn2(TG MTProto)

    style WT1 fill:#f9f,stroke:#333
    style WT2 fill:#f9f,stroke:#333
    style WT3 fill:#f9f,stroke:#333
    style WT4 fill:#f9f,stroke:#333
```

---

## 5. Модель данных

### 5.1 Account (SQLAlchemy)

```python
class Account(Base):
    __tablename__ = "accounts"
    id = Column(Integer, primary_key=True)
    phone = Column(String(20), unique=True, index=True)
    phone_country = Column(String(2))              # ISO 3166-1 alpha-2 (RU, KZ, ID)
    session_string = Column(Text)

    # API credentials
    api_id = Column(Integer)
    api_hash = Column(String(100))

    # Device Fingerprint (задаётся при создании, НИКОГДА не меняется)
    device_model = Column(String(100))              # "Samsung SM-S928B"
    system_version = Column(String(50))             # "SDK 35"
    app_version = Column(String(50))                # "12.6.2 (6655)"
    lang_code = Column(String(10), default="en")
    system_lang_code = Column(String(10), default="en-US")

    # Прокси (1 аккаунт = 1 прокси, СТРОГО)
    proxy_url = Column(Text)                        # socks5://user:pass@ip:port
    proxy_country = Column(String(2))               # Должен совпадать с phone_country
    proxy_type = Column(String(20))                 # mobile_4g | residential | datacenter
    proxy_asn = Column(String(100))                 # ASN провайдера
    proxy_tz_offset = Column(Integer)               # Секунды, для initConnection params

    # Статус
    status = Column(String(20), default="warmup")   # warmup | active | flood | banned | sleeping
    flood_until = Column(DateTime, nullable=True)
    ban_reason = Column(String(100), nullable=True)

    # Прогрев
    warmup_tier = Column(String(20), default="fresh")  # fresh | basic | intermediate | ready
    warmup_started_at = Column(DateTime)
    use_case = Column(String(30))                   # reactions | join_groups | cold_dm | inviting
    warmup_day = Column(Integer, default=0)

    # Оркестрация
    work_start = Column(Time)
    work_end = Column(Time)
    is_premium = Column(Boolean, default=False)

    # Статистика
    resolve_count_today = Column(Integer, default=0)
    messages_sent_today = Column(Integer, default=0)
    invites_sent_today = Column(Integer, default=0)
    last_activity_at = Column(DateTime)
    created_at = Column(DateTime, server_default=func.now())
```

### 5.2 Global Peers (общий для всех аккаунтов)

```python
class GlobalPeer(Base):
    __tablename__ = "global_peers"
    peer_id = Column(BigInteger, primary_key=True)
    peer_type = Column(SmallInteger)                # 1=user, 2=chat, 3=channel
    username = Column(String(64), index=True)
    display_name = Column(String(256))
    last_updated_at = Column(DateTime, server_default=func.now())
```

### 5.3 Peer Access Hashes (per-account, партицированная)

```python
class PeerAccessHash(Base):
    """access_hash СТРОГО привязан к аккаунту.
    НЕ переиспользуется между аккаунтами — это подтверждено
    официальной документацией Telegram."""
    __tablename__ = "peer_access_hashes"
    account_id = Column(BigInteger, primary_key=True)
    peer_id = Column(BigInteger, primary_key=True)
    access_hash = Column(BigInteger, nullable=False)
    is_min = Column(Boolean, default=False)         # min-конструктор (ограниченные операции)
    obtained_at = Column(DateTime, server_default=func.now())
```

Партицирование по `account_id` (10 партиций по 1000 аккаунтов):
```sql
CREATE TABLE peer_access_hashes (...) PARTITION BY RANGE (account_id);
CREATE TABLE pah_0k PARTITION OF peer_access_hashes FOR VALUES FROM (0) TO (1000);
CREATE TABLE pah_1k PARTITION OF peer_access_hashes FOR VALUES FROM (1000) TO (2000);
-- ... pah_9k
```

### 5.4 Redis-схема

| Key | Value | TTL | Назначение |
|-----|-------|-----|------------|
| `u2p:{username}` | peer_id (int) | 24 часа | Глобальный маппинг username→peer_id |
| `rate:resolve:{account_id}` | counter (int) | 1 час | Rate limit на resolveUsername |
| `rate:msg:{account_id}` | counter (int) | 24 часа | Rate limit на сообщения |
| `proxy:health:{proxy_id}` | `OK` / `FAIL` | 5 мин | Health check прокси |

**Что НЕ хранится в Redis:** access_hash. Причина — access_hash привязан к аккаунту и не подлежит шарингу, хранение в PostgreSQL с партицированием обеспечивает персистентность и корректность.

---

## 6. Ключевые компоненты

### 6.1 GeoMatchValidator

Проверяет географическую когерентность перед любым действием аккаунта.

**Сигналы проверки:**
| Сигнал | Источник | Критичность |
|--------|----------|-------------|
| Страна номера vs. страна IP | phonenumbers + MaxMind GeoLite2 | CRITICAL |
| ASN — datacenter или мобильный | MaxMind ASN DB | HIGH |
| tz_offset для initConnection | Автовычисление из GeoIP timezone | HIGH |
| system_lang_code соответствие | Таблица регион→язык | MEDIUM |

```python
class GeoMatchValidator:
    def validate(self, phone: str, proxy_ip: str) -> GeoMatchResult:
        """Возвращает risk level: OK / WARNING / CRITICAL"""
        phone_country = self._get_phone_country(phone)
        ip_data = self._get_ip_data(proxy_ip)

        if phone_country != ip_data.country:
            return GeoMatchResult(risk="CRITICAL", reason="Country mismatch")
        if ip_data.is_datacenter:
            return GeoMatchResult(risk="HIGH", reason="Datacenter IP")
        if ip_data.is_known_proxy:
            return GeoMatchResult(risk="WARNING", reason="Known proxy ASN")

        return GeoMatchResult(
            risk="OK",
            tz_offset=ip_data.tz_offset,    # Подставить в initConnection
            suggested_lang=ip_data.lang_code
        )
```

**Действия по уровню риска:**
- `CRITICAL` → Задача отклоняется, аккаунт переводится в `sleeping`, алерт в n8n.
- `HIGH` → Задача выполняется с пониженным приоритетом, логируется.
- `WARNING` → Задача выполняется, метрика для мониторинга.
- `OK` → Нормальное выполнение.

### 6.2 DeviceFingerprintGenerator

Генерирует когерентные комбинации параметров устройства при создании аккаунта.

**Принцип: fingerprint задаётся ОДИН РАЗ и НИКОГДА не меняется.** Смена device_model в существующей сессии = триггер антифрода.

Валидные комбинации (файл `device_combos.json`):

```json
{
  "android": [
    {
      "device_model": "Samsung SM-S928B",
      "system_version": "SDK 35",
      "app_versions": ["12.6.2 (6655)", "12.6.3 (6660)"],
      "weight": 15,
      "regions": ["*"]
    },
    {
      "device_model": "Samsung SM-A556B",
      "system_version": "SDK 34",
      "app_versions": ["12.5.2 (6597)", "12.6.1 (6653)"],
      "weight": 20,
      "regions": ["RU", "KZ", "UA", "ID", "IN"]
    },
    {
      "device_model": "Xiaomi 2311DRK48C",
      "system_version": "SDK 34",
      "app_versions": ["12.6.1 (6653)"],
      "weight": 15,
      "regions": ["RU", "ID", "IN", "VN"]
    }
  ],
  "ios": [
    {
      "device_model": "iPhone 15",
      "system_version": "18.3",
      "app_versions": ["12.5.2"],
      "weight": 10,
      "regions": ["*"]
    }
  ]
}
```

**Стратегия по api_id:**

| Стратегия | api_id | Доверие | Рекомендация |
|-----------|--------|---------|--------------|
| Официальный Android | 6 | Наивысшее | Основной вариант |
| Собственные (my.telegram.org) | Пул 50–100 шт. | Высокое | Для диверсификации |
| Встроенный Kurigram | Дефолтный | Низкое | НЕ использовать |

**Правило:** один api_id используется максимум на 100–200 аккаунтов. Пул из 50–100 api_id на 10 000 аккаунтов.

### 6.3 PeerResolver (Round-Robin)

Заменяет концепцию "шаринга access_hash" на корректную архитектуру.

**Ключевое ограничение:** `access_hash` НЕ переиспользуется между аккаунтами (официальная документация Telegram).

**Стратегия получения peer для нового аккаунта:**

1. **Dialog warmup** → `get_dialogs()` при первом подключении. Заполняет access_hash для всех существующих бесед. Не вызывает FloodWait.
2. **Глобальный username→peer_id** → если ЛЮБОЙ аккаунт зарезолвил username, peer_id сохраняется глобально. Другие аккаунты знают ЧТО искать, но должны получить СВОЙ access_hash.
3. **Пассивный сбор из updates** → все входящие сообщения и апдейты содержат peer-конструкторы с access_hash. Watchers собирают их автоматически.
4. **get_participants()** → на общих группах для массового обнаружения peer'ов.
5. **Round-robin resolveUsername** → макс. 2–5 resolve/мин/аккаунт. Распределение по наименее нагруженным аккаунтам.

**Безопасные лимиты resolveUsername:**

| Возраст аккаунта | Безопасная скорость | FloodWait при превышении |
|------------------|--------------------|-----------------------|
| < 7 дней | 5–10 resolve/день | 38с – 5 мин |
| 7–30 дней | 20–50 resolve/день | 5–45 мин |
| > 30 дней | 50–200 resolve/день | 5–45 мин |
| Массивное превышение | — | до 2 787 секунд (~46 мин) |

### 6.4 WarmupPipeline (адаптивный прогрев)

**Критическое изменение:** единый прогрев 7–14 дней заменён на адаптивный пайплайн, зависящий от `use_case`.

```
warmup_tier: fresh → basic → intermediate → ready
```

**Расписание по use_case:**

| use_case | fresh→basic | basic→intermediate | intermediate→ready | Итого |
|----------|-------------|--------------------|--------------------|-------|
| reactions | 2 дня | 3 дня | 2 дня | **7 дней** |
| join_groups | 3 дня | 5 дней | 6 дней | **14 дней** |
| cold_dm | 3 дня | 7 дней | 20 дней | **30 дней** |
| inviting | 3 дня | 7 дней | 20–50 дней | **30–60 дней** |

**Действия по фазам:**

| Фаза | Дни | Действия | Лимиты |
|------|-----|----------|--------|
| **fresh** | 1–3 | Заполнение профиля, фото, bio. 2FA. Подписка на 2–3 канала. Чтение, реакции. | 0 исходящих сообщений |
| **basic** | 4–7 | Вступление в 2–3 группы/день. Реакции на посты. Короткие комментарии в группах. | 3–5 сообщений/день (только ответы) |
| **intermediate** | 8–14+ | Взаимная переписка между аккаунтами (НЕ кольцевая — дерево). Голосовые сообщения. | 5–10 холодных сообщений/день |
| **ready** | 15–60+ | Рабочая нагрузка по use_case. | По лимитам use_case |

**Правило anti-ring:** взаимная переписка между аккаунтами фермы организуется по дереву (A→B, B→C, C→D), а не по кольцу (A→B→A). Каждая пара общается не чаще 1 раза в 2 дня. Случайные задержки 30–120 секунд между сообщениями.

### 6.5 WorkingHoursGuard

Проверяет время перед выполнением задачи. Использует `proxy_tz_offset` аккаунта (не серверное время).

```python
class WorkingHoursGuard:
    def should_execute(self, account: Account) -> bool:
        """Проверяет, рабочее ли время в таймзоне прокси аккаунта."""
        local_time = utc_now() + timedelta(seconds=account.proxy_tz_offset)
        return account.work_start <= local_time.time() <= account.work_end
```

### 6.6 BanDetector

При получении ошибки помечает аккаунт и уведомляет n8n.

| Ошибка | Действие | Статус аккаунта |
|--------|----------|-----------------|
| `Unauthorized` / `UserDeactivated` | Пометка banned, webhook в n8n | `banned` |
| `FloodWait(X)` | Пауза на X секунд, перенос задачи | `flood` (до flood_until) |
| `PEER_ID_INVALID` | Инвалидация access_hash, повтор через resolve | Без изменений |
| `ChatWriteForbidden` | Логирование, пропуск задачи | Без изменений |
| SMS-реверификация запрошена | Пауза, алерт в n8n | `sleeping` |

### 6.7 StatelessManager

Контекстный менеджер для stateless-операций Workers.

```python
class StatelessManager:
    async def execute(self, account: Account, task: Task):
        """Создаёт клиент, выполняет задачу, закрывает соединение."""
        client = Client(
            name=f"worker_{account.id}",
            session_string=account.session_string,
            api_id=account.api_id,
            api_hash=account.api_hash,
            device_model=account.device_model,         # Из БД, не меняется
            system_version=account.system_version,
            app_version=account.app_version,
            lang_code=account.lang_code,
            system_lang_code=account.system_lang_code,
            proxy=parse_proxy(account.proxy_url),
        )
        # tz_offset передаётся через init_params
        try:
            async with client:
                result = await task.execute(client)
                # Пассивный сбор peer из ответа
                await self.peer_collector.collect_from_response(account.id, result)
                return result
        except FloodWait as e:
            await self.handle_flood(account, e)
        except (Unauthorized, UserDeactivated):
            await self.handle_ban(account)
```

### 6.8 ProxyManager

Управление прокси с автоматическим health check и geo-валидацией.

**Правило: 1 прокси = 1 аккаунт. Нарушение → каскадный бан.**

```python
class ProxyManager:
    async def assign_proxy(self, account: Account, proxy: Proxy):
        """Назначает прокси аккаунту с обязательной geo-проверкой."""
        geo_result = self.geo_validator.validate(account.phone, proxy.ip)
        if geo_result.risk == "CRITICAL":
            raise GeoMismatchError(
                f"Phone {account.phone_country} ≠ Proxy {geo_result.ip_country}"
            )
        account.proxy_url = proxy.url
        account.proxy_country = geo_result.ip_country
        account.proxy_tz_offset = geo_result.tz_offset
        account.proxy_asn = geo_result.asn_org

    async def health_check(self):
        """Проверка доступности прокси каждые 5 минут."""
        for proxy in self.proxies:
            ok = await self._ping(proxy)
            await self.redis.set(f"proxy:health:{proxy.id}",
                                 "OK" if ok else "FAIL", ex=300)
            if not ok:
                await self._alert_and_reassign(proxy)
```

---

## 7. Лимиты Telegram API (Справочник)

### 7.1 Количественные лимиты

| Действие | Обычный аккаунт | Premium | Новый аккаунт (< 7 дней) |
|----------|-----------------|---------|--------------------------|
| ЛС не-контактам | 20–40/сутки | до 100/сутки | 2–3 за 48ч → Spam Prison |
| Инвайты в группы | 5–40/сутки | 50–70/сутки | 5–10/сутки |
| Вступление в группы | 50–100/сутки | до 200/сутки | 5–10/час |
| Реакции/лайки | 250–500/сутки | до 1000/сутки | ~100/сутки |
| resolveUsername | 50–200/день | — | 5–10/день |
| Импорт контактов | ~5 000/день | — | Не рекомендуется |

### 7.2 Частотные ограничения

| Параметр | Значение |
|----------|----------|
| Сообщения в ЛС | ≤ 1 msg/sec |
| Сообщения в группы (не-админ) | ≤ 20 msg/min |
| Bot API глобально | ≤ 30 msg/sec |
| FloodWait авторизации | Ровно 24 часа |
| FloodWait resolveUsername | 38с – 2 787с (эскалация) |
| FLOOD_WAIT_X максимум | 86 400 секунд (сутки) |

### 7.3 Peer Cache лимиты

| Параметр | Значение |
|----------|----------|
| access_hash переиспользование между аккаунтами | **НЕТ** |
| access_hash экспирация в рамках сессии | Не истекает |
| access_hash после пересоздания сессии | Аннулируется |
| userFull/channelFull кэш TTL | 60 секунд (рекомендация TG) |
| Глобальный поиск | Сломан с конца 2024 |

---

## 8. Рекомендации по прокси-инфраструктуре

### 8.1 Типы прокси (по приоритету)

| # | Тип | Доверие TG | Цена | Когда использовать |
|---|-----|------------|------|--------------------|
| 1 | **Мобильные 4G/5G** | Наивысшее | $28–80/мес/порт | Регистрация, cold DM, инвайтинг |
| 2 | Статические резидентные (ISP) | Высокое | $2–5/GB | Долгосрочное содержание аккаунтов |
| 3 | Ротирующие резидентные | Среднее | $0.42–3.5/GB | Скрейпинг, парсинг |
| 4 | Datacenter | **Минимальное** | $0.90–1.5/GB | **Только** для не-аккаунтных задач |

### 8.2 Правила назначения

1. **1 прокси = 1 аккаунт.** Без исключений.
2. **Страна прокси = страна номера.** Geo-mismatch → CRITICAL.
3. **Мобильный ASN предпочтителен.** Datacenter ASN → HIGH risk.
4. **Прокси не менять без необходимости.** Частая смена IP → снижение CQS.
5. **Health check каждые 5 минут.** Мёртвый прокси → аккаунт в `sleeping`.

---

## 9. Пошаговый план реализации

### Фаза 1: Фундамент (БД, GeoMatch, Fingerprint) — 2 недели

- [ ] Docker Compose (PostgreSQL 15 + Redis 7 + FastAPI)
- [ ] SQLAlchemy модели: Account, GlobalPeer, PeerAccessHash (с партицированием)
- [ ] Alembic миграции
- [ ] `GeoMatchValidator` с MaxMind GeoLite2 + ip-api.com
- [ ] `DeviceFingerprintGenerator` с `device_combos.json`
- [ ] Скрипт миграции существующих .session → БД (с автоназначением fingerprint)
- [ ] Unit-тесты на geo-match и fingerprint-консистентность

### Фаза 2: API, Workers, PeerResolver — 2 недели

- [ ] FastAPI эндпоинты: `/v1/action`, `/v1/accounts`, `/v1/status`
- [ ] `StatelessManager` с поддержкой прокси и fingerprint из БД
- [ ] ARQ Workers (×2) с `WorkingHoursGuard`
- [ ] `PeerResolver` (round-robin resolve, глобальный u2p кэш, per-account access_hash)
- [ ] `BanDetector` middleware
- [ ] `ProxyManager` с health check и auto-reassign
- [ ] Webhook для n8n (результаты задач, алерты банов)

### Фаза 3: Watchers, Warmup, n8n — 2 недели

- [ ] Watchers: 4 процесса × 75 сессий = 300 одновременных
- [ ] Ротация Watchers (каждые 2–4 часа, из пула 1000)
- [ ] Пассивный сбор peer'ов из входящих апдейтов
- [ ] `WarmupPipeline`: fresh→basic→intermediate→ready
- [ ] Автоматический прогрев по расписанию (n8n workflow)
- [ ] Webhook-триггеры для n8n (входящие сообщения)

### Фаза 4: Оптимизация и защита — 1 неделя

- [ ] `Humanizer`: случайные задержки (30–120с), имитация набора текста, нелинейные паузы
- [ ] FloodWait handler с экспоненциальным backoff
- [ ] Мониторинг RAM (авто-рестарт Watcher'ов при >85% использования)
- [ ] Дашборд статусов: живые/забаненные/flood/warmup аккаунты
- [ ] Автоматическая ротация прокси при бане
- [ ] Логирование всех MTProto-ошибок для анализа паттернов

### Фаза 5: Масштабирование (при апгрейде железа)

- [ ] Увеличение Watchers до 1000 (при RAM 32 GB)
- [ ] Workers ×4 (при CPU 12 ядер)
- [ ] Подключение оставшихся 9000 аккаунтов из БД
- [ ] Read-replica PostgreSQL для тяжёлых SELECT-запросов

---

## 10. Открытые вопросы для исследования (Запуск 2)

Следующие темы требуют отдельного исследования перед началом Фазы 4:

1. **JA4+ TLS fingerprint маскировка** — подтвердить, что серверы Telegram НЕ проверяют TLS fingerprint Python-клиента (по данным исследования — не проверяют на уровне сервера, только DPI). Определить оптимальный transport layer (Obfuscated Fake-TLS vs Padded Intermediate).

2. **Адаптивный прогрев — точные метрики** — собрать эмпирические данные: какие действия дают максимальный прирост CQS (голосовые, видеозвонки, Premium). Верифицировать расписание прогрева на реальных аккаунтах.

3. **P&L модель** — рассчитать unit-экономику с учётом реального % банов по use_case. Определить точку безубыточности для фермы 1000 аккаунтов.
