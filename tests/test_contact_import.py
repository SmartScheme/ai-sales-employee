import io

import pytest
from openpyxl import Workbook

from app.modules.campaign.infrastructure.contact_file import ContactFileError, parse_contact_file
from tests.helpers import SECRET, end_of_call, make_tenant


def _xlsx(rows: list[list[object]]) -> bytes:
    wb = Workbook()
    ws = wb.active
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_amocrm_style_semicolon_cp1251_csv():
    text = (
        "ID сделки;Имя;Фамилия;Мобильный телефон;Интересовался\n"
        "101;Алишер;Каримов;90 123 45 67;2-комн, Чиланзар\n"
    )
    p = parse_contact_file(text.encode("cp1251"), "amocrm_export.csv")
    assert (p.format, p.encoding, p.delimiter) == ("csv", "cp1251", ";")
    assert p.mapping == ["crm_external_id", "first_name", "last_name", "phone", "attribute"]
    assert p.rows[0][3] == "90 123 45 67"


def test_bitrix_style_xlsx_with_numeric_phones_and_full_name():
    content = _xlsx(
        [["ФИО", "Телефон", "Источник", None], ["Иванова Мария", 998901112233, "Instagram", None]]
    )
    p = parse_contact_file(content, "bitrix.xlsx")
    assert p.format == "xlsx"
    assert p.mapping[:3] == ["full_name", "phone", "attribute"]
    assert p.mapping[3] == "ignore"  # unnamed empty column
    assert p.rows[0][1] == "998901112233"  # not 9.98e11


def test_headerless_file_detects_phone_column_by_content():
    p = parse_contact_file(b"Ali,+998901112233\nVali,+998901112244\n", "x.csv")
    assert p.columns == ["Колонка 1", "Колонка 2"] and p.total_rows == 2
    assert p.mapping[1] == "phone"


@pytest.mark.parametrize(
    ("content", "name", "msg"),
    [
        (b"", "a.csv", "пустой"),
        (b"\xd0\xcf\x11\xe0rest", "old.xls", ".xls"),
        (b"PKgarbage", "broken.xlsx", "Excel"),
    ],
)
def test_bad_files_get_clear_errors(content, name, msg):
    with pytest.raises(ContactFileError, match=msg):
        parse_contact_file(content, name)


async def test_parse_endpoint_then_import_with_attributes(client):
    _, key = await make_tenant(settings={"market": "UZ"})
    h = {"X-API-Key": key}
    csv_bytes = "Телефон,Имя,Бюджет\n90 111 22 33,Ali,100k\nbad,Vali,50k\n".encode()
    r = await client.post(
        "/api/v1/contacts/parse", headers=h, files={"file": ("base.csv", csv_bytes, "text/csv")}
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["mapping"] == ["phone", "first_name", "attribute"]
    assert body["valid_phones"] == 1 and body["total_rows"] == 2

    imp = await client.post(
        "/api/v1/contacts/import",
        headers=h,
        json={
            "contacts": [
                {
                    "phone_number": "90 111 22 33",
                    "first_name": "Ali",
                    "attributes": {"Бюджет": "100k"},
                },
            ]
        },
    )
    assert imp.json()["upserted"] == 1
    # re-import merges attributes key by key
    await client.post(
        "/api/v1/contacts/import",
        headers=h,
        json={"contacts": [{"phone_number": "+998901112233", "attributes": {"Район": "Юнусабад"}}]},
    )
    [c] = (await client.get("/api/v1/contacts", headers=h)).json()["items"]
    assert c["attributes"] == {"Бюджет": "100k", "Район": "Юнусабад"} and c["first_name"] == "Ali"

    # CRM notes reach the agent on outbound calls
    await client.post("/api/v1/calls/trigger", headers=h, json={"phone_number": "+998901112233"})
    notes = client.fake_vapi.calls[-1]["variable_values"]["customer_notes"]
    assert "Бюджет: 100k" in notes and "Район: Юнусабад" in notes


async def test_parse_rejects_unreadable_file(client):
    _, key = await make_tenant()
    r = await client.post(
        "/api/v1/contacts/parse",
        headers={"X-API-Key": key},
        files={"file": ("old.xls", b"\xd0\xcf\x11\xe0xx", "application/vnd.ms-excel")},
    )
    assert r.status_code == 422 and ".xls" in r.json()["detail"]


async def test_campaign_audience_queue_patch_and_stats(client):
    _, key = await make_tenant()
    h = {"X-API-Key": key}
    await client.post(
        "/api/v1/contacts/import",
        headers=h,
        json={"contacts": [{"phone_number": f"+99890000100{i}"} for i in range(4)]},
    )
    called = (
        await client.post(
            "/api/v1/calls/trigger", headers=h, json={"phone_number": "+998900001000"}
        )
    ).json()
    await client.post(
        "/vapi/webhook",
        headers=SECRET,
        json=end_of_call(
            called["provider_call_id"], {"is_relevant": True, "region": "Юнусабад", "budget": "1"}
        ),
    )
    contacts = (await client.get("/api/v1/contacts", headers=h)).json()["items"]
    await client.patch(
        f"/api/v1/contacts/{contacts[-1]['id']}", headers=h, json={"do_not_call": True}
    )

    camp = (await client.post("/api/v1/campaigns", headers=h, json={"title": "Pilot"})).json()
    assert camp["stats"]["calls_total"] == 0
    r = await client.post(
        f"/api/v1/campaigns/{camp['id']}/contacts", headers=h, json={"audience": "never_called"}
    )
    assert r.json()["enqueued"] == 2  # 4 contacts - 1 already called - 1 do-not-call
    r = await client.post(
        f"/api/v1/campaigns/{camp['id']}/contacts", headers=h, json={"audience": "all"}
    )
    assert r.json()["enqueued"] == 1  # the called one; duplicates are ignored
    q = (
        await client.get(f"/api/v1/campaigns/{camp['id']}/contacts?status=QUEUED", headers=h)
    ).json()
    assert q["total"] == 3 and q["items"][0]["status"] == "QUEUED"
    bad = await client.post(f"/api/v1/campaigns/{camp['id']}/contacts", headers=h, json={})
    assert bad.status_code == 422

    p = await client.patch(
        f"/api/v1/campaigns/{camp['id']}", headers=h, json={"title": "Pilot 2", "max_attempts": 3}
    )
    assert p.json()["title"] == "Pilot 2" and p.json()["max_attempts"] == 3
    invalid = await client.patch(
        f"/api/v1/campaigns/{camp['id']}", headers=h, json={"max_attempts": 99}
    )
    assert invalid.status_code == 422
    listing = (await client.get("/api/v1/campaigns", headers=h)).json()
    assert listing[0]["progress"]["total"] == 3 and "stats" in listing[0]
