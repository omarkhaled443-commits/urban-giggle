"""Runs the Google Apps Script in Node, with a small stand-in for Google Sheets."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent.parent / "tools" / "sheet_logger.gs"
GOOGLE = """
const show = (v) => String(v).replace(/^'/, "");
const sheet = (rows) => ({
  rows,
  getLastRow: () => rows.length,
  getDataRange: () => ({ getDisplayValues: () => rows.map((r) => r.map(show)) }),
  getRange: (r, c, h, w) => ({
    getDisplayValues: () => rows.slice(r - 1, r - 1 + h).map((x) => x.slice(c - 1, c - 1 + w).map(show)),
    setValues: (v) => v.forEach((x, i) => { rows[r - 1 + i] = x; }),
  }),
});
const tabs = { Inbox: sheet([Array(8).fill("h")]), Topics: sheet([["id", "n"], ["topic 7 in -100", "Log"]]) };
const SpreadsheetApp = { getActiveSpreadsheet: () => ({ getSheetByName: (n) => tabs[n] }), flush() {} };
const LockService = { getScriptLock: () => ({ waitLock() {}, releaseLock() {} }) };
const ContentService = { createTextOutput: (t) => t };
"""


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node")
def test_messages_become_rows_once():
    base = {
        "message_id": 5, "date": "2026-12-25T20:00:00+00:00",
        "chat": {"id": -100, "title": "Site", "is_forum": True},
        "from": {"first_name": "Ahmed", "username": "a"},
    }  # fmt: skip
    in_topic = {"is_topic_message": True, "message_thread_id": 7, "reply_to_message": {"message_id": 4}}
    posts = [
        {"ping": True},
        {**base, "text": "=1+1"},
        {**base, "text": "=1+1"},  # sent twice
        {**base, **in_topic, "message_id": 6, "text": "[topic: 3. Late] no concrete"},
        {**base, **in_topic, "message_id": 7, "text": "untagged"},
        {},
    ]
    run = f"""{GOOGLE}{SCRIPT.read_text()}
    const answers = {json.dumps(posts)}.map((p) => doPost({{ postData: {{ contents: JSON.stringify(p) }} }}));
    console.log(JSON.stringify([answers, tabs.Inbox.rows.slice(1)]));"""
    out = subprocess.run(["node", "-e", run], capture_output=True, text=True, check=True).stdout
    answers, rows = json.loads(out)
    assert answers == ["ok"] * 5 + ["not a message"]
    start = ["2026-12-25 20:00:00", "'Site", "'-100", "'Ahmed (@a)"]
    assert rows == [
        [*start, "'=1+1", 5, "", "'General"],
        [*start, "'no concrete", 6, 4, "'3. Late"],
        [*start, "'untagged", 7, 4, "'Log"],
    ]
