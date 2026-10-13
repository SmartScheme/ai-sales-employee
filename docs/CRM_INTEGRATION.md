# Интеграция с CRM

AI Sales Employee подключается к **любой** CRM в обе стороны:

| Направление | Как |
|---|---|
| CRM → AI | REST API с ключом агентства: загрузка контактов, запуск звонков, кампании |
| AI → CRM | Подписанный webhook: событие после **каждого** звонка и при смене этапа лида |

Если у CRM нет своего webhook-приёмника (AmoCRM, Bitrix24, Kommo, HubSpot …) — используйте
n8n / Make / Zapier как адаптер (рецепты ниже).

---

## 1. AI → CRM: webhook

Настраивается администратором платформы:

```http
PATCH /api/v1/admin/tenants/{tenant_id}
X-Admin-Key: …
{"crm_webhook_url": "https://crm.agency.uz/ai-calls"}
```
В ответе — `crm_webhook_secret` (`whsec_…`), передайте его разработчику CRM.
Проверка без реального звонка: `POST /api/v1/admin/tenants/{id}/crm-webhook/test`.
Смена секрета: `POST /api/v1/admin/tenants/{id}/crm-webhook/rotate-secret`.

### Заголовки запроса
| Заголовок | Значение |
|---|---|
| `X-ASE-Event` | `call.completed` или `lead.updated` |
| `X-ASE-Timestamp` | Unix-время отправки (секунды) |
| `X-ASE-Signature` | `sha256=<hex HMAC-SHA256(secret, timestamp + "." + raw_body)>` |
| `Idempotency-Key` | = `event_id` (один и тот же при повторах) |

### Событие `call.completed` (version 1)
Отправляется после **каждого** завершённого звонка — в том числе если клиент не ответил.

```json
{
  "event_id": "5b0c…",              "event": "call.completed",   "version": 1,
  "occurred_at": "2026-10-13T09:45:28Z",
  "tenant": {"id": "c7de…", "slug": "premium-estate"},
  "call": {
    "id": "1408…", "provider_call_id": "01a1…", "direction": "OUTBOUND",
    "status": "COMPLETED",            "is_answered": true,
    "duration_seconds": 148,          "ended_reason": "assistant-said-end-call-phrase",
    "created_at": "…", "ended_at": "…", "cost_usd": 0.157, "campaign_id": null,
    "agent_actions": [{"type": "notify_manager_now", "reason": "…", "at": "…"}]
  },
  "contact": {"id": "…", "phone_number": "+998901234567", "first_name": "Алишер",
              "crm_external_id": "AMO-42"},
  "qualification": {
    "category": "HOT",                "is_relevant": true,
    "target_region": "Юнусабад",      "budget": "120 000 $",   "purpose": "OWN_USE",
    "follow_up_needed": false,        "follow_up_reason": null,
    "manager_handoff_needed": true,   "manager_handoff_reason": "…",
    "lead_stage": "NEW"
  },
  "summary": "Клиент ищет 3-комнатную квартиру в Юнусабаде…",
  "transcript": [{"role": "assistant", "text": "…"}, {"role": "user", "text": "…"}]
}
```
* `status`: `COMPLETED`, `NO_ANSWER`, `BUSY`, `VOICEMAIL`, `FAILED`.
* `qualification` = `null`, если разговора не было.
* `category`: `HOT`, `WARM`, `COLD`, `NOT_INTERESTED`.
* `crm_external_id` — ваш ID, переданный при загрузке контакта: по нему ищите карточку в CRM.

### Событие `lead.updated`
Менеджер сменил этап или комментарий в панели. Та же структура `call`/`contact`/`qualification`
(без `transcript`/`summary`) плюс `qualification.manager_note`.
Этапы: `NEW`, `IN_PROGRESS`, `MEETING`, `WON`, `LOST`.

### Доставка
* Ответьте `2xx` за 10 секунд. `429`/`5xx`/таймаут → повтор с растущей паузой
  (5 с, 10 с, 20 с … до 10 мин, до 8 попыток). Другие `4xx` → без повторов.
* Доставка «как минимум один раз»: дедуплицируйте по `event_id`.
* Отклоняйте запросы с `X-ASE-Timestamp` старше 5 минут (защита от повторной отправки).

### Проверка подписи

**Python**
```python
import hashlib, hmac, time

def verify(secret: str, body: bytes, timestamp: str, signature: str) -> bool:
    if abs(time.time() - int(timestamp)) > 300:
        return False
    mac = hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256)
    return hmac.compare_digest("sha256=" + mac.hexdigest(), signature)
```

**Node.js**
```js
const crypto = require("crypto");
function verify(secret, rawBody, timestamp, signature) {
  if (Math.abs(Date.now() / 1000 - Number(timestamp)) > 300) return false;
  const mac = crypto.createHmac("sha256", secret).update(`${timestamp}.`).update(rawBody).digest("hex");
  const expected = Buffer.from(`sha256=${mac}`);
  const given = Buffer.from(signature || "");
  return expected.length === given.length && crypto.timingSafeEqual(expected, given);
}
```

**PHP**
```php
function verify(string $secret, string $body, string $ts, string $sig): bool {
    if (abs(time() - (int)$ts) > 300) return false;
    $expected = 'sha256=' . hash_hmac('sha256', $ts . '.' . $body, $secret);
    return hash_equals($expected, $sig);
}
```
Подпись считается по **сырому** телу запроса — не парсите и не пересериализуйте JSON до проверки.

---

## 2. CRM → AI: REST API

Заголовок `X-API-Key: sk_live_…` (ключ агентства; выдаёт админ: `POST /api/v1/admin/tenants/{id}/api-keys`).
Полная схема: `https://<домен>/docs`.

| Задача | Запрос |
|---|---|
| Загрузить/обновить контакты (до 5000, с ID из CRM), сразу в кампанию | `POST /api/v1/contacts/import` `{"contacts":[{"phone_number":"+998…","first_name":"…","crm_external_id":"AMO-42"}],"campaign_id":"…"}` |
| Позвонить одному клиенту сейчас | `POST /api/v1/calls/trigger` `{"phone_number":"+998…","first_name":"…"}` |
| Кампания обзвона | `POST /api/v1/campaigns` → `POST /campaigns/{id}/contacts` → `POST /campaigns/{id}/start` |
| Не звонить клиенту | `PATCH /api/v1/contacts/{id}` `{"do_not_call": true}` |
| Забрать звонки / лиды | `GET /api/v1/calls?lead_status=HOT&since=…`, `GET /api/v1/calls/{id}` |
| Выгрузка | `GET /api/v1/calls/export.csv` |
| Статистика пилота | `GET /api/v1/stats` |
| Удалить данные клиента | `DELETE /api/v1/contacts/{id}` |

Номера — в формате E.164 (`+998901234567`); пробелы, скобки и `00` в начале нормализуются.

---

## 3. Готовые рецепты

**Bitrix24** (n8n/Make, без кода): Webhook-триггер → проверка подписи (Code-нода с примером
выше) → `crm.lead.add` / `crm.lead.update` через входящий вебхук Bitrix24
(`TITLE` = категория + район, `PHONE` = `contact.phone_number`, `COMMENTS` = `summary`,
`UF_*` = бюджет/цель). Связь — по `crm_external_id`.

**AmoCRM / Kommo**: Webhook-триггер → поиск контакта по `crm_external_id` или телефону →
сделка в воронке по `qualification.category` (HOT → «Горячие», WARM → «В работе»),
примечание = `summary`. Обратно: смена этапа сделки в AmoCRM → `PATCH /api/v1/contacts/{id}`
или follow-up звонок через `/calls/trigger`.

**Google Sheets / BI**: `GET /api/v1/calls/export.csv` по расписанию или webhook → строка.

Нативные коннекторы AmoCRM и Bitrix24 (OAuth, синхронизация воронок) — следующий этап;
формат событий выше останется совместимым (`version: 1`).
