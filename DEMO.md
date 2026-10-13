# Shanba demosi — ssenariy (run-of-show)

## Demo oldidan (30 daqiqa oldin)
1. `./scripts/dev_up.sh` — hammasi yonadi, ngrok URL Vapi'ga avtomatik yoziladi.
2. Brauzerda `http://localhost:8000/dashboard/` → email va parol bilan kiring (`.run/tenant.txt`).
3. **Isinish uchun 1 ta qo'ng'iroq**: dashboard → «🎙 Поговорить с AI» — natija va Telegram'ni tekshiring.
4. Telefon zaryadlangan, internet barqaror, kompyuter uyquga ketmaydi (`caffeinate -d`).

## Jonli demo (10–12 daqiqa)
| Qadam | Nima qilasiz | Nima ko'rsatadi (HR mezoni) |
|---|---|---|
| 1 | Dashboard → **Подключения**: hammasi yashil | Tizim tayyor, multi-tenant |
| 2 | «🎙 Поговорить с AI» → **«AI звонит клиенту»**, ism kiriting, «Алло» deng (yoki Twilio ulansa — haqiqiy telefonga `Исходящий звонок`) | 2, 3 — AI o'zi qo'ng'iroq qiladi, rus tilida tabiiy salomlashish |
| 3 | Natashaning gapini **bo'ling**, kutilmagan savol bering ("сколько стоит?") | 4 — barge-in, skriptga qaytish |
| 4 | Talabni ayting: tuman, byudjet, "для себя" | 5, 6 — aktuallik va saralash savollari |
| 5 | "Хочу посмотреть на этой неделе" deng → suhbat **davomida** Telegram'ga 🔴 "Клиент на линии"; tugagach 🔥 HOT kartochka + audio yozuv | 8 — real-time handoff |
| 6 | Dashboard → **Звонки** → qo'ng'iroqni oching: audio, transcript, AI-резюме, tuman/byudjet/maqsad | 7, 9 — structured natija |
| 7 | Ikkinchi qo'ng'iroq: "уже купил, неактуально" | 5 — NOT_INTERESTED, Telegram'ga **kelmaydi** |
| 8 | **Обзор**: KPI, voronka, qo'ng'iroq/HOT-lid tannarxi | 10 + pilot metrikalari |
| 9 | **Контакты** → CSV import (mahalliy formatdagi raqamlar ham), **Кампании** → kampaniya yaratish | Pilot (300–500 kontakt) tayyorligi |
| 10 | Suhbatda "перезвоните завтра в шесть" deng → Telegram'ga 📅, **Кампании**'da "Перезвоны (AI)" — AI o'zi qayta qo'ng'iroq qiladi | Follow-up avtomatlashtirish |
| 11 | Qo'ng'iroqni oching: **AI bahosi (1–10)**, kayfiyat, e'tirozlar, keyingi qadam; lid bosqichini "Встреча" qiling → CRM'ga `lead.updated` | AI sifat nazorati + CRM |

## Arxitektura haqida 1 daqiqada aytish
- Modulli monolit (DDD bounded contexts), har bir agentlik — alohida tenant: o'z raqami, assistenti, Telegram guruhi, qoidalari, API kaliti. Kodda hech narsa hardcode emas.
- LLM faqat faktlarni ajratadi, HOT/WARM/COLD ni **deterministik qoidalar** belgilaydi — tushuntirsa bo'ladi, test qilingan.
- Transactional outbox: Telegram/CRM o'chib qolsa ham lid yo'qolmaydi (retry + dead-letter).
- Webhook idempotent (Vapi qayta yuborsa ham dublikat yo'q), secret bilan himoyalangan.
- 95+ avtomatik test (CI har bir push'da), Docker image, bitta buyruq bilan ishga tushadi.

## Agar nimadir ishlamasa (zaxira reja)
- **Qo'ng'iroq ulanmasa:** dashboard'dagi isinish qo'ng'irog'ini ochib ko'rsating (audio + transcript).
- **Telegram kelmasa:** `tail -f .run/worker.log` — xato sababi yoziladi; Telegram kechiksa ham outbox qayta yuboradi.
- **ngrok uzilsa:** `./scripts/dev_down.sh && ./scripts/dev_up.sh` (URL avtomatik yangilanadi).

## Savollarga tayyor javoblar
- **Narx:** Vapi har qo'ng'iroq narxini qaytaradi → dashboard'da real "цена звонка" va "цена HOT-лида".
- **Masshtab:** dialer bir vaqtdagi qo'ng'iroqlar limiti, qo'ng'iroq oynasi (Toshkent vaqti), qayta urinish va DNC bilan; yangi agentlik — admin API orqali bir necha daqiqada.
- **CRM:** har bir natija CRM webhook'iga outbox orqali yuboriladi (Idempotency-Key bilan); keyingi sprintda AmoCRM/Bitrix24 konnektorlari.
- **Chiquvchi qo'ng'iroqlar O'zbekistonga:** Twilio/Telnyx raqami ulansa bo'ldi — kod tayyor (`/calls/trigger`, kampaniyalar).
