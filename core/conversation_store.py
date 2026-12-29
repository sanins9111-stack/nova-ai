"""SQLite-backed conversation persistence for the NOVA local UI."""
from __future__ import annotations
import sqlite3
import threading
from contextlib import contextmanager
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

class ConversationStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        with self._connect() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS conversations (
              id TEXT PRIMARY KEY, title TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS messages (
              id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
              role TEXT NOT NULL CHECK(role IN ('user','assistant','system')),
              content TEXT NOT NULL, model TEXT, route TEXT, created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_messages_conversation ON messages(conversation_id, created_at);
            """)
    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        """Yield a transaction-scoped connection and always close it afterwards."""
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()
    @staticmethod
    def _now(): return datetime.now(timezone.utc).isoformat()
    def list_conversations(self):
        with self._lock, self._connect() as db:
            return [dict(r) for r in db.execute("SELECT c.*, (SELECT content FROM messages m WHERE m.conversation_id=c.id AND m.role='user' ORDER BY created_at LIMIT 1) preview FROM conversations c ORDER BY updated_at DESC")]
    def create_conversation(self, title="گفتگوی جدید"):
        ident=str(uuid.uuid4()); now=self._now()
        with self._lock, self._connect() as db:
            db.execute("INSERT INTO conversations VALUES (?,?,?,?)",(ident,title,now,now))
        return {"id":ident,"title":title,"created_at":now,"updated_at":now}
    def rename_conversation(self, ident, title):
        with self._lock, self._connect() as db:
            cur=db.execute("UPDATE conversations SET title=?,updated_at=? WHERE id=?",(title,self._now(),ident))
            if not cur.rowcount: raise KeyError(ident)
    def delete_conversation(self, ident):
        with self._lock, self._connect() as db:
            db.execute("DELETE FROM conversations WHERE id=?",(ident,))
    def get_messages(self, ident, limit=100):
        with self._lock, self._connect() as db:
            if not db.execute("SELECT 1 FROM conversations WHERE id=?",(ident,)).fetchone(): raise KeyError(ident)
            return [dict(r) for r in db.execute("SELECT id,role,content,model,route,created_at FROM messages WHERE conversation_id=? ORDER BY created_at DESC LIMIT ?",(ident,limit))][::-1]
    def add_message(self, ident, role, content, model=None, route=None):
        now=self._now(); mid=str(uuid.uuid4())
        with self._lock, self._connect() as db:
            if not db.execute("SELECT 1 FROM conversations WHERE id=?",(ident,)).fetchone(): raise KeyError(ident)
            db.execute("INSERT INTO messages VALUES (?,?,?,?,?,?,?)",(mid,ident,role,content,model,route,now))
            if role=="user":
                row=db.execute("SELECT title FROM conversations WHERE id=?",(ident,)).fetchone()
                if row and row["title"]=="گفتگوی جدید":
                    title=content.strip().replace("\n"," ")[:48] or "گفتگوی جدید"
                    db.execute("UPDATE conversations SET title=?,updated_at=? WHERE id=?",(title,now,ident))
                else: db.execute("UPDATE conversations SET updated_at=? WHERE id=?",(now,ident))
            else: db.execute("UPDATE conversations SET updated_at=? WHERE id=?",(now,ident))
        return {"id":mid,"role":role,"content":content,"model":model,"route":route,"created_at":now}
    def clear_messages(self, ident):
        with self._lock, self._connect() as db: db.execute("DELETE FROM messages WHERE conversation_id=?",(ident,))
