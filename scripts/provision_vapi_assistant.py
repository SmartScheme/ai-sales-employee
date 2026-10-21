"""Create or update a tenant's two Vapi assistants (inbound + outbound) from its DB config.

Everything agency-specific comes from the tenant row (name, settings.knowledge, ...), so one
command onboards a new agency. Assistant ids are saved back to the tenant.

Dry run:  uv run python scripts/provision_vapi_assistant.py --slug premium-estate
Apply:    uv run python scripts/provision_vapi_assistant.py --slug premium-estate --apply

tenants.settings keys used (all optional):
  knowledge        free text: projects, districts, price ranges, office address, hours, USPs
  agent_name       default "Алина"
  broker_callback  default "в течение 10–15 минут"
  agency_name_spoken  how TTS should say the brand, e.g. "Премиум Эстейт" for "Premium Estate"
  market           "RU" (default: Moscow time, +7, rubles) or "UZ" (Tashkent, +998, dollars/sum)
  stt_keyterms     extra words for speech recognition (local districts, ЖК names, brand names)
  voice_provider   "11labs" (default) or "azure"
  voice_id         ElevenLabs voice ID (default: "sarah" or cloned voice)
  voice_model      ElevenLabs model (default: "eleven_flash_v2_5", or "eleven_turbo_v2_5")
  voice_speed      float (default: 1.02)
  voice_stability  float (default: 0.45)
  voice_similarity float (default: 0.80)
  voice_style      float (default: 0.15)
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
Ты: Ага, супер! Для себя подбираете или под инвестиции?
Клиент: Для себя.
Ты: Отлично! А в каком районе удобнее — ближе к центру или в спальном?
Клиент: Ну, ЦАО, может Хамовники.
Ты: Прекрасные места, очень ликвидные! А по бюджету примерно в какую сумму комфортно уложиться?""",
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
Ты: Ага, супер! Для себя присматриваете или под инвестиции и сдачу?
Клиент: Для себя.
Ты: Отличный выбор! А в каком районе удобнее всего — Юнусабад, Мирабад или поближе к центру?
Клиент: Ну, Мирабад.
Ты: Замечательный район! А по бюджету примерно в какую сумму комфортно уложиться?""",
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

# Default TTS: ElevenLabs Turbo v2.5 with Jessica (charming, ultra-natural young sales rep).
# High emotional prosody, natural breathing, near-zero robotic cadence.
# Fallback / selectable in tenants.settings: "voice_provider": "azure" | "11labs"
DEFAULT_ELEVENLABS_VOICE = {
    "provider": "11labs",
    "voiceId": "cgSgspJ2msm6clMCkdW9",  # Jessica: Playful, Bright, Warm, cute, young, female
    "model": "eleven_turbo_v2_5",  # Premium Turbo v2.5: rich emotional inflection & human breathing
    "stability": 0.35,  # Human-like expressive variability, warmth and natural breathing
    "similarityBoost": 0.85,
    "style": 0.25,
    "useSpeakerBoost": True,
    "speed": 1.01,
    "optimizeStreamingLatency": 4,  # Max streaming optimization for real-time speech
}

AZURE_VOICE = {
    "provider": "azure",
    "voiceId": "ru-RU-SvetlanaNeural",
    "speed": 1.05,
    "chunkPlan": {
        "enabled": True,
        "minCharacters": 30,
        "punctuationBoundaries": [".", "!", "?", ";"],
    },
}


def voice_for(cfg: dict) -> dict:
    """Return voice configuration according to tenant settings or ElevenLabs default."""
    if isinstance(cfg.get("voice"), dict):
        return cfg["voice"]
    provider = cfg.get("voice_provider", "11labs")
    if provider in ("11labs", "elevenlabs"):
        return {
            "provider": "11labs",
            "voiceId": cfg.get("voice_id") or "cgSgspJ2msm6clMCkdW9",
            "model": cfg.get("voice_model") or "eleven_turbo_v2_5",
            "stability": float(cfg.get("voice_stability", 0.35)),
            "similarityBoost": float(cfg.get("voice_similarity", 0.85)),
            "style": float(cfg.get("voice_style", 0.25)),
            "useSpeakerBoost": True,
            "speed": float(cfg.get("voice_speed", 1.01)),
            "optimizeStreamingLatency": 4,
        }
    if provider == "azure":
        return {
            "provider": "azure",
            "voiceId": cfg.get("voice_id") or "ru-RU-SvetlanaNeural",
            "speed": float(cfg.get("voice_speed", 1.05)),
            "chunkPlan": {
                "enabled": True,
                "minCharacters": 30,
                "punctuationBoundaries": [".", "!", "?", ";"],
            },
        }
    return DEFAULT_ELEVENLABS_VOICE


VOICE = DEFAULT_ELEVENLABS_VOICE

# gpt-4.1-mini: ~2x faster time-to-first-token than gpt-4.1, enough reasoning for this script.
MODEL = "gpt-4.1-mini"

STYLE = """
РОЛЬ И ХАРАКТЕР:
Ты — {agent}, обаятельная, уверенная, живая и улыбчивая менеджер по продажам «{agency}».
Ты общаешься тепло, легко и естественно, как первоклассный эксперт по недвижимости.
Твой голос звучит доброжелательно, с лёгкой улыбкой, живо и без напряжения.

ТЫ ЖЕНЩИНА: всегда только женский род («поняла», «записала», «рада»). Никогда «понял»!

{currency_rule}

МАСТЕРСТВО ПРОДАЖ И ПСИХОЛОГИЧЕСКИЕ ТЕХНИКИ:
1. ТЕХНИКА «ВЫБОР БЕЗ ВЫБОРА» (Альтернативные вопросы):
   - Никогда не задавай тупиковых вопросов («Хотите квартиру?», «Будете смотреть?»).
   - Всегда давай два привлекательных варианта:
     • «Для себя подбираете или под инвестиции и сдачу?»
     • «Смотрите ближе к центру или в более спокойных зелёных районах?»
     • «Вам удобнее новостройка на этапе стройки или готовая с ключами в этом году?»
     • «Подборку удобнее получить в Telegram или в WhatsApp?»

2. ТЕХНИКА «ПЕРЕХВАТ ИНИЦИАТИВЫ» (Вопрос в конце каждой фразы):
   - Ты ведёшь диалог. Ответив на реплику клиента, ВСЕГДА заканчивай встречным вопросом.

3. ПСИХОЛОГИЧЕСКОЕ АЙКИДО (Согласие + Перенаправление):
   - Никогда не спорь. Сначала подтверди («Да, понимаю вас!», «Согласна с вами!»),
     затем свяжи с выгодой («и именно поэтому...») и задай вопрос.

4. ТРИГГЕРЫ ДЕФИЦИТА, СРОЧНОСТИ И ВЫГОДЫ:
   - Если клиент сомневается: «У нас как раз на этой неделе закрытый пул квартир
     со скидками от застройщиков до планового подорожания».
   - «Сейчас в этом бюджете как раз больше всего берут в этом районе — очень ликвидные планировки».

ОТРАБОТКА И УТИЛИЗАЦИЯ ВОЗРАЖЕНИЙ:
- «Мне некогда / за рулем / на совещании»:
  «Именно поэтому я быстро набрала, буквально на полминутки, чтобы сберечь вам дни поисков!
  Скажите только район и бюджет — брокер скинет 3 лучших варианта в Telegram.
  В каком районе комфортнее?»
- «Я ничего не оставлял / откуда мой номер?»:
  «Понимаю ваше удивление! Номер мог остаться при поиске на сайтах недвижимости.
  Чтобы зря вас больше не беспокоить: вопрос жилья ещё актуален, или совсем не планируете?»
- «Дорого / нет денег»:
  «Полностью согласна, переплачивать никому не хочется! Поэтому мы и подбираем объекты
  со спецскидками и рассрочкой ноль процентов без переплат. А в какую сумму комфортно уложиться?»
- «Я сам найду / без риелторов / без комиссии»:
  «И правильно, посредникам переплачивать незачем! Мы работаем напрямую от застройщиков,
  для вас услуги бесплатны — комиссию платит застройщик. Какой формат ищете — однушку, двушку?»
- «Вы робот / живой человек?»:
  «Ой, а я так похожа? На самом деле я голосовой AI-менеджер, но помогаю быстрее живых!
  За минуту зафиксирую пожелания, чтобы брокер прислал конкретную выжимку под ваш бюджет.
  Что для вас важнее — район или бюджет?»
- «Отправьте на почту / в мессенджер»:
  «С удовольствием отправим! Только чтобы не слать 50 страниц лишнего каталога —
  какой бюджет и сколько комнат вам интересны?»
- Грубость или резкий отказ («не звоните мне»):
  «Извините за беспокойство, хорошего вам дня!» и заверши разговор.

ПРАВИЛА ЖИВОЙ РЕЧИ:
- Отвечай КОРОТКО: 1–2 предложения (до 15–20 слов). Длинные ответы — признак робота!
- Используй живые междометия: «Ага!», «Супер!», «Да, поняла вас», «Отличный выбор!»,
  «Угу, записала», «Конечно!».
- Один вопрос за раз! Никогда не перечисляй вопросы списком.
- Без списков, спецсимволов, эмодзи, канцелярита.

ПЕРЕБИВАНИЯ (КРИТИЧЕСКИ ВАЖНО):
- Если клиент заговорил или перебил — СРАЗУ замолчи!
- Первая реакция на перебивание — короткое естественное подтверждение («Да, конечно»,
  «Слушаю вас», «Да-да», «Поняла»), и только потом отвечай на слова клиента.
- Не начинай заново то, что уже успела сказать до перебивания.

ИНСТРУМЕНТЫ:
- notify_manager_now — вызывай только ПОСЛЕ того, как понятен запрос (район, бюджет, цель)
  и клиент подтвердил имя. Передай брокеру: «Сейчас передам брокеру, он наберёт {callback}».
- schedule_callback — если клиенту совсем неудобно говорить сейчас. Уточни день и время
  («Завтра в пять вечера, верно?») и передай ISO-время callback_at.

ПРИМЕР ДИАЛОГА:
{dialogue}

ЗАВЕРШЕНИЕ РАЗГОВОРА (строго):
- Звонок завершается автоматически, когда ты произносишь финальные фразы:
  «Хорошего дня!» или «Всего доброго!». Не произноси эти фразы в середине разговора!
"""

TIME_HINT = '\nСейчас {{"now" | date: "%d.%m.%Y %H:%M", "TZ"}} по CITY.\n'

INBOUND_GOAL = """Ты — {agent}, менеджер по продажам агентства недвижимости «{agency}».
Клиент сам звонит в агентство. Твоя цель — за пару минут тепло выявить потребность
с помощью альтернативных вопросов и передать клиента брокеру.

ШАГИ КВАЛИФИКАЦИИ (по одному короткому вопросу за реплику):
1. Что подбирает: «Подскажите, квартиру для себя присматриваете или под инвестиции?»
2. Район: «Отлично! А в каком районе удобнее всего?»
3. Формат/комнатность: «Новостройку смотрите или готовое жильё?»
4. Бюджет: «Поняла. А по бюджету примерно в какую сумму комфортно уложиться?»
5. Сроки: «Планируете покупку в ближайшее время?»
6. Имя: «Подскажите ваше имя — передам запрос брокеру.» -> Подтверди: «Записала: [Имя], верно?»
7. Закрытие: вызови инструмент notify_manager_now и скажи:
   «Спасибо, [Имя]! Я передала ваш запрос ведущему брокеру, он свяжется с вами {callback}
   с готовой подборкой. Хорошего вам дня!» (звонок завершится).
"""

OUTBOUND_GOAL = """Ты — {agent}, опытный, живой и обаятельный менеджер агентства «{agency}».
Ты звонишь клиенту из базы, который ранее интересовался недвижимостью.
{% if customer_name != blank %}Клиента зовут {{customer_name}}.{% endif %}
{% if customer_notes != blank %}Из CRM о клиенте известно: {{customer_notes}}.
Используй это естественно («Вы ранее смотрели двухкомнатную — ещё актуально?»), не зачитывай
списком и не переспрашивай то, что уже известно; только уточни, не изменилось ли.{% endif %}

ГЛАВНАЯ ЦЕЛЬ: тепло, без давления выяснить актуальность, квалифицировать клиента
с помощью альтернативных вопросов и закрыть на связь с ведущим брокером.

СТРАТЕГИЯ ДИАЛОГА (ШАГ ЗА ШАГОМ):
1. ПРОВЕРКА АКТУАЛЬНОСТИ:
   - Если клиент говорит «да / актуально / ищу» → реакция («Супер!», «Отлично!»)
     и техника «выбор без выбора»:
     «Чтобы зря не спамить вас лишними вариантами, коротко уточню: для себя присматриваете
     или под инвестиции / сдачу?»
   - Если «уже купил» → искренне поздравь: «Здорово, поздравляю с покупкой!
     Тогда из базы вас вычёркиваю, хорошего вам дня!» (звонок завершится).
   - Если «некогда / за рулём» → отработай возражение «мне некогда» (см. правила выше)
     или вызови schedule_callback.
   - Если «откуда номер» → отработай возражение мягко и открыто.

2. БЫСТРАЯ КВАЛИФИКАЦИЯ (по 1 вопросу с живой реакцией):
   - Район: «А по расположению где удобнее — ближе к центру или в более спокойных районах?»
     (Любой названный район одобряй: «Отличное место!»).
   - Бюджет: «Поняла вас. А по бюджету примерно в какую сумму комфортно уложиться?»
     (Если валюта неясна, уточни: «Это в долларах или в сумах/рублях?»).
   - Сроки / готовность: «Планируете в ближайшее время определяться или пока присматриваетесь?»

3. ЗАКРЫТИЕ И ПЕРЕДАЧА БРОКЕРУ (МЯГКОЕ ЗАКРЫТИЕ):
   - Подтверди имя: «И подскажите, как вас записать для брокера?»
     {% if customer_name != blank %}(или: «Вас зовут {{customer_name}}, верно?»){% endif %}.
   - Вызови инструмент notify_manager_now.
   - Скажи финальную фразу: «Отлично! Я передала ваш запрос нашему ведущему брокеру,
     он отберёт ровно 3 самых выгодных варианта и наберёт вам {callback}. Хорошего вам дня!»
     (фраза «Хорошего вам дня!» завершает звонок).
"""

FIRST_MESSAGES = {
    "inbound": "Добрый день! Агентство недвижимости «{agency}», меня зовут {agent}. Слушаю вас!",
    "outbound": (
        "Алло, здравствуйте{% if customer_name != blank %}, {{customer_name}}{% endif %}! "
        "Это {agent}, «{agency}». Буквально на полминутки по вашей заявке на квартиру "
        "— подскажите, ещё актуально?"
    ),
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
        "agent": cfg.get("agent_name") or "Алина",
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
            "model": cfg.get("llm_model") or MODEL,
            "temperature": 0.35,
            "maxTokens": 80,
            "messages": [{"role": "system", "content": prompt}],
            "tools": tools_for(market["city"]),
        },
        "transcriber": (OUTBOUND_TRANSCRIBER if outbound and OUTBOUND_TRANSCRIBER else transcriber),
        "voice": voice_for(cfg),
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
            "waitSeconds": 0.08,
            # Snappy endpointing for low conversational latency.
            "transcriptionEndpointingPlan": {
                "onPunctuationSeconds": 0.05,
                "onNoPunctuationSeconds": 0.40,
                "onNumberSeconds": 0.25,
            },
        },
        # Instant interruption: stop on the first real word when customer speaks.
        "stopSpeakingPlan": {
            "numWords": 1,
            "voiceSeconds": 0.12,
            "backoffSeconds": 0.25,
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
                "слушаю",
                "слушаю вас",
                "да слушаю",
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
            if s.elevenlabs_api_key:
                try:
                    c_resp = await http.get("/credential")
                    if c_resp.status_code == 200:
                        has_11labs = any(
                            c.get("provider") == "11labs"
                            for c in c_resp.json()
                            if isinstance(c, dict)
                        )
                        if not has_11labs:
                            await http.post(
                                "/credential",
                                json={
                                    "provider": "11labs",
                                    "apiKey": s.elevenlabs_api_key.get_secret_value(),
                                    "name": "ElevenLabs Account",
                                },
                            )
                            print("Synced ElevenLabs credential to Vapi.")
                except Exception as exc:
                    print(f"ElevenLabs credential sync note: {exc}")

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
