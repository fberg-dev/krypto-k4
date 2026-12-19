"""Hämtar nya transaktioner från kedjorna och lägger in dem för granskning."""
from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime, time as dtime
from decimal import Decimal
from zoneinfo import ZoneInfo

import httpx

from . import historik, importers
from .config import DATA_DIR
from .chains import KedjeTx
from .chains.btc import BtcKlient
from .chains.sol import SolKlient
from .config import Config
from .db import DB, UNITS, now_iso
from .engine import lokal_tid
from .prices import Priser

log = logging.getLogger(__name__)
_synk_lock = threading.Lock()
AUTO = "Automatiskt: marknadsvärde vid tidpunkten"
EXCEL_FIL = "Krypto K4.xlsx"


def las_in_balans(db: DB, cfg: Config) -> None:
    """Ingående balans från config.yml blir en egen rad (uppdateras om du ändrar config)."""
    for b in cfg.ingaende_balans:
        slut = datetime.combine(b.datum, dtime(23, 59, 59), ZoneInfo(cfg.tidszon))
        tid = slut.astimezone(ZoneInfo("UTC")).isoformat().replace("+00:00", "Z")
        db.upsert_config(
            id=f"ib:{b.asset}", asset=b.asset, kalla="config", txid=None, tid=tid, typ="Ingående balans",
            antal_in=int((b.antal * UNITS[b.asset]).to_integral_value()), antal_ut=0, avgift=0,
            sek_belopp=float(b.omkostnadsbelopp), sek_forslag=None, status="klar",
            beskrivning="Ingående balans (från config.yml)", notering=None,
        )


def _forslag(priser: Priser, k: KedjeTx) -> float | None:
    pris = priser.sek_pris(k.asset, k.tid)
    if pris is None:
        return None
    u = Decimal(UNITS[k.asset])
    if k.forslag_typ == "Köp":
        antal = k.antal_in
    elif k.forslag_typ == "Sälj":
        antal = k.antal_ut
    else:
        antal = k.avgift
    return float((Decimal(antal) / u * pris).quantize(Decimal("0.01")))


def _beskrivning(k: KedjeTx) -> str:
    return {"Köp": "Inkommande", "Sälj": "Utgående", "Egen överföring": "Flytt mellan egna adresser",
            "Avgift": "Bara avgift"}.get(k.forslag_typ, k.forslag_typ)


def _notifiera(cfg: Config, nya: list[KedjeTx]) -> None:
    if not cfg.ntfy_url or not nya:
        return
    rader = []
    for k in nya:
        u = UNITS[k.asset]
        belopp = (k.antal_in - k.antal_ut - k.avgift) / u
        rader.append(f"{lokal_tid(k.tid, cfg.tidszon):%Y-%m-%d %H:%M} {belopp:+.8f} {k.asset}")
    try:
        httpx.post(cfg.ntfy_url, content=("Nya kryptotransaktioner att märka upp:\n" + "\n".join(rader)).encode(),
                   headers={"Title": "krypto-k4"}, timeout=10)
    except Exception as e:  # noqa: BLE001
        log.warning("Kunde inte skicka notis: %s", e)


def spara(db: DB, cfg: Config, priser: Priser, kedje_tx: list[KedjeTx]) -> list[KedjeTx]:
    nya = []
    for k in kedje_tx:
        if cfg.startdatum and lokal_tid(k.tid, cfg.tidszon).date() <= cfg.startdatum:
            continue
        tid_id = f"{k.asset}:{k.txid}"
        if db.exists(tid_id) or db.has_txid(k.asset, k.txid):
            continue
        try:
            forslag = _forslag(priser, k)
        except Exception as e:  # noqa: BLE001
            log.warning("Inget pris för %s: %s", tid_id, e)
            forslag = None
        # Fylls i automatiskt med marknadsvärdet. Bara om priset saknas behöver du göra något.
        if db.insert(id=tid_id, asset=k.asset, kalla="kedja", txid=k.txid, tid=k.tid, typ=k.forslag_typ,
                     antal_in=k.antal_in, antal_ut=k.antal_ut, avgift=k.avgift, sek_belopp=forslag,
                     sek_forslag=forslag, status="klar" if forslag is not None else "ny",
                     beskrivning=_beskrivning(k), notering=AUTO if forslag is not None else None):
            nya.append(k)
    return nya


def synka(db: DB, cfg: Config, btc: BtcKlient | None = None, sol: SolKlient | None = None,
          priser: Priser | None = None) -> dict:
    if not _synk_lock.acquire(blocking=False):
        return {"status": "pågår redan"}
    try:
        priser = priser or Priser(db, coingecko_nyckel=cfg.coingecko_api_nyckel)
        las_in_balans(db, cfg)
        try:
            historik.importera_mapp(db, DATA_DIR / "import", cfg.tidszon)
        except Exception as e:  # noqa: BLE001
            log.warning("Kunde inte läsa Excel i import-mappen: %s", e)
        alla: list[KedjeTx] = []
        fel = []
        if cfg.btc_xpubs or cfg.btc_adresser:
            try:
                if btc is None:
                    try:
                        cache = json.loads(db.get_meta("btc_cache") or "{}")
                    except ValueError:
                        cache = {}
                    btc = BtcKlient(cfg.btc_api, cache=cache)
                try:
                    alla += btc.hamta(cfg.btc_xpubs, cfg.btc_adresser, cfg.btc_skripttyp, cfg.btc_gap_limit)
                finally:
                    db.set_meta("btc_cache", json.dumps(btc.cache))
            except Exception as e:  # noqa: BLE001
                log.exception("BTC-synk misslyckades")
                fel.append(f"BTC: {e}")
        if cfg.sol_adresser:
            try:
                sol = sol or SolKlient(cfg.sol_rpc)
                kanda = {r["txid"] for r in db.all("SOL") if r["txid"]}
                alla += sol.hamta(cfg.sol_adresser, kanda)
            except Exception as e:  # noqa: BLE001
                log.exception("SOL-synk misslyckades")
                fel.append(f"SOL: {e}")
        nya = spara(db, cfg, priser, alla)
        kopplade = historik.koppla(db, cfg.tidszon)
        nya = [k for k in nya if db.exists(f"{k.asset}:{k.txid}")]
        matchade = importers.matcha(db)
        skriv_excel(db, cfg)
        _notifiera(cfg, nya)
        db.set_meta("senaste_synk", now_iso())
        db.set_meta("senaste_synk_fel", "; ".join(fel) if fel else "")
        log.info("Synk klar: %d nya, %d kopplade till historiken, %d matchade köp, fel: %s",
                 len(nya), kopplade, matchade, fel or "inga")
        return {"status": "klar", "nya": len(nya), "kopplade": kopplade, "matchade": matchade, "fel": fel}
    finally:
        _synk_lock.release()


def skriv_excel(db: DB, cfg: Config) -> None:
    """Håller en uppdaterad Excel-fil i appdata-mappen (samma upplägg som din, med formler)."""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from . import excel
    if not db.all():
        return
    try:
        ar = datetime.now(ZoneInfo(cfg.tidszon)).year
        data = excel.bygg(db, cfg.assets, ar, cfg.tidszon)
        mal = DATA_DIR / EXCEL_FIL
        tmp = mal.with_suffix(".tmp")
        tmp.write_bytes(data)
        tmp.replace(mal)
    except Exception as e:  # noqa: BLE001
        log.warning("Kunde inte skriva Excel-filen: %s", e)


def starta_bakgrund(db: DB, cfg: Config) -> threading.Thread | None:
    if cfg.synk_intervall_minuter <= 0:
        return None

    def loop():
        while True:
            try:
                synka(db, cfg)
            except Exception:  # noqa: BLE001
                log.exception("Synk kraschade")
            time.sleep(cfg.synk_intervall_minuter * 60)

    t = threading.Thread(target=loop, name="synk", daemon=True)
    t.start()
    return t
