import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator


class Storage:
    def __init__(self, path: Path, starting_balance: float) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS positions (
                    symbol TEXT PRIMARY KEY,
                    quantity REAL NOT NULL,
                    entry_price REAL NOT NULL,
                    entry_notional REAL NOT NULL,
                    entry_fee REAL NOT NULL,
                    entry_time TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS fills (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL,
                    quantity REAL NOT NULL,
                    price REAL NOT NULL,
                    fee REAL NOT NULL,
                    realized_pnl REAL,
                    note TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    level TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    symbol TEXT,
                    message TEXT NOT NULL,
                    details TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS events_timestamp_idx ON events(timestamp DESC);
                CREATE INDEX IF NOT EXISTS fills_timestamp_idx ON fills(timestamp DESC);
                """
            )
            connection.execute(
                "INSERT OR IGNORE INTO kv(key, value) VALUES('cash', ?)",
                (str(float(starting_balance)),),
            )
            connection.execute(
                "INSERT OR IGNORE INTO kv(key, value) VALUES('paused', 'false')"
            )

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    @staticmethod
    def now() -> str:
        return datetime.now(timezone.utc).isoformat()

    def get_value(self, key: str, default: Any = None) -> Any:
        with self._connect() as connection:
            row = connection.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        if row is None:
            return default
        try:
            return json.loads(row["value"])
        except json.JSONDecodeError:
            return row["value"]

    def set_value(self, key: str, value: Any) -> None:
        encoded = json.dumps(value)
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO kv(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, encoded),
            )

    def get_cash(self) -> float:
        return float(self.get_value("cash", 0.0))

    def set_cash(self, value: float) -> None:
        self.set_value("cash", float(value))

    def is_paused(self) -> bool:
        return bool(self.get_value("paused", False))

    def set_paused(self, paused: bool) -> None:
        self.set_value("paused", paused)

    def get_last_candle(self, symbol: str) -> int | None:
        value = self.get_value(f"last_candle:{symbol}")
        return int(value) if value is not None else None

    def set_last_candle(self, symbol: str, timestamp: int) -> None:
        self.set_value(f"last_candle:{symbol}", int(timestamp))

    def get_day_start_equity(self, day_key: str) -> float | None:
        value = self.get_value(f"day_start_equity:{day_key}")
        return float(value) if value is not None else None

    def set_day_start_equity(self, day_key: str, equity: float) -> None:
        self.set_value(f"day_start_equity:{day_key}", float(equity))

    def positions(self) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute("SELECT * FROM positions ORDER BY symbol").fetchall()
        return [dict(row) for row in rows]

    def position(self, symbol: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM positions WHERE symbol=?", (symbol,)).fetchone()
        return dict(row) if row is not None else None

    def save_position(self, position: dict[str, Any]) -> None:
        with self._connect() as connection:
            connection.execute(
                """INSERT INTO positions(symbol, quantity, entry_price, entry_notional, entry_fee, entry_time)
                VALUES(:symbol, :quantity, :entry_price, :entry_notional, :entry_fee, :entry_time)
                ON CONFLICT(symbol) DO UPDATE SET quantity=excluded.quantity,
                entry_price=excluded.entry_price, entry_notional=excluded.entry_notional,
                entry_fee=excluded.entry_fee, entry_time=excluded.entry_time""",
                position,
            )

    def delete_position(self, symbol: str) -> None:
        with self._connect() as connection:
            connection.execute("DELETE FROM positions WHERE symbol=?", (symbol,))

    def add_fill(self, fill: dict[str, Any]) -> None:
        with self._connect() as connection:
            connection.execute(
                """INSERT INTO fills(timestamp, symbol, side, quantity, price, fee, realized_pnl, note)
                VALUES(:timestamp, :symbol, :side, :quantity, :price, :fee, :realized_pnl, :note)""",
                fill,
            )

    def recent_fills(self, limit: int = 30) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM fills ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(row) for row in rows]

    def add_event(
        self,
        event_type: str,
        message: str,
        symbol: str | None = None,
        level: str = "INFO",
        details: dict[str, Any] | None = None,
    ) -> None:
        with self._connect() as connection:
            connection.execute(
                """INSERT INTO events(timestamp, level, event_type, symbol, message, details)
                VALUES(?, ?, ?, ?, ?, ?)""",
                (self.now(), level, event_type, symbol, message, json.dumps(details or {})),
            )

    def recent_events(self, limit: int = 40) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        events = [dict(row) for row in rows]
        for event in events:
            event["details"] = json.loads(event["details"])
        return events

    def realized_pnl(self) -> float:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT COALESCE(SUM(realized_pnl), 0) AS pnl FROM fills WHERE side='SELL'"
            ).fetchone()
        return float(row["pnl"])