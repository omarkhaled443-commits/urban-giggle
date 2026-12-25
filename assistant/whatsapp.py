"""Parse the file WhatsApp makes with "Export chat" (Android or iPhone, English or Arabic)."""

import hashlib
import io
import re
import unicodedata
import zipfile
from collections import Counter
from datetime import datetime
from zoneinfo import ZoneInfo

MAX_TEXT = 100 * 1024 * 1024  # uncompressed; guards against zip bombs

_DATE = r"(\d{1,4})[/.-](\d{1,2})[/.-](\d{1,4})[,،]?\s+(\d{1,2}):(\d{2})(?::(\d{2}))?\s*([ap]\.?\s?m\.?|ص|م)?"
_HEADERS = [
    re.compile(rf"\[{_DATE}\]\s?(.*)", re.I | re.S),  # iPhone
    re.compile(rf"{_DATE}\s+-\s(.*)", re.I | re.S),  # Android
]
_INVISIBLE = re.compile("[\u200e\u200f\u202a-\u202e\u2066-\u2069\ufeff]")
_FILENAME = re.compile(
    r"^(?:whatsapp chat (?:with|-)|(?:محادثة|دردشة) (?:واتساب|whatsapp) (?:مع|-))\s*", re.I
)


class NotAnExport(ValueError):
    pass


def chat_title(filename: str) -> str:
    name = re.sub(r"\.(txt|zip)$", "", _INVISIBLE.sub("", filename), flags=re.I)
    name = re.sub(r"\s*\(\d+\)$", "", name.replace("_", " "))
    return _FILENAME.sub("", name).strip() or "WhatsApp chat"


def read_file(data: bytes) -> str:
    """Text of an export: a .txt file, or a .zip that contains one."""
    if data[:2] == b"PK":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                texts = [i for i in archive.infolist() if i.filename.lower().endswith(".txt")]
                if not texts:
                    raise NotAnExport("There is no .txt file in this zip.")
                # An attached .txt document can sit next to the chat, which has a known name.
                known = [i for i in texts if re.search(r"_chat\.txt$|whatsapp|واتساب", i.filename, re.I)]
                with archive.open((known or texts)[0]) as member:
                    data = member.read(MAX_TEXT + 1)
        except (zipfile.BadZipFile, RuntimeError, NotImplementedError) as error:
            raise NotAnExport("This zip file can't be opened.") from error
        if len(data) > MAX_TEXT:
            raise NotAnExport("The chat in this zip is too large.")
    return data.decode("utf-8", errors="replace")


def _ascii_digits(text: str) -> str:
    return "".join(str(unicodedata.decimal(c)) if c.isdecimal() else c for c in text)


def _split_header(line: str):
    for pattern in _HEADERS:
        # Only the start of the line is converted, so the message keeps its own digits.
        if match := pattern.fullmatch(_ascii_digits(line[:40]) + line[40:]):
            return match.groups()[:7], line[match.start(8) :]
    return None


def _moment(parts, day_first: bool, tz: ZoneInfo) -> int | None:
    a, b, c, hour, minute, second = (int(p or 0) for p in parts[:6])
    if a > 31:
        year, month, day = a, b, c
    else:
        year, (day, month) = c, (a, b) if day_first else (b, a)
    half = (parts[6] or "").lower()
    if half:
        hour = hour % 12 + (12 if half[0] in "pم" else 0)
    try:
        moment = datetime(year + 2000 if year < 100 else year, month, day, hour, minute, second)
    except ValueError:
        return None
    return int(moment.replace(tzinfo=tz).timestamp())


def parse(text: str, tz: ZoneInfo) -> list[tuple[str, int, str, str]]:
    """Return (ext_id, timestamp, sender, text) rows, ready for Store.add_messages."""
    entries = []
    for raw in text.splitlines():
        line = _INVISIBLE.sub("", raw).replace("\u202f", " ").replace("\u00a0", " ")
        entries.append((line, _split_header(line)))

    headers = [found[0] for _, found in entries if found]
    # Day/month order follows the phone's settings. A number above 12 settles it;
    # otherwise assume day first.
    short = [(int(p[0]), int(p[1])) for p in headers if int(p[0]) <= 31]
    day_first = any(a > 12 for a, _ in short) or not any(b > 12 for _, b in short)

    messages: list[list] = []
    for line, found in entries:
        ts = _moment(found[0], day_first, tz) if found else None
        if ts is not None:
            sender, colon, body = found[1].partition(": ")
            if not colon and found[1].endswith(":"):  # message starts on the next line
                sender, colon, body = found[1][:-1], ":", ""
            messages.append([ts, sender, body] if colon else [ts, "", found[1]])
        elif messages:
            messages[-1][2] += "\n" + line
    if not messages:
        raise NotAnExport("This doesn't look like a WhatsApp chat export.")

    # The id comes from the content, so importing a newer export of the same chat
    # adds only what is new.
    seen: Counter = Counter()
    rows = []
    for ts, sender, body in messages:
        body = body.strip()
        key = (ts, sender, body)
        seen[key] += 1
        digest = hashlib.sha256(repr((*key, seen[key])).encode()).hexdigest()[:24]
        rows.append((digest, ts, sender or "WhatsApp", body))
    return rows
