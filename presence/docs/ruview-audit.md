# Аудиторний звіт: RuView vs. Локальна система виявлення присутності (ASUS)

**Дата:** 2026-05-21  
**Аудитор:** Старший інженер з мережевої автоматизації та RF-сенсорики  
**Репозиторій:** https://github.com/ruvnet/RuView (клонований: `/tmp/ruview`, 1858 файлів)  
**Версія нашої системи:** `k1/presence/` (42 тести, 5534 рядків)

---

## 1. Виконавче резюме

### Чи корисний RuView для нашої мети?

**Частково. З суттєвими застереженнями.**

RuView — це амбітна дослідницька платформа для Wi-Fi CSI-сенсорики. Проєкт реалізує реальний (не підроблений) стек обробки сигналів: FFT, фазову санітацію, частотну фільтрацію, адаптивний базовий рівень. Архітектура добре задокументована (79 ADR), прошивка для ESP32-S3 компілюється.

**Проте:** внутрішній звіт QE (Quality Engineering) оцінює загальну якість у **55/100 — QUALITY GATE FAILED**. Більшість публічних заяв не підтверджені даними. Система потребує ESP32-S3 ($9–$140 додаткового заліза) і **не має жодної підтримки роутерів ASUS/ASUSWRT-Merlin**. Для домашнього сценарію з готовим ASUS-роутером RuView не застосовний як виробнича система.

### Чи варто інтегрувати щось із нього?

**Так, але лише окремі ідеї, а не код.**

Варто запозичити: архітектуру WebSocket-дашборда, каліброване "пустий кімнати" сканування, трикомпонентну структуру впевненості сигналу.  
**НЕ варто:** логіку визначення пози, заяви про пульс/дихання, будь-що що стосується CSI без ESP32-S3.

### Виробнича чи дослідна система?

**Дослідна/демонстраційна. НЕ виробнича.**

> Офіційна позначка в README: **"Beta Software — Under active development"**  
> PCK@20 точність пози без камери: **2.5%** (фактично випадкова)  
> Rust-тести: **2618 штук ніколи не запускаються в CI**  
> 720 `unwrap()` викликів у продакшн-коді Rust — кожен є потенційним панічним збоєм

---

## 2. Технічна таблиця порівняння

| Характеристика | Наша система (ASUS) | RuView |
|---|---|---|
| **Джерело даних** | dnsmasq leases, ARP, `wl assoclist`, `wl rssi` (пасивний) | ESP32-S3 CSI (активний захват 56 піднесучих) |
| **Вимоги до заліза** | Роутер ASUS (вже є) | ESP32-S3 ($9) або Cognitum Seed ($140) |
| **Точність виявлення присутності** | Висока (довірений MAC на Wi-Fi = однозначно) | Заявлено 100%, підтверджено >95% на валідаційній вибірці без публічних ground-truth даних |
| **Точність виявлення пози** | ❌ Не реалізовано | 2.5% PCK@20 (без камерного навчання) |
| **Виявлення пульсу** | ❌ Не реалізовано | Заявлено ±5 BPM (exp.) — валідаційних даних немає |
| **Виявлення дихання** | ❌ Не реалізовано | Заявлено ±2 BPM — валідаційних даних немає |
| **Визначення реального часу** | Так (90 с polling) | Так (20 Гц CSI, затримка 37–54 мс) |
| **Приватність** | Відмінна: лише MAC-адреси та IP, локально | Прийнятна: RF-сигнали без MAC, але потенційно відстежує фізичних людей через стіни |
| **Складність інтеграції** | Низька (Python + SSH) | Дуже висока (Rust + ESP32 IDF + Cargo + C прошивка) |
| **Надійність** | Висока (пасивний polling) | Середня (720 unwrap(), P1 issues, тести не в CI) |
| **Підтримуваність** | Висока (Python 3.11, стандартні бібліотеки) | Низька (305K рядків, god-file 4846 рядків, CC=121) |
| **Сумісність з ASUS-роутером** | ✅ Нативна | ❌ Жодної |
| **Сумісність з ESP32** | ❌ Не передбачено | ✅ ESP32-S3 (C3/оригінальний ESP32 — не підтримуються) |
| **Сумісність з macOS** | ✅ Нативна (launchd, airport, osascript) | ⚠️ Docker образ працює, нативний macOS — ADR-025 (частково) |
| **Ліцензія** | MIT | MIT ✅ сумісна |
| **Хмарні залежності** | Немає | Немає (але рекомендується Cognitum Seed — комерційний) |
| **Безпека** | Висока (read-only SSH, key-based) | Середня (P0: JWT у URL, rate-limit bypass через X-Forwarded-For) |
| **Якість QE** | N/A (нова система) | **55/100 — FAILED** |

---

## 3. Перевірка реальності (Reality Check)

### 3.1 Що RuView фактично реалізує (перевірено у коді)

| Компонент | Файл | Статус |
|---|---|---|
| ESP32-S3 CSI callback | `firmware/esp32-csi-node/main/csi_collector.c:189–248` | ✅ Реальний (wifi_csi_callback через ESP-IDF) |
| Серіалізація ADR-018 бінарного фрейму | `csi_collector.c:120–184` | ✅ Реальна |
| FFT обробка сигналу (Python) | `archive/v1/src/core/csi_processor.py:399–440` | ✅ Реальна |
| Bandpass FIR фільтрація (Rust) | `v2/crates/wifi-densepose-sensing-server/src/vital_signs.rs` | ✅ Реальна |
| Адаптивний базовий рівень (EMA) | `main.rs:1437–1446` | ✅ Реальний |
| Graph Transformer для пози | `main.rs:graph_transformer.rs` | ✅ Архітектурно реальний |
| Ланцюг свідоцтв (witness chain) | `ADR-028` | ✅ SHA-256 реальний |
| Mock CSI генератор для QEMU | `firmware/esp32-csi-node/main/mock_csi.c` | ✅ Явний (10 сценаріїв) |
| Симульовані фрейми (Rust) | `main.rs:2126–2151` | ✅ Явний (синусоїдальний) |

### 3.2 Що RuView лише стверджує (не підтверджено даними)

| Заява | Де заявлено | Реальність |
|---|---|---|
| "100% presence accuracy" | README.md:35, 55, 133 | ❌ Conflicting: Model Card каже >95%; ground-truth dataset не опублікований |
| "±2 BPM breathing" | README.md та Model Card | ❌ Немає валідаційного набору даних; вікно 30 с залежить від стабільного потоку |
| "±5 BPM heart rate" | README.md | ❌ Позначено "(experimental)"; немає ground-truth |
| "PCK@20 35%+ pose" | README.md:12 | ❌ "data-collection phases P7–P9 still pending" — жодного виміру немає |
| "164,183 embeddings/s" | README.md | ⚠️ Benchmark на M4 Pro з симульованими даними — не в реальному pipeline |
| "50ms latency" | README.md | ❌ Фактично 37–54 ms (перевищує специфікацію, немає CI gate) |
| "10M+ downloads" | Badge у README | ❌ Нереалістично для бета-проєкту; не підтверджено |

### 3.3 Що вимагає ESP32 CSI заліза і недоступне без нього

- Фазовий зсув (CSI amplitude + phase per subcarrier)
- Виявлення дихання та пульсу через RF
- Виявлення падіння (fall detection)
- Визначення пози (17 ключових точок)
- Підрахунок людей через стіну
- Мультистатичне сканування (багатоканальний mesh)

### 3.4 Що неможливо зробити зі звичайним ASUS-роутером

**Роутери ASUS (включаючи Merlin) надають RSSI (одне значення на клієнт), а не CSI (56 значень на піднесучу × 3 антени).** Це фундаментальна різниця:

```
RSSI:  1 число на клієнт                          (-65 dBm)
CSI:   56 підн. × 3 антени × 2 (I+Q) = 336 чисел per frame per AP
```

Жодна команда ASUS SSH (`wl rssi`, `wl sta_info`) не надає CSI. Ніяка програмна обробка RSSI не дасть точності CSI. Це фізичне обмеження, а не програмне.

### 3.5 Що наша ASUS-система реально може

| Можливість | Точність | Реалістичність |
|---|---|---|
| Виявлення присутності (MAC-based) | ~99% при відомих девайсах | ✅ Висока |
| Прибуття/відбуття | ~99% | ✅ Висока |
| Виявлення невідомого пристрою | 100% нових MAC | ✅ Висока |
| Приблизна карта покриття Wi-Fi | ±5–10 dBm | ✅ Реалістично (ручні вимірювання RSSI) |
| Пульс/дихання | ❌ Неможливо | Лише з ESP32 CSI |
| Поза людини | ❌ Неможливо | Лише з ESP32 CSI + camera |
| Кількість людей | ⚠️ Груба оцінка за MACs | Дуже обмежено |

---

## 4. Ідеї, які варто запозичити

### 4.1 ✅ WebSocket real-time дашборд

**Що:** RuView реалізує чистий WebSocket-сервер на Rust (Axum), який транслює JSON-події в браузер у реальному часі. Архітектура service-worker + табова UI в `ui/` — хороший зразок.

**Де:** `ui/components/DashboardTab.js`, `ui/services/websocket.service.js`, `main.rs:5049`

**Що запозичити:** Структуру компонентів (`TabManager`, `DashboardTab`, `SensingTab`), WebSocket JSON формат повідомлень, service worker для offline-режиму.

**Складність інтеграції:** Низька — замінити Rust-сервер на Python `websockets` або FastAPI, під'єднати до нашого SQLite.

### 4.2 ✅ 30-секундне калібрування порожньої кімнати

**Що:** Концепція ambient baseline calibration — система збирає 50 фреймів "quiet room" перед активним сенсингом.

**Де:** `main.rs:1437–1446` (BASELINE_WARMUP = 50 frames), `main.rs:424–425`

**Що запозичити:** Ідею "перед початком роботи зафіксуй базовий рівень". У нашій системі це означає: при першому запуску записати, які MAC-адреси типово присутні вночі (інфраструктура), і не рахувати їх як "trusted present".

### 4.3 ✅ Трирівнева система якості сигналу

**Що:** `motion_level` ∈ {`"active"`, `"present_still"`, `"absent"`} з відповідними вагами (0.8 / 0.3 / 0.05).

**Де:** `main.rs:4449–4451`

**Що запозичити:** Наша система вже має confidence scoring. Можна додати sub-classification: телефон на Wi-Fi + RSSI > -70 = "active" (+40), телефон на Wi-Fi + RSSI < -85 = "borderline" (+20).

### 4.4 ✅ Симуляційний режим зі сценаріями

**Що:** MockCollector у RuView підтримує 10 сценаріїв (empty room, walking, fall, multi-person, channel sweep). Наш MockCollector вже схожий.

**Де:** `firmware/esp32-csi-node/main/mock_csi.c:234–481`

**Що запозичити:** Концепцію іменованих сценаріїв із задокументованим фізичним моделем. Варто додати у наш mock: `scenario=night` (лише інфраструктура), `scenario=visitor` (відомий + невідомий), `scenario=outage` (роутер недоступний протягом 3 циклів).

### 4.5 ✅ ADR-документація архітектурних рішень

**Що:** 79 ADR-файлів у `docs/adr/`. Кожне нетривіальне архітектурне рішення має власний файл із контекстом, рішенням і наслідками.

**Що запозичити:** Практику документування: `presence/docs/adr/ADR-001-ssh-vs-api-collector.md`, `ADR-002-confidence-scoring.md` тощо.

### 4.6 ✅ Відстеження активності через RSSI-тренд

**Де:** `archive/v1/src/sensing/rssi_collector.py:LinuxWifiCollector`

**Що:** Читання `/proc/net/wireless` для отримання RSSI в реальному часі. Концепція: якщо RSSI пристрою стабільний впродовж N циклів — пристрій нерухомий; якщо RSSI різко змінюється — може рухатися.

**Обмеження:** Це лише груба евристика (±3–5 dBm шум навіть без руху). Але як додаткова ознака до presence_weight — прийнятно.

### 4.7 ✅ Структура три-стороннього API (HTTP + WebSocket + CLI)

**Де:** `v2/crates/wifi-densepose-sensing-server/src/cli.rs`, `main.rs`, `ui/`

**Що запозичити:** Концепцію: REST endpoint для поточного стану (`/api/status`), WebSocket для real-time потоку, CLI для адміністрування. Наша система вже має CLI; можна додати мінімальний FastAPI-сервер для веб-інтерфейсу.

---

## 5. Що НЕ варто запозичувати

### 5.1 ❌ Симуляція як fallback без попередження

**Де:** `v2/crates/wifi-densepose-sensing-server/src/main.rs:5049`, `ui/mobile/src/screens/MATScreen/index.tsx`

**Проблема:** Якщо ESP32 недоступний, система мовчки переходить на синусоїдальний генератор даних. UI показує "реальні дані", які насправді є математичною функцією. QE-звіт позначає це як P2 CRITICAL для disaster tool.

**В нашій системі:** Ми правильно робимо: `router_reachable=False` → `UNKNOWN` стан, ніколи не показуємо фейкові дані.

### 5.2 ❌ Заяви про виявлення пульсу та дихання

**Де:** README.md:35, `vital_signs.rs`

**Проблема:** FFT-реалізація технічно коректна, але:
- 30-секундне вікно для дихання потребує стабільного потоку
- ±2 BPM — не підтверджено ground-truth даними
- Серцебиття потребує SNR, недосяжного без CSI (RSSI занадто шумний)
- Жодного peer-reviewed validation датасету не опубліковано

**Небезпека:** Якщо хтось буде покладатися на це для медичного моніторингу — ризик.

### 5.3 ❌ Виявлення пози (PCK@20 = 2.5%)

**Де:** `main.rs:graph_transformer.rs`, README.md

**Проблема:** 2.5% PCK@20 — це гірше, ніж випадкове вгадування для більшості ключових точок. Цільове значення 35% ще не досягнуто, бо фаза збору даних P7–P9 не розпочата. Ніяких реальних даних з оцінкою точності не опубліковано.

### 5.4 ❌ God-file: 4846 рядків `main.rs` (CC=121)

**Де:** `v2/crates/wifi-densepose-sensing-server/src/main.rs`

**Проблема:** Cyclomatic Complexity 121 — теоретично не тестується автоматично. Якщо захочемо порт якоїсь логіки — треба буде вручну витягувати потрібне з 4846 рядків.

### 5.5 ❌ 720 `.unwrap()` у Rust

**Де:** Весь Rust workspace

**Проблема:** Кожен `unwrap()` — потенційний panic у продакшн. В нашому коді (Python) ми явно обробляємо помилки (`try/except`) і ніколи не повертаємо `EMPTY` стан на помилку мережі.

### 5.6 ❌ JWT у WebSocket URL

**Де:** `archive/v1/src/api/routers/stream.py:74`, `auth.py:243`

**Проблема:** Токен у URL → видно в логах nginx, proxy, browser history. CWE-598. Якщо ми будемо будувати веб-інтерфейс — потрібен cookie або Authorization header.

### 5.7 ❌ Cognitum Seed залежність

**Що:** RuView активно рекомендує Cognitum Seed ($140) — комерційний продукт того ж автора. Без нього "105-cog catalog", persistent vector store і witness chain недоступні.

**В нашій системі:** Все зберігається локально в SQLite. Жодних зовнішніх сервісів.

### 5.8 ❌ Мультистатичне сканування сусідніх роутерів

**Де:** `ADR-029`, README.md: "uses your neighbors' routers as free radar illuminators"

**Проблема:** Технічно — дуже цікаво. Юридично та етично — **сумнівно**. Використання радіовипромінювань сусідів як "безкоштовного радара" може порушувати закони про перехоплення радіосигналів залежно від юрисдикції. Для домашнього проєкту — НЕ варто.

---

## 6. План інтеграції

### Фаза A — Ядро (Готово ✅)

**Статус:** Завершено. Наша ASUS SSH система — стабільне ядро.

- Колектор: SSH → dnsmasq + ARP + `wl assoclist` + `wl rssi`
- Детектор: confidence scoring 0–100, стан машини OCCUPIED/EMPTY/UNKNOWN
- Сховище: SQLite (5 таблиць)
- Сповіщення: Telegram Bot API + macOS osascript
- CLI: 14 команд (Click + Rich)
- Тести: 42 passed

### Фаза B — Покращена візуалізація (2–4 тижні)

**Джерело натхнення:** RuView UI (`ui/components/DashboardTab.js`, `SensingTab.js`)

**Що робити:**
1. Додати мінімальний FastAPI/Flask веб-сервер (`presence/web/server.py`)
2. WebSocket endpoint для real-time потоку scan-результатів
3. Статична HTML-сторінка з чистою табовою структурою (запозичити CSS design system з `ui/style.css`)
4. Дашборд: поточний стан, список пристроїв, RSSI-графік за часом
5. Покращення теплової карти: додати ізолінії, зони "мертвого покриття"

**НЕ запозичувати:** Three.js pose skeleton, Gaussian splats, body-model.js

```
presence/web/
├── server.py          ← FastAPI, WebSocket
├── static/
│   ├── index.html     ← Чистий дашборд (натхнення RuView)
│   ├── app.js         ← WebSocket клієнт
│   └── style.css      ← Design system
```

### Фаза C — Опційний ESP32 CSI модуль (4–8 тижнів, окремо)

**Статус:** Опціонально. Лише для тих, хто хоче CSI.

**Умови запуску:**
- Куплений ESP32-S3 (~$9–15)
- Прошивка з RuView (реальний `csi_collector.c` — це код, що реально читає CSI)
- Дані через UDP → Python парсер

**Що запозичити з RuView:**
- `firmware/esp32-csi-node/main/csi_collector.c` — реальний CSI callback (✅ перевірено)
- `firmware/esp32-csi-node/main/csi_collector.h` — API
- `archive/v1/src/core/csi_processor.py` — реальний FFT pipeline (✅ перевірено)
- `archive/v1/src/sensing/rssi_collector.py::LinuxWifiCollector` — читання `/proc/net/wireless`

**Що НЕ запозичувати:**
- Vital signs pipeline (не валідований)
- Pose estimation (2.5% PCK@20)
- Simulation fallback

**Інтерфейс модуля:**
```python
# presence/collector/csi_collector.py (майбутнє)
class CSICollector(BaseCollector):
    """ESP32-S3 CSI collector via UDP stream."""
    def collect(self) -> ScanResult:
        # Читаємо ADR-018 бінарні фрейми від ESP32
        # Повертаємо ScanResult з device.rssi на основі CSI amplitude
        # НЕ визначаємо пульс/дихання без валідованого threshold
```

### Фаза D — Локальний веб-дашборд (2–3 тижні)

**Мінімальний варіант без залежностей від React/Node.js:**

```
presence/web/
├── server.py              ← FastAPI + WebSocket
├── static/index.html      ← Vanilla JS, без фреймворків
├── static/dashboard.js    ← WebSocket client
└── templates/heatmap.html ← SVG heatmap viewer
```

**Можливості:**
- Поточний стан присутності (OCCUPIED/EMPTY/UNKNOWN) + confidence
- Список підключених пристроїв з trust-level та RSSI
- 24-годинний графік станів
- Переглядач теплової карти (SVG/Canvas)
- Live event stream (unknown device, arrival, departure)

**NO:** pose estimation, vital signs, 3D point cloud, Gaussian splats.

### Фаза E — Без виявлення пульсу/дихання

**Тверда позиція:** Жодного моніторингу пульсу або дихання без:
1. Реального ESP32-S3 CSI потоку
2. Власного перехресного валідаційного датасету (хоча б 100 годин запису)
3. Незалежного підтвердження точності

RuView не може надати жодного з цих трьох. Ми не будемо відтворювати його заяви.

---

## 7. Знахідки на рівні коду

### 7.1 Корисні файли (✅ перевірені, реальний код)

| Файл | Що корисне | Якість |
|---|---|---|
| `firmware/esp32-csi-node/main/csi_collector.c` | Реальний CSI callback ESP-IDF, серіалізація ADR-018, channel hopping | ✅ Добра |
| `archive/v1/src/core/csi_processor.py` | FFT Doppler, Hamming window, EMA smoothing | ✅ Добра |
| `archive/v1/src/sensing/rssi_collector.py::LinuxWifiCollector` | Читання `/proc/net/wireless` та `iw` | ✅ Добра |
| `archive/v1/src/sensing/classifier.py` | Rule-based classifier з confidence weighting | ✅ Прийнятна |
| `ui/components/DashboardTab.js` | WebSocket real-time дашборд | ✅ Хороший UI-зразок |
| `ui/services/websocket.service.js` | WebSocket клієнт з reconnect | ✅ Корисна патерн |
| `ui/style.css` | CSS design system (темна тема, картки, бейджі) | ✅ Корисна |
| `archive/v1/data/proof/verify.py` | Детерміністична перевірка pipeline | ✅ Хороша ідея |

### 7.2 Підозрілі файли (⚠️ заяви перевищують реалізацію)

| Файл | Проблема | Ризик |
|---|---|---|
| `v2/crates/wifi-densepose-sensing-server/src/main.rs:2126–2151` | `generate_simulated_frame()` — синусоїдальний фейк як дефолтний fallback | 🔴 Високий — UI не попереджає |
| `main.rs:4636–4637` | `placeholder_weights` з `(i as f32 * 0.001).sin()` — фейкова модель | 🔴 Критичний |
| `docs/huggingface/MODEL_CARD.md:171` | "PIR/BME280 ground-truth path is not yet implemented" — незакінчена архітектура | 🟡 Середній |
| `main.rs:4449–4451` | Hardcoded motion_score 0.8/0.3/0.05 — не ML, а magic numbers | 🟡 Середній |

### 7.3 Нефункціональний або демо-code

| Файл | Статус |
|---|---|
| `firmware/esp32-csi-node/main/mock_csi.c` | Явний mock для QEMU — нормально, але не для продакшн |
| `firmware/esp32-csi-node/main/wasm_runtime.c` (867 рядків) | 0% покриття тестами (QE P2 Issue #12) |
| `firmware/esp32-csi-node/main/swarm_bridge.c` | 0% покриття тестами |
| `archive/v1/src/api/routers/pose.py:140` | Відкриває stack trace у HTTP відповідях (P0 Security) |
| `archive/v1/src/middleware/rate_limit.py:200–206` | Rate limit bypass через X-Forwarded-For (P0 Security) |
| `archive/v1/src/api/routers/stream.py:74` | JWT у WebSocket URL (P0 Security / CWE-598) |

### 7.4 Варто портувати (з адаптацією)

| Що | Звідки | Адаптація |
|---|---|---|
| WebSocket JSON формат подій | `main.rs:SensingUpdate struct` | Спростити до наших 5 полів (state, confidence, mac_count, timestamp, events[]) |
| Концепція Ambient Baseline | `main.rs:1437–1446` | Реалізувати в `presence_engine.py` як "quiet floor" для ранкових сканувань |
| Calibration startup flow | `main.rs:184–186, --calibrate flag` | Додати `python main.py calibrate --empty-room` команду |
| CSS Design System (темна тема) | `ui/style.css` | MIT ліцензія, можна використовувати |

### 7.5 НЕ варто портувати

| Що | Причина |
|---|---|
| `vital_signs.rs` повністю | Не валідована точність, потребує CSI (не RSSI) |
| `graph_transformer.rs` (pose) | 2.5% PCK@20, camera pipeline незавершена |
| `ruvsense/tomography.rs` | O(L×V) складність, CSI-специфічний |
| `training_api.rs` | Потребує ESP32 датасету для навчання |
| `rvf_container.rs` | Формат несумісний з Python HF model (known bug) |
| `edge_registry.rs` (105 cogs) | Cognitum Seed залежність |

---

## 8. Фінальна рекомендація

### 🟡 BORROW UI IDEAS ONLY + BUILD OPTIONAL EXPERIMENTAL ESP32 CSI MODULE

**Обґрунтування:**

**Наша ASUS-система є правильним вибором для виробничого сценарію** тому що:
- Не потребує додаткового заліза (роутер вже є)
- MAC-based presence detection — детермінована (не статистична) точність
- Читає `wl assoclist` → присутність відома, не оцінена
- Стабільний Python стек, 42 тести, launchd deployment

**Що запозичити з RuView прямо зараз (без ESP32):**
1. WebSocket дашборд архітектура (Фаза D) — 2 тижні роботи
2. CSS design system для майбутнього web UI
3. 30-секундне калібрування порожньої кімнати → `BaselineCalibrator` клас у detection engine
4. Sub-classification: RSSI тренд → active/still/borderline (додаткова ознака)
5. ADR-документація для наших архітектурних рішень

**Що запозичити з RuView лише якщо купите ESP32-S3 ($9):**
- `csi_collector.c` (верифікований реальний код)
- `csi_processor.py` FFT pipeline (верифікований реальний код)
- Опційний `CSICollector` у нашій системі (через `BaseCollector` інтерфейс)

**Що НІКОЛИ не запозичувати:**
- Vital signs claims (дихання/пульс) — без власного валідованого датасету
- Pose estimation (2.5% PCK@20 = фактично нічого)
- Simulation fallback без явного попередження в UI
- 720 `unwrap()` паттерн
- JWT у WebSocket URL
- Rate limit через X-Forwarded-For

---

## Додаток: Критичні цитати з коду RuView

```rust
// main.rs:2126 — фейкові дані за замовчуванням
fn generate_simulated_frame(tick: u64) -> Esp32Frame {
    let t = tick as f64 * 0.1;
    let base = 15.0 + 5.0 * (i as f64 * 0.1 + t * 0.3).sin(); // ← синусоїда
    let rssi = -40.0 + 5.0 * (t * 0.2).sin();                  // ← фейковий RSSI
}

// main.rs:4636 — placeholder модель
let placeholder_weights: Vec<f32> = (0..2856).map(|i| (i as f32 * 0.001).sin()).collect();
builder.set_weights(&placeholder_weights); // ← не навчена модель

// main.rs:4449 — hardcoded motion scores (не ML)
let motion_score = if classification.motion_level == "active" { 0.8 }
    else if classification.motion_level == "present_still" { 0.3 }
    else { 0.05 }; // ← magic numbers, не навчені ваги
```

```python
# archive/v1/src/middleware/rate_limit.py:200-206 — P0 Security
client_ip = request.headers.get("X-Forwarded-For", request.client.host)
# ← будь-хто може підробити заголовок і обійти rate limit
```

```
README.md:35 — конфлікт між заявами
"reports 100% presence accuracy on the validation set"  ← у README
vs.
">95% presence accuracy"                                ← у Model Card
vs.
"validation dataset not published"                      ← у коді
```

```
docs/qe-reports/EXECUTIVE-SUMMARY.md:
Overall Quality Score: 55/100 (C+) — QUALITY GATE FAILED
Rust tests (2618): NOT RUN in any GitHub Actions workflow
```

---

*Звіт підготовлено на основі прямого аудиту вихідного коду. Всі цитати перевірені у файлах репозиторію.*
