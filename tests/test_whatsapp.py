import io
import zipfile
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from assistant import whatsapp

TZ = ZoneInfo("Africa/Cairo")


def parsed(text):
    return [
        (datetime.fromtimestamp(ts, TZ).strftime("%Y-%m-%d %H:%M:%S"), sender, body)
        for _, ts, sender, body in whatsapp.parse(text, TZ)
    ]


def test_android():
    text = (
        "25/12/2026, 10:05 - Messages are end-to-end encrypted.\n"
        "25/12/2026, 10:06 - Ahmed Ali: RFI 12 is open\nsecond line: detail\n"
        "25/12/2026, 2:07\u202fpm - +20 100 000 0000: ok"
    )
    assert parsed(text) == [
        ("2026-12-25 10:05:00", "WhatsApp", "Messages are end-to-end encrypted."),
        ("2026-12-25 10:06:00", "Ahmed Ali", "RFI 12 is open\nsecond line: detail"),
        ("2026-12-25 14:07:00", "+20 100 000 0000", "ok"),
    ]


def test_iphone_month_first():
    text = "\u200e[1/2/26, 12:05:33 AM] Sara: hi\n[1/15/26, 12:06:00 PM] Sara: \u200eimage omitted"
    assert parsed(text) == [
        ("2026-01-02 00:05:33", "Sara", "hi"),
        ("2026-01-15 12:06:00", "Sara", "image omitted"),
    ]


def test_arabic():
    text = "٥\u200f/١٢\u200f/٢٠٢٦، ١٠:٠٥ م - أحمد: التسليم يوم ٧\n٥/١٢/٢٠٢٦، ١٠:٠٦ ص - أحمد: تمام"
    assert parsed(text) == [
        ("2026-12-05 22:05:00", "أحمد", "التسليم يوم ٧"),
        ("2026-12-05 10:06:00", "أحمد", "تمام"),
    ]


def test_ids_are_stable_and_keep_repeats():
    text = "25/12/2026, 10:06 - A: ok\n25/12/2026, 10:06 - A: ok"
    ids = [row[0] for row in whatsapp.parse(text, TZ)]
    assert len(set(ids)) == 2
    longer = whatsapp.parse(text + "\n26/12/2026, 10:00 - A: new", TZ)
    assert [row[0] for row in longer[:2]] == ids


def test_zip_and_rejects():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("notes.txt", "other")
        archive.writestr("_chat.txt", "[25/12/2026, 10:05:00] A: hi")
    assert "A: hi" in whatsapp.read_file(buffer.getvalue())
    with pytest.raises(whatsapp.NotAnExport):
        whatsapp.read_file(b"PK broken")
    with pytest.raises(whatsapp.NotAnExport):
        whatsapp.parse("just some notes", TZ)


@pytest.mark.parametrize(
    "name",
    [
        "WhatsApp Chat with Site Team.txt",
        "WhatsApp Chat - Site Team.zip",
        "WhatsApp Chat with Site Team (1).txt",
    ],
)
def test_title(name):
    assert whatsapp.chat_title(name) == "Site Team"
