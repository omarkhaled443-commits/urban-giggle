"""SQLite storage: chats, messages, tasks, drafts and the conversation with the owner."""

import contextlib
import os
import sqlite3
import time
import unicodedata

FORWARDED = "forwarded"  # chat id that collects whatever the owner forwards to the bot

SCHEMA = """
CREATE TABLE IF NOT EXISTS chats (
    id TEXT PRIMARY KEY, source TEXT NOT NULL, title TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY, chat_id TEXT NOT NULL, ext_id TEXT NOT NULL,
    ts INTEGER NOT NULL, sender TEXT NOT NULL, text TEXT NOT NULL, norm TEXT NOT NULL,
    UNIQUE (chat_id, ext_id));
CREATE INDEX IF NOT EXISTS messages_by_time ON messages (chat_id, ts, id);
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY, text TEXT NOT NULL, due INTEGER,
    reminded INTEGER NOT NULL DEFAULT 0, done INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS drafts (
    id INTEGER PRIMARY KEY, chat_id TEXT NOT NULL, text TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending');
CREATE TABLE IF NOT EXISTS history (
    id INTEGER PRIMARY KEY, role TEXT NOT NULL, content TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS topics (
    chat_id TEXT, thread_id INTEGER, name TEXT NOT NULL, PRIMARY KEY (chat_id, thread_id));
CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

_ARABIC = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي", "ة": "ه", "ـ": None})


def normalise(text: str) -> str:
    """Fold case, digits, diacritics and Arabic spelling variants, so searches match."""
    text = text.translate(_ARABIC)
    text = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    text = "".join(str(unicodedata.decimal(c)) if c.isdecimal() else c for c in text)
    return text.casefold()


class Store:
    def __init__(self, path: str):
        if folder := os.path.dirname(path):
            os.makedirs(folder, mode=0o700, exist_ok=True)
        if path != ":memory:":
            # Messages are private: only this account may read them, in files from older versions too.
            # SQLite gives the -wal and -shm files it makes the same permissions.
            os.close(os.open(path, os.O_RDWR | os.O_CREAT, 0o600))
            for file in (path, f"{path}-wal", f"{path}-shm"):
                with contextlib.suppress(FileNotFoundError, PermissionError):
                    os.chmod(file, 0o600)
        self.db = sqlite3.connect(path, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA secure_delete=ON")  # overwrite deleted text in the file
        self.db.executescript(SCHEMA)

    # --- owner ---

    def relay_url(self) -> str:
        row = self.db.execute("SELECT value FROM settings WHERE name = 'relay_url'").fetchone()
        return row["value"] if row else ""

    def set_relay_url(self, url: str) -> None:
        self.db.execute("INSERT OR REPLACE INTO settings VALUES ('relay_url', ?)", (url,))

    def owner(self) -> int | None:
        row = self.db.execute("SELECT value FROM settings WHERE name = 'owner'").fetchone()
        return int(row["value"]) if row else None

    def set_owner(self, user_id: int) -> None:
        self.db.execute("INSERT OR REPLACE INTO settings VALUES ('owner', ?)", (str(user_id),))

    # --- chats ---

    def save_chat(self, chat_id: str, source: str, title: str, active: bool = True) -> None:
        self.db.execute(
            "INSERT INTO chats VALUES (?, ?, ?, ?) ON CONFLICT (id) DO UPDATE"
            " SET title = excluded.title, active = excluded.active",
            (chat_id, source, title, int(active)),
        )

    def deactivate_chat(self, chat_id: str) -> None:
        self.db.execute("UPDATE chats SET active = 0 WHERE id = ?", (chat_id,))

    def chat(self, chat_id: str) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM chats WHERE id = ?", (chat_id,)).fetchone()

    def is_active(self, chat_id: str) -> bool:
        row = self.chat(chat_id)
        return bool(row and row["active"])

    def chats(self) -> list[sqlite3.Row]:
        return self.db.execute(
            "SELECT c.*, COUNT(m.id) AS count, MIN(m.ts) AS first, MAX(m.ts) AS last"
            " FROM chats c LEFT JOIN messages m ON m.chat_id = c.id"
            " GROUP BY c.id ORDER BY last DESC"
        ).fetchall()

    def forget_chat(self, chat_id: str) -> int:
        """Delete the stored messages and drafts. A live group stays connected.

        The conversation with the owner goes too, because answers in it can quote the chat.
        """
        count = self.db.execute("DELETE FROM messages WHERE chat_id = ?", (chat_id,)).rowcount
        # Keep the emptied rows: a reused number would let an old Send button send a newer draft.
        self.db.execute("UPDATE drafts SET text = '', status = 'deleted' WHERE chat_id = ?", (chat_id,))
        self.clear_history()
        self.db.execute(
            "DELETE FROM chats WHERE id = ? AND NOT (source = 'telegram' AND active = 1)", (chat_id,)
        )
        self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")  # the log holds copies of the text
        return count

    def migrate_chat(self, old: str, new: str, title: str) -> None:
        """Telegram gives a group a new id when it is upgraded to a supergroup."""
        if not self.is_active(old):
            return
        # Message ids restart in the new group, so keep the old ones apart.
        self.db.execute(
            "UPDATE messages SET chat_id = ?, ext_id = ? || ':' || ext_id WHERE chat_id = ?",
            (new, old, old),
        )
        self.db.execute("UPDATE drafts SET chat_id = ? WHERE chat_id = ?", (new, old))
        self.db.execute("DELETE FROM chats WHERE id = ?", (old,))
        self.save_chat(new, "telegram", title)

    def save_topic(self, chat_id: str, thread_id: int, name: str) -> None:
        self.db.execute("INSERT OR REPLACE INTO topics VALUES (?, ?, ?)", (chat_id, thread_id, name))

    def topic(self, chat_id: str, thread_id: int) -> str:
        row = self.db.execute(
            "SELECT name FROM topics WHERE chat_id = ? AND thread_id = ?", (chat_id, thread_id)
        ).fetchone()
        return row["name"] if row else ""

    # --- messages ---

    def add_messages(self, chat_id: str, rows: list[tuple[str, int, str, str]]) -> int:
        """Store (ext_id, ts, sender, text) rows. Returns how many were new."""
        count = "SELECT COUNT(*) FROM messages WHERE chat_id = ?"
        before = self.db.execute(count, (chat_id,)).fetchone()[0]
        self.db.execute("BEGIN")
        try:
            self.db.executemany(
                "INSERT INTO messages (chat_id, ext_id, ts, sender, text, norm)"
                " VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (chat_id, ext_id) DO UPDATE"
                " SET text = excluded.text, norm = excluded.norm",
                [(chat_id, e, ts, sender, text, normalise(text)) for e, ts, sender, text in rows],
            )
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        return self.db.execute(count, (chat_id,)).fetchone()[0] - before

    def find_messages(
        self,
        chat_id: str | None = None,
        query: str = "",
        sender: str = "",
        since: int | None = None,
        until: int | None = None,
        before_id: int | None = None,
        limit: int = 100,
    ) -> tuple[list[sqlite3.Row], int]:
        """Newest matching messages in time order, and the total number that match."""
        where, args = ["1"], []
        if chat_id:
            where.append("m.chat_id = ?")
            args.append(chat_id)
        for word in normalise(query).split():
            where.append("instr(m.norm, ?) > 0")
            args.append(word)
        if since is not None:
            where.append("m.ts >= ?")
            args.append(since)
        if until is not None:
            where.append("m.ts < ?")
            args.append(until)
        if before_id is not None:
            where.append("(m.ts, m.id) < (SELECT ts, id FROM messages WHERE id = ?)")
            args.append(before_id)
        if sender:
            self.db.create_function("norm", 1, normalise, deterministic=True)
            where.append("instr(norm(m.sender), ?) > 0")
            args.append(normalise(sender))
        source = f"FROM messages m JOIN chats c ON c.id = m.chat_id WHERE {' AND '.join(where)}"
        total = self.db.execute(f"SELECT COUNT(*) {source}", args).fetchone()[0]
        rows = self.db.execute(
            f"SELECT m.*, c.title {source} ORDER BY m.ts DESC, m.id DESC LIMIT ?", [*args, limit]
        ).fetchall()
        return rows[::-1], total

    # --- tasks ---

    def add_task(self, text: str, due: int | None) -> int:
        return self.db.execute("INSERT INTO tasks (text, due) VALUES (?, ?)", (text, due)).lastrowid

    def open_tasks(self) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM tasks WHERE done = 0 ORDER BY due IS NULL, due, id").fetchall()

    def complete_task(self, task_id: int) -> bool:
        return bool(
            self.db.execute("UPDATE tasks SET done = 1 WHERE id = ? AND done = 0", (task_id,)).rowcount
        )

    def due_tasks(self) -> list[sqlite3.Row]:
        return self.db.execute(
            "SELECT * FROM tasks WHERE done = 0 AND reminded = 0 AND due <= ? ORDER BY due",
            (int(time.time()),),
        ).fetchall()

    def mark_reminded(self, task_id: int) -> None:
        self.db.execute("UPDATE tasks SET reminded = 1 WHERE id = ?", (task_id,))

    # --- drafts ---

    def add_draft(self, chat_id: str, text: str) -> int:
        return self.db.execute("INSERT INTO drafts (chat_id, text) VALUES (?, ?)", (chat_id, text)).lastrowid

    def draft(self, draft_id: int) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM drafts WHERE id = ?", (draft_id,)).fetchone()

    def move_draft(self, draft_id: int, old: str, new: str) -> bool:
        """Change a draft's status. False if it was not in the old one (e.g. a double tap)."""
        return bool(
            self.db.execute(
                "UPDATE drafts SET status = ? WHERE id = ? AND status = ?", (new, draft_id, old)
            ).rowcount
        )

    # --- conversation with the owner ---

    def history(self) -> list[dict]:
        rows = self.db.execute("SELECT role, content FROM history ORDER BY id").fetchall()
        return [dict(row) for row in rows]

    def add_turn(self, user: str, assistant: str) -> None:
        self.db.executemany(
            "INSERT INTO history (role, content) VALUES (?, ?)",
            [("user", user), ("assistant", assistant)],
        )
        # Trim in blocks rather than every turn, so the prompt cache stays useful.
        if self.db.execute("SELECT COUNT(*) FROM history").fetchone()[0] > 40:
            self.db.execute(
                "DELETE FROM history WHERE id NOT IN (SELECT id FROM history ORDER BY id DESC LIMIT 20)"
            )

    def clear_history(self) -> None:
        self.db.execute("DELETE FROM history")
