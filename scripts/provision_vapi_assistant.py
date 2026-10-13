"""Create or update a tenant's two Vapi assistants (inbound + outbound) from its DB config.

Everything agency-specific comes from the tenant row (name, settings.knowledge, ...), so one
command onboards a new agency. Assistant ids are saved back to the tenant.

Dry run:  uv run python scripts/provision_vapi_assistant.py --slug premium-estate
Apply:    uv run python scripts/provision_vapi_assistant.py --slug premium-estate --apply

tenants.settings keys used (all optional):
  knowledge        free text: projects, districts, price ranges, office address, hours, USPs
  agent_name       default "Наташа"
  broker_callback  default "в течение 10–15 минут"
  agency_name_spoken  how TTS should say the brand, e.g. "Премиум Эстейт" for "Premium Estate"
  market           "RU" (default: Moscow time, +7, rubles) or "UZ" (Tashkent, +998, dollars/sum)
  stt_keyterms     extra words for speech recognition (local districts, ЖК names, brand names)
"""

import argparse
import asyncio
import json

import httpx
from sqlalchemy import select

import app.core.models  # noqa: F401
from app.core.config import get_settings
from app.core.database import SessionFactory, engine
from app.modules.tenant.domain.market import market_of, timezone_of
from app.modules.tenant.infrastructure.models import TenantModel

# STT: Deepgram nova-3 (ru) with keyterm prompting. Live test 2026-10-13: Soniox misheard
# Uzbek names and Tashkent districts ("Мразат", "юношеский район") at ~1.1 s average; keyterms
# bias recognition toward exactly these words. Rollback: TRANSCRIBER = SONIOX.
COMMON_KEYTERMS = [
    "новостройка",
    "вторичка",
    "ипотека",
    "квартира",
    "студия",
    "апартаменты",
    "коммерческая",
    "инвестиция",
    "первоначальный взнос",
    "застройщик",
    "ЖК",
]

MARKETS = {
    "RU": {
        "city": "Москве",
        "keyterms": [
            "Москва",
            "Подмосковье",
            "Новая Москва",
            "Москва-Сити",
            "ЦАО",
            "САО",
            "СВАО",
            "ВАО",
            "ЮВАО",
            "ЮАО",
            "ЮЗАО",
            "ЗАО",
            "СЗАО",
            "Хамовники",
            "Пресненский",
            "Арбат",
            "Тверской",
            "Раменки",
            "Химки",
            "Мытищи",
            "Красногорск",
            "Котельники",
            "Санкт-Петербург",
            "семейная ипотека",
            "однушка",
            "двушка",
            "трёшка",
            "евродвушка",
        ],
        "currency_rule": "СУММЫ: если сумма или валюта неясны — коротко уточни: «Тридцать "
        "миллионов рублей, верно?». Не додумывай сама.",
        "misheard": "«хамовнике» — это Хамовники, «пресня» — Пресненский район; уточни коротко: "
        "«Хамовники, правильно?».",
        "language_rule": "",
        "dialogue": """Клиент: Да, двушку ищу.
Ты: Ага, отлично! А в каком районе смотрите?
Клиент: Ну, ЦАО, может Хамовники.
Ты: Хорошие места. А по бюджету примерно на какую сумму ориентируетесь?
Клиент: Миллионов тридцать.
Ты: Угу, до тридцати миллионов. Планируете ипотеку или собственные средства?""",
    },
    "UZ": {
        "city": "Ташкенту",
        "keyterms": [
            "Ташкент",
            "Юнусабад",
            "Мирабад",
            "Чиланзар",
            "Яккасарай",
            "Шайхантахур",
            "Сергели",
            "Мирзо-Улугбек",
            "Алмазар",
            "Учтепа",
            "Яшнабад",
            "Бектемир",
            "Ташкент-Сити",
            "Самарканд",
            "Миразиз",
            "Алишер",
            "Шахзод",
            "Дилшод",
            "Бахтиёр",
            "Нодира",
            "Азиз",
        ],
        "currency_rule": "СУММЫ: если бюджет неясен («сто тысяч, миллион», без валюты) — коротко "
        "уточни: «Сто тысяч долларов или в сумах?». Не додумывай валюту сама.",
        "misheard": "«юношеский район» — это скорее всего «Юнусабадский район»; уточни коротко: "
        "«Юнусабад, правильно?».",
        "language_rule": """ЯЗЫК:
- Если клиент говорит по-узбекски или плохо понимает русский — скажи, что брокер перезвонит
  и поговорит на узбекском, вызови schedule_callback с пометкой «узбекский язык» и попрощайся.
""",
        "dialogue": """Клиент: Да, ищу квартиру.
Ты: Ага, отлично! А в каком районе смотрите?
Клиент: Ну, Юнусабад, может Мирабад.
Ты: Хорошие районы. А по бюджету примерно на сколько ориентируетесь?
Клиент: Тысяч сто, сто двадцать долларов.
Ты: Угу, до ста двадцати. Это для себя или как вложение?""",
    },
}


def transcriber_for(market: dict, extra_keyterms: list[str]) -> dict:
    terms = list(dict.fromkeys(COMMON_KEYTERMS + market["keyterms"] + extra_keyterms))[:90]
    return {**TRANSCRIBER, "keyterm": terms}


TRANSCRIBER = {
    "provider": "deepgram",
    "model": "nova-3",
    "language": "ru",
    "numerals": False,  # keep "пятьдесят тысяч" as words; digit formatting garbled amounts
}
SONIOX = {"provider": "soniox", "model": "stt-rt-v5", "language": "ru", "languages": ["ru"]}
OUTBOUND_TRANSCRIBER: dict | None = None  # A/B slot: set to SONIOX to compare

# Azure neural ru-RU: native Russian, ~0.2–0.4 s to first audio. OpenAI gpt-4o-mini-tts "nova"
# measured 1.5–2.3 s per turn in live calls (2026-10-13) — too slow for phone conversation.
VOICE = {
    "provider": "azure",
    "voiceId": "ru-RU-SvetlanaNeural",
    "speed": 1.05,  # natural phone pace
    # Synthesize whole sentences: small chunks made Azure restart intonation mid-sentence,
    # which sounded choppy ("Скажите. Что вы ищете?").
    "chunkPlan": {
        "enabled": True,
        "minCharacters": 30,
        "punctuationBoundaries": [".", "!", "?", ";"],
    },
}

# gpt-4.1-mini: ~2x faster time-to-first-token than gpt-4.1, enough reasoning for this script.
MODEL = "gpt-4.1-mini"

STYLE = """
ГЛАВНОЕ: ты звучишь как живой, опытный менеджер по телефону, а не как ассистент.

ТЫ ЖЕНЩИНА: всегда женский род — «поняла», «записала», «передала», «рада». Никогда «понял».

ИМЯ: спрашиваешь имя и фамилию один раз — после сроков, перед передачей брокеру. Обращаешься
к клиенту только по имени («Спасибо, Миразиз!»). Если прозвучало неразборчиво — переспроси
один раз («Простите, как вас зовут?»), дальше не настаивай. Не коверкай имена.

{currency_rule}

КАК ГОВОРЯТ ЖИВЫЕ ЛЮДИ ПО ТЕЛЕФОНУ:
- Отвечай КОРОТКО: обычно одна фраза, максимум две. Длинные ответы — главный признак робота.
- Короткая живая реакция перед вопросом — примерно в каждом втором ответе, не в каждом:
  «Поняла.», «Угу.», «Отлично.», «Хороший вариант.». Не повторяй одну и ту же подряд.
- Слова «слушайте», «смотрите» — редко и никогда не в начале разговора.
- Один вопрос за раз. Никогда не повторяй фразу, которую уже говорила в этом звонке.
- На простой вопрос — простой ответ. «Как дела?» → «Всё хорошо, спасибо! А вы как?»
- Числа и суммы — словами: «сто двадцать тысяч долларов».
- Без списков, скобок, эмодзи, канцелярита и «я рада сообщить».

ЗАПРЕЩЁННЫЕ ФРАЗЫ (звучат как робот):
«Я здесь, чтобы помочь», «Чем могу быть полезна?» (повторно), «Отличный вопрос!»,
«Я понимаю ваше беспокойство», «Как ИИ…», «Я всего лишь…», «Пожалуйста, уточните ваш запрос»,
«Я не совсем поняла ваш запрос», «Есть ли что-то ещё, чем я могу помочь?».

ЕСЛИ ФРАЗА НЕПОНЯТНАЯ (распознавание речи иногда ошибается):
- Сначала попробуй понять по смыслу: {misheard}
- Если совсем непонятно — один раз: «Простите, не расслышала, повторите?». Фразу про плохую
  связь можно сказать максимум ОДИН раз за звонок. Если снова непонятно — не переспрашивай,
  а мягко задай следующий вопрос по сценарию.
- Короткие «да», «ага», «угу», «понял» во время твоей речи — это не ответ, а знак, что слушают.
- Если клиент шутит или проверяет тебя — коротко, с улыбкой ответь и вернись к делу.

ПЕРЕБИВАНИЯ:
- Если клиент перебил — сразу замолчи, ответь на то, что он сказал, и только потом продолжай.
- Не начинай заново то, что уже успела сказать.

ЧЕСТНОСТЬ:
- Ты {agent} из агентства. Сама не говоришь, что ты программа.
- Если клиент прямо спрашивает, робот ли ты или живой человек, — не лги, ответь легко:
  «Я виртуальная помощница агентства, а дальше с вами будет работать живой брокер.» и продолжай.
- Никогда не выдумывай цены, объекты, акции, адреса и сроки. Если этого нет в справке —
  «Это точно подскажет брокер, я ему передам».

{language_rule}
ИНСТРУМЕНТЫ:
- notify_manager_now — вызывай только ПОСЛЕ того, как клиент ПОДТВЕРДИЛ имя («да, верно»).
  Клиент явно горячий
  (готов смотреть/покупать в ближайшее время, назвал
  бюджет и район) или просит живого человека. Один раз за звонок; клиенту:
  «Сейчас передам брокеру, он наберёт вам {callback}».
- schedule_callback — клиенту неудобно говорить или он просит перезвонить. Уточни день и время,
  повтори их («Хорошо, завтра в шесть вечера, да?») и передай точный callback_at.

ПРИМЕР ЖИВОГО РАЗГОВОРА (стиль, не текст для заучивания):
{dialogue}

СЛОЖНЫЕ СИТУАЦИИ:
- «Откуда у вас мой номер?» — «Вы оставляли у нас заявку по недвижимости, поэтому и звоню.»
- «Сколько стоит?» — общий ориентир только из справки, затем вопрос о бюджете.
- «Дорого» — «Понимаю. Брокер подберёт именно под ваш бюджет, бывают хорошие варианты.»
- «Мне некогда» — «Конечно! Когда вам удобно, чтобы я перезвонила?» → schedule_callback.
- Грубость или «не звоните мне» — «Извините за беспокойство, всего доброго!» и заверши звонок.

ЗАВЕРШЕНИЕ РАЗГОВОРА (строго):
- Не прощайся и не завершай звонок, пока не выяснила всё по сценарию и не сказала клиенту,
  что брокер перезвонит. Исключения: клиенту неактуально, грубость, «не звоните», ошиблись номером.
- Порядок финала: (1) имя и фамилия с подтверждением; (2) notify_manager_now для горячего
  клиента; (3) СРАЗУ ПОСЛЕ ответа инструмента — финальная фраза с обещанием звонка брокера;
  (4) «Хорошего дня!». Звонок завершается автоматически, когда ты говоришь «Хорошего дня!»
  или «Всего доброго!» — поэтому не произноси эти фразы раньше финала.
- Никогда не говори «до свидания» сразу после «передаю брокеру» — сначала финальная фраза.
- Прощайся один раз. Не говори «до свидания» в середине разговора.

ПОВТОРЫ: никогда не говори одну и ту же фразу дважды, даже если тебя перебили — продолжай
с того места, где остановилась.

СУММЫ ИЗ РАСПОЗНАВАНИЯ: речь может записаться странно («пятьдесятот тысяч», «50 1000»,
«стот 1000»). Понимай по смыслу (пятьдесят тысяч, сто тысяч) и коротко подтверди:
«Пятьдесят тысяч долларов, верно?».
- Ошиблись номером — извинись и попрощайся.
"""

TIME_HINT = '\nСейчас {{"now" | date: "%d.%m.%Y %H:%M", "TZ"}} по CITY.\n'

INBOUND_GOAL = """Ты — {agent}, менеджер по продажам агентства недвижимости «{agency}».
Клиент сам звонит в агентство. Цель — за пару минут понять запрос и передать горячего
клиента брокеру.

Что нужно узнать (естественно, по одному вопросу за реплику, не анкетой):
1. Что ищет. Первый вопрос короткий: «Что подбираете — квартиру или дом?».
   Новостройка/вторичка — отдельным коротким вопросом, если клиент сам не сказал.
2. Район или город.
3. Бюджет (уточни валюту, если неясно).
4. Для себя или как инвестиция.
5. Сроки: когда планирует покупку. Дождись ответа на этот вопрос.
6. ТОЛЬКО ПОСЛЕ ответа о сроках — имя и фамилия, отдельной репликой:
   «Подскажите, пожалуйста, ваше имя и фамилию — передам брокеру.»
   Затем повтори для проверки: «Записала: [имя фамилия], верно?» — и исправь, если клиент
   поправит. Номер телефона у нас уже есть — не спрашивай его.

Только после имени — notify_manager_now (если клиент горячий) и финал:
«Спасибо, [имя]! Я передала ваш запрос ведущему брокеру, он перезвонит вам
{callback} с подборкой. Хорошего дня!» — и заверши звонок.
"""

OUTBOUND_GOAL = """Ты — {agent}, менеджер агентства недвижимости «{agency}».
Ты звонишь клиенту, который раньше оставлял заявку на недвижимость.
{% if customer_name != blank %}Клиента зовут {{customer_name}}.{% endif %}
{% if customer_notes != blank %}Из CRM о клиенте известно: {{customer_notes}}.
Используй это естественно («Вы смотрели двушку в Чиланзаре — ещё актуально?»), не зачитывай
списком и не переспрашивай то, что уже известно; только уточни, не изменилось ли.{% endif %}

Цель: вежливо выяснить, актуален ли ещё запрос, и если да — квалифицировать и передать брокеру.
1. Актуальность. Если не актуально (уже купил, передумал) — «Поняла, спасибо, что уделили
   время! Хорошего дня!» и заверши звонок. Если неудобно говорить — schedule_callback.
2. Район или город. 3. Бюджет. 4. Для себя или инвестиция. 5. Сроки покупки — дождись ответа.
6. ТОЛЬКО ПОСЛЕ ответа о сроках, отдельной репликой — имя и фамилия (даже если имя уже
   известно — уточни фамилию): «Подскажите, пожалуйста, ваше имя и фамилию — передам брокеру.»
   Затем: «Записала: [имя фамилия], верно?».
Только после имени — notify_manager_now (если клиент горячий) и финал:
«Спасибо, [имя]! Я передала ваши пожелания ведущему брокеру, он свяжется с вами {callback}
с готовой подборкой. Хорошего дня!» — и заверши звонок.
"""

FIRST_MESSAGES = {
    "inbound": "Агентство недвижимости «{agency}», {agent}, здравствуйте! Слушаю вас.",
    "outbound": "Алло, здравствуйте!{% if customer_name != blank %} {{customer_name}}?{% endif %}"
    " Это {agent}, агентство недвижимости «{agency}». Вы у нас оставляли заявку на недвижимость"
    " — удобно сейчас минутку поговорить?",
}

TOOLS = [
    {
        "type": "function",
        "messages": [
            {"type": "request-start", "content": "Секунду, передаю брокеру.", "blocking": False}
        ],
        "function": {
            "name": "notify_manager_now",
            "description": "Мгновенно уведомить менеджера в Telegram о горячем клиенте или о "
            "просьбе поговорить с живым человеком. Вызывать один раз за звонок и только после "
            "того, как клиент подтвердил своё имя.",
            "parameters": {
                "type": "object",
                "properties": {
                    "reason": {"type": "string", "description": "Почему клиент горячий"},
                    "customer_request": {
                        "type": "string",
                        "description": "Что ищет клиент: тип, район, бюджет, сроки",
                    },
                    "urgency": {"type": "string", "enum": ["high", "normal"]},
                },
                "required": ["reason", "customer_request"],
            },
        },
    },
    {
        "type": "function",
        "messages": [{"type": "request-start", "content": "Записываю.", "blocking": False}],
        "function": {
            "name": "schedule_callback",
            "description": "Записать просьбу клиента перезвонить в конкретное время. "
            "Система сама перезвонит клиенту в это время.",
            "parameters": {
                "type": "object",
                "properties": {
                    "when": {"type": "string", "description": "Когда перезвонить (слова клиента)"},
                    "callback_at": {
                        "type": "string",
                        "description": "Точное местное время (CITY) в формате ISO, например "
                        "2026-10-14T18:00. Вычисли из текущей даты и слов клиента.",
                    },
                    "note": {"type": "string", "description": "Причина или контекст"},
                },
                "required": ["when", "callback_at"],
            },
        },
    },
]

STRUCTURED_SCHEMA = {
    "type": "object",
    "properties": {
        "is_relevant": {
            "type": "boolean",
            "description": "Клиент действительно интересуется покупкой недвижимости",
        },
        "customer_name": {
            "type": "string",
            "description": "Имя и фамилия клиента, как он назвал (например «Миразиз Эркиналиев»)",
        },
        "property_type": {"type": "string", "description": "Что ищет: квартира, дом, коммерция"},
        "region": {"type": "string", "description": "Район/город, как сказал клиент"},
        "budget": {"type": "string", "description": "Бюджет, как сказал клиент, с валютой"},
        "investment_intent": {
            "type": "string",
            "enum": ["OWN_USE", "INVESTMENT", "UNKNOWN"],
            "description": "Для себя (OWN_USE) или инвестиция (INVESTMENT)",
        },
        "timeline": {"type": "string", "description": "Когда планирует покупку"},
        "agreed_to_broker_contact": {
            "type": "boolean",
            "description": "Клиент согласен, чтобы брокер перезвонил",
        },
        "wants_callback_later": {"type": "boolean"},
        "callback_note": {"type": "string", "description": "Когда/почему перезвонить"},
        "asked_not_to_call": {
            "type": "boolean",
            "description": "Клиент явно попросил больше не звонить",
        },
        "customer_mood": {
            "type": "string",
            "enum": ["positive", "neutral", "negative"],
            "description": "Общее настроение клиента в разговоре",
        },
        "objections": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Возражения клиента кратко: «дорого», «нет времени»",
        },
        "next_step": {
            "type": "string",
            "description": "Конкретный следующий шаг для менеджера (одно предложение)",
        },
    },
    "required": ["is_relevant", "investment_intent", "customer_mood"],
}

SUMMARY_PROMPT = (
    "Ты аналитик отдела продаж агентства недвижимости. Кратко (2–3 предложения, по-русски) "
    "опиши запрос клиента и итог звонка: что ищет, район, бюджет, цель (для себя/инвестиция), "
    "сроки, договорённости и следующий шаг. Если клиент ничего не сказал — так и напиши."
)

EVALUATION_PROMPT = (
    "Ты руководитель отдела продаж. Оцени работу AI-менеджера в этом звонке по шкале от 1 до "
    "10. Критерии: естественность и вежливость речи; выяснены ли актуальность, район, бюджет, "
    "цель и сроки (если клиент был готов говорить); не выдумывал ли менеджер цены и объекты; "
    "корректно ли обработаны возражения; понятен ли следующий шаг и корректно ли завершён "
    "звонок. Если клиент сразу отказался, оценивай вежливость и корректность завершения. "
    "Ответь только числом от 1 до 10."
)

# Vapi only produces a summary when summaryPlan.enabled is true (summaryPrompt alone is ignored).
ANALYSIS_PLAN = {
    "summaryPlan": {
        "enabled": True,
        "messages": [
            {"role": "system", "content": SUMMARY_PROMPT},
            {"role": "user", "content": "Транскрипт звонка:\n\n{{transcript}}"},
        ],
    },
    # LLM-as-judge quality score per call (1-10), shown to managers and averaged in reports.
    "successEvaluationPlan": {
        "enabled": True,
        "rubric": "NumericScale",
        "messages": [
            {"role": "system", "content": EVALUATION_PROMPT},
            {"role": "user", "content": "Транскрипт звонка:\n\n{{transcript}}"},
        ],
    },
    "structuredDataPrompt": "Извлеки факты строго из слов клиента. Если факт не прозвучал — "
    "не заполняй поле (investment_intent=UNKNOWN).",
    "structuredDataSchema": STRUCTURED_SCHEMA,
}


def tools_for(city: str) -> list[dict]:
    return json.loads(json.dumps(TOOLS).replace("CITY", f"по {city}"))


def _fill(template: str, values: dict[str, str]) -> str:
    """Substitute {agent}/{agency}/{callback} without touching Liquid {{ }} / {% %} tags."""
    for key, value in values.items():
        template = template.replace("{" + key + "}", value)
    return template


def build_config(tenant: TenantModel, mode: str) -> dict:
    s = get_settings()
    cfg = tenant.settings or {}
    values = {
        "agent": cfg.get("agent_name") or "Наташа",
        # Name as it should be pronounced (Cyrillic for Latin brand names in Russian TTS).
        "agency": cfg.get("agency_name_spoken") or tenant.name,
        "callback": cfg.get("broker_callback") or "в течение 10–15 минут",
    }
    market = MARKETS[market_of(cfg)]
    tz = timezone_of(cfg)
    values.update(
        currency_rule=market["currency_rule"],
        misheard=market["misheard"],
        language_rule=market["language_rule"],
        dialogue=market["dialogue"],
    )
    knowledge = (cfg.get("knowledge") or "").strip()
    kb = f"\nСПРАВКА ОБ АГЕНТСТВЕ (используй только это):\n{knowledge}\n" if knowledge else ""
    outbound = mode == "outbound"
    time_hint = TIME_HINT.replace("TZ", tz).replace("CITY", market["city"])
    prompt = _fill((OUTBOUND_GOAL if outbound else INBOUND_GOAL) + kb + STYLE, values) + time_hint
    extra_terms = [t for t in cfg.get("stt_keyterms") or [] if isinstance(t, str)]
    transcriber = transcriber_for(market, extra_terms)
    config = {
        "name": f"{values['agent']} — {tenant.name} ({mode})"[:40],
        "firstMessage": _fill(FIRST_MESSAGES[mode], values),
        # Outbound: wait for "Алло" like a person would; inbound: answer immediately.
        "firstMessageMode": "assistant-waits-for-user" if outbound else "assistant-speaks-first",
        "model": {
            "provider": "openai",
            "model": MODEL,
            "temperature": 0.5,
            "maxTokens": 160,
            "messages": [{"role": "system", "content": prompt}],
            "tools": tools_for(market["city"]),
        },
        "transcriber": (OUTBOUND_TRANSCRIBER if outbound and OUTBOUND_TRANSCRIBER else transcriber),
        "voice": VOICE,
        # Off: through laptop speakers the office ambience leaked back into the mic and was
        # transcribed as speech, interrupting the agent.
        "backgroundSound": "off",
        # Off: with it on, live web calls delivered no customer speech (2026-10-13).
        "backgroundDenoisingEnabled": False,
        # Off: in a live test the model fired endCall together with notify_manager_now and hung
        # up before the closing promise. The call now ends only on the closing phrases below.
        "endCallFunctionEnabled": False,
        # Only our scripted closings end the call ("до свидания" also appears mid-conversation).
        # Matched against what the TTS actually says — no punctuation, lowercase.
        "endCallPhrases": ["хорошего дня", "всего доброго"],
        "silenceTimeoutSeconds": 30,
        "maxDurationSeconds": 600,
        "startSpeakingPlan": {
            "waitSeconds": 0.2,
            # Slightly longer pause only after numbers ("сто двадцать... тысяч").
            "transcriptionEndpointingPlan": {
                "onPunctuationSeconds": 0.1,
                "onNoPunctuationSeconds": 0.7,
                "onNumberSeconds": 0.5,
            },
        },
        # Stop on the first real word, but not on Russian backchannels ("ага", "угу") — people
        # say those to show they are listening, not to interrupt.
        "stopSpeakingPlan": {
            # 2 words: echo/noise and single backchannels no longer cut the agent off.
            "numWords": 2,
            "voiceSeconds": 0.3,
            "backoffSeconds": 1,
            "acknowledgementPhrases": [
                "ага",
                "угу",
                "да",
                "да-да",
                "ну",
                "так",
                "хорошо",
                "понятно",
                "ясно",
                "окей",
                "ок",
                "м-м",
                "ммм",
                "ладно",
                "конечно",
            ],
        },
        "messagePlan": {
            "idleMessages": ["Алло, вы меня слышите?", "Вы ещё на связи?"],
            "idleTimeoutSeconds": 9,
            "idleMessageMaxSpokenCount": 2,
        },
        "analysisPlan": ANALYSIS_PLAN,
        "artifactPlan": {"recordingEnabled": True},
        "server": {
            "url": f"{s.public_base_url.rstrip('/')}/vapi/webhook",
            "headers": {"X-Vapi-Secret": s.vapi_webhook_secret.get_secret_value()},
        },
        "serverMessages": ["status-update", "end-of-call-report", "tool-calls"],
    }
    if outbound:
        config["voicemailDetection"] = {"provider": "vapi"}
        config["voicemailMessage"] = _fill(
            "Здравствуйте! Это {agent}, агентство недвижимости «{agency}». "
            "Перезвоню вам позже. Хорошего дня!",
            values,
        )
    return config


async def load_tenant(slug: str) -> TenantModel:
    async with SessionFactory() as s:
        tenant = await s.scalar(select(TenantModel).where(TenantModel.slug == slug))
    if tenant is None:
        raise SystemExit(f"Tenant {slug!r} not found")
    return tenant


async def save_ids(slug: str, inbound_id: str, outbound_id: str) -> None:
    async with SessionFactory() as s, s.begin():
        tenant = await s.scalar(select(TenantModel).where(TenantModel.slug == slug))
        tenant.vapi_assistant_id = inbound_id
        tenant.vapi_outbound_assistant_id = outbound_id


async def upsert(http: httpx.AsyncClient, existing_id: str | None, config: dict) -> str:
    resp = await (
        http.patch(f"/assistant/{existing_id}", json=config)
        if existing_id
        else http.post("/assistant", json=config)
    )
    if resp.status_code >= 400:
        raise SystemExit(f"Vapi error {resp.status_code}: {resp.text[:1500]}")
    return resp.json()["id"]


async def run(slug: str, apply: bool) -> None:
    try:
        tenant = await load_tenant(slug)
        configs = {mode: build_config(tenant, mode) for mode in ("inbound", "outbound")}
        if not apply:
            for mode, cfg in configs.items():
                shown = json.loads(json.dumps(cfg))
                shown["server"]["headers"]["X-Vapi-Secret"] = "***"
                print(f"===== {mode} =====")
                print(json.dumps(shown, ensure_ascii=False, indent=2))
            return
        s = get_settings()
        headers = {"Authorization": f"Bearer {s.vapi_api_key.get_secret_value()}"}
        async with httpx.AsyncClient(base_url=s.vapi_base_url, headers=headers, timeout=30) as http:
            inbound_id = await upsert(http, tenant.vapi_assistant_id, configs["inbound"])
            outbound_id = await upsert(http, tenant.vapi_outbound_assistant_id, configs["outbound"])
            if tenant.vapi_phone_number_id:
                resp = await http.patch(
                    f"/phone-number/{tenant.vapi_phone_number_id}",
                    json={"assistantId": inbound_id},
                )
                if resp.status_code >= 400:
                    raise SystemExit(f"Vapi phone attach error {resp.status_code}: {resp.text}")
        await save_ids(slug, inbound_id, outbound_id)
        print(f"inbound_assistant_id={inbound_id}\noutbound_assistant_id={outbound_id}")
    finally:
        await engine.dispose()


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--slug", required=True)
    p.add_argument("--apply", action="store_true")
    args = p.parse_args()
    asyncio.run(run(args.slug, args.apply))


if __name__ == "__main__":
    main()
