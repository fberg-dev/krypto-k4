"""Bitcoin via en Esplora-kompatibel API (mempool.space som standard).

Läser bara. Adresser tas fram ur din xpub/zpub (endast publik nyckel) eller anges direkt.
"""
from __future__ import annotations

import logging
import time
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
    """Snäll mot API:et: paus mellan frågor, väntar och försöker igen vid 429, och minns vad
    den redan har sett (cache) så att varje synk bara frågar om det som kan ha ändrats."""

    def __init__(self, api: str, http: httpx.Client | None = None, cache: dict | None = None,
                 paus: float = 0.4, max_forsok: int = 6):
        self.api = api.rstrip("/")
        self.http = http or httpx.Client(timeout=30)
        self.cache = cache if cache is not None else {}
        self.cache.setdefault("hogsta", {})   # "xpub|typ|kedja" -> högsta använda index
        self.cache.setdefault("antal", {})    # adress -> antal transaktioner senast
        self.paus = paus
        self.max_forsok = max_forsok
        self._senast = 0.0

    def _get(self, path: str):
        for forsok in range(self.max_forsok):
            vanta = self.paus - (time.monotonic() - self._senast)
            if vanta > 0:
                time.sleep(vanta)
            r = self.http.get(self.api + path)
            self._senast = time.monotonic()
            if r.status_code == 429 or r.status_code >= 500:
                try:
                    sek = float(r.headers.get("Retry-After", ""))
                except ValueError:
                    sek = 0
                sek = max(sek, min(10 * (forsok + 1), 60))
                log.info("mempool svarade %s – väntar %.0f s och försöker igen", r.status_code, sek)
                time.sleep(sek)
                continue
            r.raise_for_status()
            return r.json()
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

    def hitta_adresser(self, xpubs: list[str], adresser: list[str], skripttyp: str | None, gap: int) -> dict[str, int]:
        """Alla använda adresser med antal transaktioner.

        Adresser som redan är kända kontrolleras en gång var. Nya adresser letas bara efter
        den högsta använda, tills `gap` oanvända i rad."""
        hogsta = self.cache["hogsta"]
        kanda = self.cache["antal"]
        anvanda: dict[str, int] = {}
        for a in adresser:
            anvanda[a] = self.antal_tx(a)
        for xp in xpubs:
            typer = [skripttyp] if skripttyp else PROVA_TYPER.get(xp.strip()[:4], ["p2wpkh"])
            for typ in typer:
                for kedja in (0, 1):
                    nyckel = f"{xp}|{typ}|{kedja}"
                    topp = hogsta.get(nyckel, -1)
                    for i in range(topp + 1):                      # kända, använda adresser
                        a = adress(xp, kedja, i, typ)
                        if a in kanda:
                            anvanda[a] = self.antal_tx(a)
                    tomma, i = 0, topp + 1                         # leta efter nya
                    while tomma < gap:
                        a = adress(xp, kedja, i, typ)
                        n = self.antal_tx(a)
                        if n > 0:
                            anvanda[a] = n
                            hogsta[nyckel] = i
                            tomma = 0
                        else:
                            tomma += 1
                        i += 1
        return anvanda

    def hamta(self, xpubs: list[str], adresser: list[str], skripttyp: str | None, gap: int) -> list[KedjeTx]:
        anvanda = self.hitta_adresser(xpubs, adresser, skripttyp, gap)
        egna = set(anvanda)
        txs: dict[str, dict] = {}
        for a, n in anvanda.items():
            if self.cache["antal"].get(a) == n:
                continue                                           # inget nytt på adressen
            for t in self.adress_tx(a):
                txs[t["txid"]] = t
        ut = [k for t in txs.values() if (k := tolka_tx(t, egna))]
        # spara antal först när transaktionerna är hämtade (obekräftade räknas om nästa gång)
        for a, n in anvanda.items():
            obekraftade = any(not (t.get("status") or {}).get("confirmed") for t in txs.values()
                              if any(o.get("scriptpubkey_address") == a for o in t.get("vout", [])))
            if not obekraftade:
                self.cache["antal"][a] = n
        return sorted(ut, key=lambda k: k.tid)
