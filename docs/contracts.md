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
