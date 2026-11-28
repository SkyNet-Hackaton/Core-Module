# Контракты интеграции v1 — согласовать с командой

## Данил → Core

`POST /v1/voice/events`, Content-Type application/json. Одна финальная реплика — одно событие, строго последовательно в рамках звонка; при сетевом повторе тот же event_id и payload. STT partial не отправлять. Пример:

```json
{"event_id":"evt-001","call_id":"demo-001","type":"call.started"}
```

```json
{"event_id":"evt-002","call_id":"demo-001","type":"speech.final","text":"После оплаты нет интернета"}
```

Типы: `call.started`, `speech.final`, `speech.interrupted`, `call.ended`. Ответ:

```json
{"call_id":"demo-001","state":"collect","text":"Платёж уже отображается в личном кабинете?","action":"listen","request_ids":[]}
```

Озвучивать `text` при непустом значении. `listen`: ожидать следующую реплику; `stop_tts`: остановить воспроизведение; `handoff_ready`: карточка сохранена, есть department/request_id; переход в реальную телефонию выполняет Voice после проверки доступности; `end`: завершить сессию. `confirmation_id` присутствует при запросе подтверждения. При перебивании Voice должен сам сразу остановить звук и передать событие Core. Не проигрывать повторный ответ на повтор события дважды. Не утверждать, что оператор подключён, пока Voice реально не перевёл звонок. Передача АТС и availability пока не реализованы.

## Core → Сергей

`POST` на URL из `AI_URL` (предложение `http://127.0.0.1:8001/v1/analyze`). Таймаут 4 секунды на запрос. Без URL используется MockAI. Вход:

```json
{"text":"Ага, деньги на месте. Но ни телефон, ни ноутбук не грузят","mode":"jev","allowed_actions":["clarify","collect","answer","handoff"],"context":{"state":"collect","active_category":"billing","pending_field":"payment_status","issues":{},"history":[],"identity_status":"unverified","rules":[]}}
```

Выход (см. ai-analysis.schema.json):

```json
{"intents":["billing","technical"],"confidence":0.96,"action_confidence":0.95,"action":"collect","selected_category":null,"facts":[{"category":"billing","key":"payment_status","value":"зачислен","evidence":"деньги на месте"},{"category":"technical","key":"symptom","value":"нет доступа в интернет","evidence":"не грузят"},{"category":"technical","key":"devices","value":"телефон, ноутбук","evidence":"ни телефон, ни ноутбук"}],"answer_id":null,"suggested_reply":null}
```

`mode=jev` — классификатор, `mode=llm` — fallback с контекстом, правилами и RAG. Оценки 0–1, их калибровку согласовать. `selected_category` только если клиент действительно выбрал приоритет. `evidence` — точная цитата текущей реплики. Исправления: вернуть новое полное значение поля с цитатой поправки. Не повторять старые факты без новой реплики. Допустимые поля см. core/config.py. `payment_status`: зачислен/не зачислен/неизвестно. Core не выполняет side effects из ответов AI. `answer_id` только payment_methods/connection_info (ссылки из задания). `suggested_reply` зарезервирован, не озвучивается автоматически. Не передавать секреты и реальные данные. Расширение проверяемых ответов и внутренних API согласовать отдельно. Mock — не JEV и не LLM.

## Аня → Core

Core — источник карточек; CRM не создаёт дубли, читает данные по REST. Для MVP polling 1–2 с или ручное обновление. Возможен same-origin proxy. Все поля snake_case. Пример реального ответа — docs/demo-output.txt.

| Метод | Endpoint | Назначение |
|---|---|---|
| GET | /v1/crm/requests?department=support&status=waiting_employee | Очередь |
| GET | /v1/crm/requests/{request_id} | Карточка |
| GET | /v1/calls/{call_id} | Весь контекст звонка |
| GET | /v1/crm/drafts | Отдельные неподтверждённые потребности |
| PATCH | /v1/crm/requests/{request_id}/status | Статус и заметка |
| POST | /v1/crm/requests/{request_id}/reviews | Замечание |
| GET | /v1/crm/stats | Сводка |
| GET | /v1/rules | Правила |
| POST | /v1/rules | Черновик правила |
| POST | /v1/rules/{rule_id}/activate?test_evidence=... | Активация после ручной проверки |

Обновление статуса: `{"status":"in_progress","note":"Взято в работу"}`. Замечание: `{"target":"ai","comment":"Нужно уточнять адрес","turn_id":null}`. Правило: `{"category":"technical","required_fact":"address","reason":"Нужно проверить адрес","review_id":"<id замечания>"}`. Коды очередей: support (техподдержка), billing (платежи), sales (подключение), business (коммерческие предложения), general (общая). Сотрудник видит summary, facts, secondary_needs, transcript, open_questions, recommendation, sources. Статистика считает подтверждённые карточки, а не звонки. Статус ожидания и отмена не равны неуспешному обслуживанию. API для учебного контура, авторизация пока отсутствует.

## Дополнения v0.2 (согласовать до интеграции)

Старые URL и обязательные поля сохранены. Voice может дополнительно сообщить результат реальной попытки перевода:

```json
{"event_id":"evt-010","call_id":"demo-001","type":"handoff.connected","request_id":"ID из ответа handoff_ready"}
```

При невозможности перевода — `handoff.failed` с тем же `request_id`. Core принимает результат только для назначенной карточки. `handoff_failed` — предложение повторить попытку/завершить; `handoff_connected` — управление разговором передано сотруднику, Voice больше не отправляет реплики в Core. После `action=end` допустимо прислать `call.ended`. Новый `answer_followup` — ожидание ответа на вопрос, достаточно ли информации. `action` использует прежние значения. Если подтверждено несколько обращений, фактический перевод относится к первой выбранной потребности. Наличие карточки не доказывает, что сотрудник подключился.

AI: в context добавлено `base_policies` (массив базовых правил), поля technical.goal и technical.urgency. Схема ответа AI не менялась. Модель не должна трактовать `selected_category` как произвольный выбор за клиента. `suggested_reply` не озвучивается. Уточните поддержку дополнительных полей контекста в валидаторе Сергея.

CRM: карточка теперь содержит `priority_evidence`, `call_state`, `call_ended_at`, `handoff` и обновляемый `transcript`. Подтверждённый снимок facts/summary не перезаписывается поздними репликами. `secondary_needs` остаётся снимком при подтверждении; актуальное состояние по GET /v1/calls/{call_id}. `GET /v1/policies` — обязательные системные правила; `POST /v1/rules/{rule_id}/retire?reason=...` — отключение активного правила для новых звонков. Активация по-прежнему требует ручного подтверждения факта проверки, не является автоматическим QA-gate. Действующие звонки сохраняют снимок правил.

## Дополнения v0.3 (обратно совместимые с запросами v0.2)

**Данил.** `call.started` принимает необязательный `caller_phone`. Только для вымышленных номеров. `call_id`, `event_id`, типы событий и действия не изменены. Отсутствие номера, отсутствие совпадения и несколько совпадений не препятствуют обычному сбору обращения. Не считать Caller ID удостоверением личности. Пример: `{"event_id":"evt-001","call_id":"demo-01","type":"call.started","caller_phone":"+70000000001"}`. Номер не возвращается в ответе и не сохраняется как открытое поле события.

**Сергей.** В `Analysis` добавлен необязательный массив `source_ids` (по умолчанию `[]`). Допустимые идентификаторы и утверждённые тексты — `GET /v1/knowledge/catalog`. Core принимает только известные ID соответствующей категории, удаляет дубликаты, не озвучивает `suggested_reply`. `answer_id` остаётся прежним. При наличии проверенного демо-договора и активного сценария обслуживания существующего абонента Core может добавлять в `context` необязательный объект `verified_context`: `{"scope":"verified_caller_contract","facts":{"service_status":{"value":"active","source":"demo_internal_api"},"latest_payment_status":{"value":"credited","source":"demo_internal_api"},"line_status":{"value":"unknown","source":"demo_internal_api"}}}`. В нём нет имени, телефона, адреса или ID договора. Необходимо принимать дополнительные поля контекста. `latest_payment_status` описывает последний учётный платёж тестового договора, а не произвольный платёж, о котором рассказал клиент. Не подменять факты клиента и не делать безусловных выводов. Полноценный внешний RAG ещё не подключён.

**Аня.** Новые поля карточки: `customer` (`null` или `{id,name}`), `contract` (`null` или `{id,address}`), `internal_facts` (объект с `value`, `source`, `contract_id`), `knowledge_refs` (список ID из каталога), `callback` (`null` или `{scheduled_at,note,created_at,status,closed_at?}`), `employee_transcript` (массив реплик). `address_check` опционально для подключения: `{address,availability,max_speed_mbps,source,synthetic}`. `internal_scope` опционально: `verified_caller_contract` либо `reported_scope_mismatch`. `identity_status=verified` относится к проверке звонящего на тестовом договоре, а не автоматически к любому адресу или любой потребности. Обрабатывайте отсутствие новых полей на карточках v0.2. `transcript` сохраняет историю AI-звонка; `employee_transcript` добавляется отдельно. `sources` — прежние URL; `knowledge_refs` — принятые ссылки по ID из предложения AI, не гарантия релевантности или фактического извлечения RAG.

| Метод | Endpoint | Формат |
|---|---|---|
| POST | `/v1/crm/requests/{id}/callback` | `{"scheduled_at":"2099-01-01T10:00:00+03:00","note":"Перезвонить"}` — назначение/перенос учебного обратного звонка |
| POST | `/v1/crm/requests/{id}/employee-turns` | `{"event_id":"emp-001","speaker":"employee","text":"Проверяю состояние линии"}` — отдельная история сотрудника; speaker также `client` |
| GET | `/v1/knowledge/catalog` | Список разрешённых справочных материалов |
| GET | `/v1/demo/availability?address=...` | Синтетическая доступность и максимальная скорость по точному адресу |
| POST | `/v1/demo/calls/{call_id}/verify` | Учебное доверенное событие; `{"contract_id":"DEMO-1001"}`; заголовок `X-Demo-Identity-Token` |

Обратный звонок требует будущего времени с UTC offset; дата сохраняется в UTC. Назначение переводит карточку в `waiting_callback`. Переход из этого статуса закрывает ожидание, но не доказывает фактического звонка. Реальный вызов не выполняется. Реплики сотрудника добавляются только в `in_progress`, повтор события с тем же телом идемпотентен, иное тело с тем же ID — 409. Замечание может ссылаться и на реплику сотрудника. Синтетическая верификация выключена, если `DEMO_IDENTITY_TOKEN` пуст. Она вызывается тестовым доверенным клиентом, не AI, не браузерным CRM и не клиентом по голосу. Токен не является заменой авторизации. См. `demo-systems.md`.

Общий API всё ещё без аутентификации и RBAC, только закрытая учебная среда. В браузере предпочтителен прокси; можно задать `CORE_CORS_ORIGINS=http://localhost:3000` с точным списком доверенных origin. `compose.yaml` по умолчанию публикует Core на loopback; отдельный AI-контейнер опционален.

## Дополнение v0.4 (не меняет payload v1)

- `/health/live` и `/health/ready`: новые проверки состояния. `AI_HEALTH_URL` опционален; без него AI не проверяется.
- По умолчанию старые запросы работают без токенов в закрытом демо. Если включён `CORE_AUTH_ENABLED=1`, Voice отправляет Bearer-токен роли voice, CRM — токен employee/supervisor через серверный proxy, AI при обращении к Core — токен ai. Core может отдельно отправлять `AI_TOKEN` на сервис Сергея.
- 401 означает отсутствие/неверность токена, 403 — недостаточную роль. Форматы событий и ответов не изменились.
- Подробные роли и настройка: [infrastructure.md](infrastructure.md).
