"""Solana via JSON-RPC. Följer bara SOL (inte SPL-tokens)."""
from __future__ import annotations

import logging
from datetime import datetime, timezone

import httpx

from . import KedjeTx

log = logging.getLogger(__name__)


def _nyckel(k) -> str:
    return k["pubkey"] if isinstance(k, dict) else k


def tolka_tx(sig: str, tx: dict, egna: set[str]) -> KedjeTx | None:
    if not tx or not tx.get("meta") or tx.get("blockTime") is None:
        return None
    meta = tx["meta"]
    nycklar = [_nyckel(k) for k in tx["transaction"]["message"]["accountKeys"]]
    # adresser som laddas via address lookup tables
    loaded = meta.get("loadedAddresses") or {}
    nycklar += loaded.get("writable", []) + loaded.get("readonly", [])
    netto = 0
    for i, k in enumerate(nycklar):
        if k in egna and i < len(meta["postBalances"]):
            netto += meta["postBalances"][i] - meta["preBalances"][i]
    betalar_avgift = nycklar[0] in egna
    avgift = int(meta.get("fee") or 0) if betalar_avgift else 0
    if netto == 0 and avgift == 0:
        return None
    tid = datetime.fromtimestamp(tx["blockTime"], timezone.utc).isoformat().replace("+00:00", "Z")
    if meta.get("err") is not None:
        # misslyckad transaktion: bara avgiften har dragits
        return KedjeTx("SOL", sig, tid, 0, 0, avgift, "Avgift") if avgift else None
    if netto > 0:
        return KedjeTx("SOL", sig, tid, netto, 0, 0, "Köp")
    skickat = -netto - avgift
    if skickat <= 0:
        return KedjeTx("SOL", sig, tid, 0, 0, avgift, "Avgift")
    return KedjeTx("SOL", sig, tid, 0, skickat, avgift, "Sälj")


class SolKlient:
    def __init__(self, rpc: str, http: httpx.Client | None = None):
        self.rpc = rpc
        self.http = http or httpx.Client(timeout=30)
        self._id = 0

    def _call(self, metod: str, params: list):
        self._id += 1
        r = self.http.post(self.rpc, json={"jsonrpc": "2.0", "id": self._id, "method": metod, "params": params})
        r.raise_for_status()
        d = r.json()
        if "error" in d:
            raise RuntimeError(f"Solana RPC-fel: {d['error']}")
        return d["result"]

    def signaturer(self, adr: str, till: str | None = None) -> list[str]:
        ut, fore = [], None
        while True:
            opts = {"limit": 1000}
            if fore:
                opts["before"] = fore
            if till:
                opts["until"] = till
            sida = self._call("getSignaturesForAddress", [adr, opts])
            ut += [s["signature"] for s in sida]
            if len(sida) < 1000:
                return ut
            fore = sida[-1]["signature"]

    def hamta(self, adresser: list[str], kanda: set[str]) -> list[KedjeTx]:
        egna = set(adresser)
        sigs: list[str] = []
        for a in adresser:
            sigs += [s for s in self.signaturer(a) if s not in kanda]
        ut = []
        for s in dict.fromkeys(sigs):
            tx = self._call("getTransaction", [s, {"encoding": "jsonParsed", "maxSupportedTransactionVersion": 0}])
            if (k := tolka_tx(s, tx, egna)):
                ut.append(k)
        return sorted(ut, key=lambda k: k.tid)
