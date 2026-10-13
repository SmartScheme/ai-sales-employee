"""Reads contact exports from any CRM/Excel: .xlsx, .csv/.txt (any delimiter, UTF-8 or
Windows-1251), detects the header row and suggests what each column means."""

import csv
import io
import re
from dataclasses import dataclass, field

from app.modules.campaign.domain.entities import InvalidPhoneNumberError, normalize_phone

MAX_BYTES = 5 * 1024 * 1024
MAX_ROWS = 5000
ROLES = ("phone", "first_name", "last_name", "full_name", "crm_external_id", "attribute", "ignore")

_ALIASES: dict[str, tuple[str, ...]] = {
    "phone": (
        "телефон",
        "тел",
        "мобильный",
        "мобильныйтелефон",
        "рабочийтелефон",
        "номер",
        "номертелефона",
        "phone",
        "phonenumber",
        "mobile",
        "tel",
        "telefon",
        "raqam",
        "contactphone",
        "контактныйтелефон",
        "whatsapp",
    ),
    "full_name": (
        "фио",
        "клиент",
        "контакт",
        "полноеимя",
        "fullname",
        "name",
        "contact",
        "contactname",
        "client",
        "ism",
        "ismfamiliya",
        "имяклиента",
    ),
    "first_name": ("имя", "firstname", "first", "givenname"),
    "last_name": ("фамилия", "lastname", "last", "surname", "familiya", "familyname"),
    "crm_external_id": (
        "id",
        "ид",
        "crmid",
        "externalid",
        "idконтакта",
        "idсделки",
        "idлида",
        "лид",
        "сделка",
        "contactid",
        "leadid",
        "dealid",
        "номерсделки",
    ),
}


class ContactFileError(ValueError):
    pass


@dataclass
class ParsedFile:
    format: str
    columns: list[str]
    rows: list[list[str]]
    total_rows: int
    encoding: str | None = None
    delimiter: str | None = None
    mapping: list[str] = field(default_factory=list)

    @property
    def truncated(self) -> bool:
        return self.total_rows > len(self.rows)


def _key(text: str) -> str:
    return re.sub(r"[\s_\-.:/()#№]+", "", text.strip().lower())


def _cell(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)  # Excel stores 998901234567 as 998901234567.0
    return str(value).strip()


def _read_xlsx(content: bytes) -> list[list[str]]:
    from openpyxl import load_workbook

    try:
        wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception as exc:  # corrupt/unsupported workbook
        raise ContactFileError("Не удалось прочитать Excel-файл. Сохраните его как .xlsx") from exc
    try:
        sheet = wb.worksheets[0]
        rows = []
        for raw in sheet.iter_rows(values_only=True):
            rows.append([_cell(v) for v in raw])
            if len(rows) > MAX_ROWS + 1:
                break
        return rows
    finally:
        wb.close()


def _decode(content: bytes) -> tuple[str, str]:
    for encoding in ("utf-8-sig", "cp1251"):
        try:
            return content.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    return content.decode("latin-1"), "latin-1"


def _read_csv(content: bytes) -> tuple[list[list[str]], str, str]:
    text, encoding = _decode(content)
    sample = text[:20000]
    try:
        delimiter = csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
    except csv.Error:
        counts = {d: sample.count(d) for d in (";", ",", "\t", "|")}
        delimiter = max(counts, key=counts.get) if any(counts.values()) else ","
    rows = [[_cell(c) for c in row] for row in csv.reader(io.StringIO(text), delimiter=delimiter)]
    return rows, encoding, delimiter


def _looks_like_phone(value: str) -> bool:
    try:
        normalize_phone(value)
        return True
    except InvalidPhoneNumberError:
        return False


def _has_header(first: list[str]) -> bool:
    known = {a for aliases in _ALIASES.values() for a in aliases}
    if any(_key(c) in known for c in first):
        return True
    return not any(_looks_like_phone(c) for c in first if c)


def suggest_mapping(columns: list[str], rows: list[list[str]]) -> list[str]:
    mapping = ["attribute"] * len(columns)
    taken: set[str] = set()
    for role in ("phone", "first_name", "last_name", "full_name", "crm_external_id"):
        for i, col in enumerate(columns):
            if mapping[i] == "attribute" and _key(col) in _ALIASES[role] and role not in taken:
                mapping[i] = role
                taken.add(role)
                break
    if "phone" not in taken:  # no recognisable header: pick the most phone-like column
        sample = rows[:50]
        scores = [
            sum(1 for r in sample if i < len(r) and r[i] and _looks_like_phone(r[i]))
            for i in range(len(columns))
        ]
        if scores and max(scores) > 0:
            mapping[scores.index(max(scores))] = "phone"
    if "first_name" in taken and "full_name" in taken:
        mapping[mapping.index("full_name")] = "attribute"
    for i, col in enumerate(columns):  # columns without data carry nothing useful
        if mapping[i] == "attribute" and not any(i < len(r) and r[i] for r in rows[:200]):
            mapping[i] = "ignore"
    return mapping


def parse_contact_file(content: bytes, filename: str) -> ParsedFile:
    if not content:
        raise ContactFileError("Файл пустой")
    if len(content) > MAX_BYTES:
        raise ContactFileError("Файл больше 5 МБ — разделите базу на части")
    name = (filename or "").lower()
    if content[:2] == b"PK" or name.endswith((".xlsx", ".xlsm")):
        raw, fmt, encoding, delimiter = _read_xlsx(content), "xlsx", None, None
    elif name.endswith(".xls") or content[:4] == b"\xd0\xcf\x11\xe0":
        raise ContactFileError("Старый формат .xls не поддерживается — сохраните как .xlsx или CSV")
    else:
        raw, encoding, delimiter = _read_csv(content)
        fmt = "csv"
    raw = [r for r in raw if any(c for c in r)]
    if not raw:
        raise ContactFileError("В файле нет данных")
    width = max(len(r) for r in raw)
    raw = [r + [""] * (width - len(r)) for r in raw]
    if _has_header(raw[0]):
        columns, body = [c or f"Колонка {i + 1}" for i, c in enumerate(raw[0])], raw[1:]
    else:
        columns, body = [f"Колонка {i + 1}" for i in range(width)], raw
    parsed = ParsedFile(
        format=fmt,
        columns=columns,
        rows=body[:MAX_ROWS],
        total_rows=len(body),
        encoding=encoding,
        delimiter=delimiter,
    )
    parsed.mapping = suggest_mapping(columns, parsed.rows)
    return parsed
