from html import escape

_PURPOSE = {"OWN_USE": "Для себя", "INVESTMENT": "Инвестиция", "UNKNOWN": "—"}


def _v(p: dict, key: str) -> str:
    value = p.get(key)
    return escape(str(value)) if value not in (None, "") else "—"


def hot_lead_card(p: dict) -> str:
    def v(key: str) -> str:
        return _v(p, key)

    lines = [
        f"🔥 <b>HOT LEAD</b> · {v('tenant_name')}"
        + (" · 📲 входящий" if p.get("direction") == "INBOUND" else ""),
        "",
        f"👤 <b>Клиент:</b> {v('contact_name')}",
        f"📞 <b>Телефон:</b> <code>{v('phone_number')}</code>",
        f"📍 <b>Район:</b> {v('target_region')}",
        f"💰 <b>Бюджет:</b> {v('budget')}",
        f"🎯 <b>Цель:</b> {escape(_PURPOSE.get(str(p.get('purpose')), '—'))}",
        f"⏱ <b>Длительность:</b> {v('duration_seconds')} сек",
        "",
        f"📝 <b>Резюме:</b> {v('summary')}",
    ]
    lines += ["", "🎧 Запись звонка — следующим сообщением", "⚡️ Перезвонить в течение 10–15 минут"]
    return "\n".join(lines)


def live_handoff_card(p: dict) -> str:
    urgent = p.get("urgency") == "high"
    return "\n".join(
        [
            (
                "🔴 <b>КЛИЕНТ НА ЛИНИИ — СРОЧНО</b>"
                if urgent
                else "🟠 <b>Клиент просит менеджера</b>"
            )
            + f" · {_v(p, 'tenant_name')}",
            "",
            f"👤 {_v(p, 'contact_name')} · <code>{_v(p, 'phone_number')}</code>",
            f"💬 <b>Запрос:</b> {_v(p, 'customer_request')}",
            f"📌 <b>Причина:</b> {_v(p, 'reason')}",
            "",
            "AI ведёт разговор прямо сейчас — перезвоните сразу после звонка.",
        ]
    )


def callback_card(p: dict) -> str:
    return "\n".join(
        [
            f"📅 <b>Перезвонить клиенту</b> · {_v(p, 'tenant_name')}",
            "",
            f"👤 {_v(p, 'contact_name')} · <code>{_v(p, 'phone_number')}</code>",
            f"🕐 <b>Когда:</b> {_v(p, 'when')}",
            f"📝 {_v(p, 'note')}",
            "",
            "🤖 AI перезвонит сам в это время."
            if p.get("scheduled_at")
            else "👤 Нужен звонок менеджера в это время.",
        ]
    )


def daily_report_card(p: dict) -> str:
    def pct(key: str) -> str:
        v = p.get(key)
        return f"{v * 100:.0f}%" if isinstance(v, int | float) else "—"

    def usd(key: str) -> str:
        v = p.get(key)
        return f"${v:.2f}" if isinstance(v, int | float) else "—"

    if not p.get("calls_total"):
        return f"📊 <b>Итоги дня</b> · {_v(p, 'tenant_name')} · {_v(p, 'date')}\n\nЗвонков не было."
    return "\n".join(
        [
            f"📊 <b>Итоги дня</b> · {_v(p, 'tenant_name')} · {_v(p, 'date')}",
            "",
            f"📞 Звонков: <b>{_v(p, 'calls_total')}</b> · ответили {_v(p, 'answered')} "
            f"({pct('contact_rate')})",
            f"✅ Квалифицировано: <b>{_v(p, 'qualified')}</b> ({pct('qualification_rate')})",
            f"🔥 HOT: <b>{_v(p, 'hot')}</b> · WARM: {_v(p, 'warm')} · COLD: {_v(p, 'cold')}",
            f"🤝 Передано брокерам: {_v(p, 'manager_handoffs')} · follow-up: {_v(p, 'follow_ups')}",
            "",
            f"💰 Расходы: {usd('total_cost_usd')} · звонок {usd('cost_per_call_usd')} · "
            f"HOT-лид {usd('cost_per_hot_usd')}",
        ]
    )
