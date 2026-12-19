"""Bitcoin via en Esplora-kompatibel API (mempool.space som standard).

Läser bara. Adresser tas fram ur din xpub/zpub (endast publik nyckel) eller anges direkt.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

import httpx
from embit import bip32, script

from . import KedjeTx

log = logging.getLogger(__name__)

PREFIX_TYP = {"xpub": "p2wpkh", "zpub": "p2wpkh", "ypub": "p2sh-p2wpkh", "tpub": "p2wpkh", "vpub": "p2wpkh"}
# Vilka adresstyper som provas per nyckel när ingen skripttyp anges.
# Exodus kan ge två zpub: en för bc1q (segwit) och en för bc1p (taproot) – båda provas.
PROVA_TYPER = {"zpub": ["p2wpkh", "p2tr"], "vpub": ["p2wpkh", "p2tr"], "ypub": ["p2sh-p2wpkh"],
               "xpub": ["p2pkh", "p2wpkh", "p2tr"], "tpub": ["p2pkh", "p2wpkh", "p2tr"]}


def adress(xpub: str, kedja: int, index: int, skripttyp: str | None = None) -> str:
    k = bip32.HDKey.from_string(xpub.strip())
    typ = skripttyp or PREFIX_TYP.get(xpub.strip()[:4], "p2wpkh")
    pub = k.derive([kedja, index]).key
    if typ == "p2wpkh":
        sc = script.p2wpkh(pub)
    elif typ == "p2sh-p2wpkh":
        sc = script.p2sh(script.p2wpkh(pub))
    elif typ == "p2pkh":
        sc = script.p2pkh(pub)
    elif typ == "p2tr":
        sc = script.p2tr(pub)
    else:
        raise ValueError(f"Okänd skripttyp: {typ}")
    return sc.address()


def tolka_tx(tx: dict, egna: set[str]) -> KedjeTx | None:
    """Räknar ut vad en transaktion betyder för dina adresser. None om den inte rör dig eller är obekräftad."""
    st = tx.get("status") or {}
    if not st.get("confirmed"):
        return None
    spent = sum(v["prevout"]["value"] for v in tx.get("vin", [])
                if v.get("prevout") and v["prevout"].get("scriptpubkey_address") in egna)
    recv = sum(o["value"] for o in tx.get("vout", []) if o.get("scriptpubkey_address") in egna)
    if spent == 0 and recv == 0:
        return None
    tid = datetime.fromtimestamp(st["block_time"], timezone.utc).isoformat().replace("+00:00", "Z")
    if spent > 0:
        externt = sum(o["value"] for o in tx.get("vout", []) if o.get("scriptpubkey_address") not in egna)
        avgift = int(tx.get("fee") or 0)
        typ = "Sälj" if externt > 0 else "Egen överföring"
        return KedjeTx("BTC", tx["txid"], tid, 0, externt, avgift, typ)
    return KedjeTx("BTC", tx["txid"], tid, recv, 0, 0, "Köp")


class BtcKlient:
    def __init__(self, api: str, http: httpx.Client | None = None):
        self.api = api.rstrip("/")
        self.http = http or httpx.Client(timeout=30)

    def _get(self, path: str):
        r = self.http.get(self.api + path)
        r.raise_for_status()
        return r.json()

    def antal_tx(self, adr: str) -> int:
        d = self._get(f"/address/{adr}")
        return d["chain_stats"]["tx_count"] + d["mempool_stats"]["tx_count"]

    def adress_tx(self, adr: str) -> list[dict]:
        alla = list(self._get(f"/address/{adr}/txs"))
        bekraftade = [t for t in alla if (t.get("status") or {}).get("confirmed")]
        # bläddra bakåt i bekräftad historik (25 per sida)
        while len(bekraftade) >= 25 and len(bekraftade) % 25 == 0:
            sida = self._get(f"/address/{adr}/txs/chain/{bekraftade[-1]['txid']}")
            if not sida:
                break
            bekraftade.extend(sida)
            alla.extend(sida)
            if len(sida) < 25:
                break
        return alla

    def hitta_adresser(self, xpubs: list[str], adresser: list[str], skripttyp: str | None, gap: int) -> set[str]:
        """Alla adresser som används. Från xpub: tar fram adresser tills `gap` oanvända i rad."""
        anvanda: set[str] = set(adresser)
        for xp in xpubs:
            typer = [skripttyp] if skripttyp else PROVA_TYPER.get(xp.strip()[:4], ["p2wpkh"])
            for typ in typer:
                for kedja in (0, 1):
                    tomma, i = 0, 0
                    while tomma < gap:
                        a = adress(xp, kedja, i, typ)
                        if self.antal_tx(a) > 0:
                            anvanda.add(a)
                            tomma = 0
                        else:
                            tomma += 1
                        i += 1
        return anvanda

    def hamta(self, xpubs: list[str], adresser: list[str], skripttyp: str | None, gap: int) -> list[KedjeTx]:
        egna = self.hitta_adresser(xpubs, adresser, skripttyp, gap)
        txs: dict[str, dict] = {}
        for a in egna:
            for t in self.adress_tx(a):
                txs[t["txid"]] = t
        ut = [k for t in txs.values() if (k := tolka_tx(t, egna))]
        return sorted(ut, key=lambda k: k.tid)
