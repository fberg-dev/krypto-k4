"""SQLite-lagring. Belopp i krypto lagras som heltal i minsta enhet (satoshi / lamport)."""
from __future__ import annotations

import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

UNITS = {"BTC": 10**8, "SOL": 10**9}
DECIMALER = {"BTC": 8, "SOL": 9}

TYPER = ["Köp", "Mottaget", "Sälj", "Avgift", "Egen överföring", "Justering", "Ignorera", "Ingående balans"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS tx (
    id TEXT PRIMARY KEY,
    asset TEXT NOT NULL,
    kalla TEXT NOT NULL,              -- 'kedja', 'manuell', 'config'
    txid TEXT,
    tid TEXT NOT NULL,                -- ISO 8601 UTC
    typ TEXT NOT NULL,
    antal_in INTEGER NOT NULL DEFAULT 0,
    antal_ut INTEGER NOT NULL DEFAULT 0,
    avgift INTEGER NOT NULL DEFAULT 0,
    sek_belopp REAL,                  -- ditt belopp: köpbelopp eller försäljningspris
    sek_forslag REAL,                 -- marknadsvärde som hämtats automatiskt
    status TEXT NOT NULL DEFAULT 'ny',-- 'ny' = behöver granskas, 'klar'
    beskrivning TEXT,
    notering TEXT,
    skapad TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS kop_import (
    id TEXT PRIMARY KEY,
    kalla TEXT NOT NULL,
    asset TEXT NOT NULL,
    tid TEXT NOT NULL,
    antal INTEGER NOT NULL,
    sek REAL NOT NULL,
    matchad_tx TEXT
);
CREATE TABLE IF NOT EXISTS meta (
    nyckel TEXT PRIMARY KEY,
    varde TEXT
);
"""

_lock = threading.RLock()


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class DB:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        with _lock:
            self.conn.executescript(SCHEMA)
            self.conn.commit()

    # ---- meta
    def get_meta(self, k: str, default=None):
        with _lock:
            r = self.conn.execute("SELECT varde FROM meta WHERE nyckel=?", (k,)).fetchone()
        return r["varde"] if r else default

    def set_meta(self, k: str, v) -> None:
        with _lock:
            self.conn.execute("INSERT INTO meta(nyckel,varde) VALUES(?,?) ON CONFLICT(nyckel) DO UPDATE SET varde=excluded.varde", (k, None if v is None else str(v)))
            self.conn.commit()

    # ---- transaktioner
    def get(self, tx_id: str):
        with _lock:
            return self.conn.execute("SELECT * FROM tx WHERE id=?", (tx_id,)).fetchone()

    def exists(self, tx_id: str) -> bool:
        return self.get(tx_id) is not None

    def insert(self, **f) -> bool:
        """Lägger till en transaktion. Returnerar False om id redan finns (rör aldrig dina ändringar)."""
        f.setdefault("skapad", now_iso())
        cols = ",".join(f)
        q = ",".join("?" for _ in f)
        with _lock:
            cur = self.conn.execute(f"INSERT OR IGNORE INTO tx({cols}) VALUES({q})", tuple(f.values()))
            self.conn.commit()
            return cur.rowcount > 0

    def upsert_config(self, **f) -> None:
        f.setdefault("skapad", now_iso())
        cols = ",".join(f)
        q = ",".join("?" for _ in f)
        upd = ",".join(f"{c}=excluded.{c}" for c in f if c not in ("id", "skapad"))
        with _lock:
            self.conn.execute(f"INSERT INTO tx({cols}) VALUES({q}) ON CONFLICT(id) DO UPDATE SET {upd}", tuple(f.values()))
            self.conn.commit()

    def update(self, tx_id: str, **f) -> None:
        if not f:
            return
        sets = ",".join(f"{k}=?" for k in f)
        with _lock:
            self.conn.execute(f"UPDATE tx SET {sets} WHERE id=?", (*f.values(), tx_id))
            self.conn.commit()

    def delete(self, tx_id: str) -> None:
        with _lock:
            self.conn.execute("DELETE FROM tx WHERE id=?", (tx_id,))
            self.conn.execute("UPDATE kop_import SET matchad_tx=NULL WHERE matchad_tx=?", (tx_id,))
            self.conn.commit()

    def has_txid(self, asset: str, txid: str) -> bool:
        with _lock:
            return self.conn.execute("SELECT 1 FROM tx WHERE asset=? AND txid=?", (asset, txid)).fetchone() is not None

    def delete_kalla(self, kalla: str) -> int:
        with _lock:
            cur = self.conn.execute("DELETE FROM tx WHERE kalla=?", (kalla,))
            self.conn.commit()
            return cur.rowcount

    def all(self, asset: str | None = None) -> list[sqlite3.Row]:
        with _lock:
            if asset:
                return self.conn.execute("SELECT * FROM tx WHERE asset=? ORDER BY tid, skapad, id", (asset,)).fetchall()
            return self.conn.execute("SELECT * FROM tx ORDER BY tid, skapad, id").fetchall()

    def count_nya(self, asset: str | None = None) -> int:
        with _lock:
            if asset:
                return self.conn.execute("SELECT COUNT(*) FROM tx WHERE status='ny' AND asset=?", (asset,)).fetchone()[0]
            return self.conn.execute("SELECT COUNT(*) FROM tx WHERE status='ny'").fetchone()[0]

    # ---- importerade köp
    def insert_kop(self, **f) -> bool:
        cols = ",".join(f)
        q = ",".join("?" for _ in f)
        with _lock:
            cur = self.conn.execute(f"INSERT OR IGNORE INTO kop_import({cols}) VALUES({q})", tuple(f.values()))
            self.conn.commit()
            return cur.rowcount > 0

    def kop(self, endast_omatchade: bool = False):
        with _lock:
            q = "SELECT * FROM kop_import" + (" WHERE matchad_tx IS NULL" if endast_omatchade else "") + " ORDER BY tid"
            return self.conn.execute(q).fetchall()

    def matcha_kop(self, kop_id: str, tx_id: str) -> None:
        with _lock:
            self.conn.execute("UPDATE kop_import SET matchad_tx=? WHERE id=?", (tx_id, kop_id))
            self.conn.commit()
