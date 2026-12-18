"""Läser in din befintliga Excel-fil och kopplar ihop den med kedjan.

- Excel-filen (bladen BTC och SOL) är din historik. Varje rad blir en transaktion, i samma ordning.
- Transaktioner som synken hittar på kedjan och som redan finns i Excel kopplas till Excel-raden
  (samma antal och avgift, inom några dagar) – de läggs inte till en gång till.
- Inkommande transaktioner på kedjan som ligger före Excel-filens sista datum och inte matchar något
  är flyttar från dina egna plånböcker (t.ex. QuickBit → Exodus). De märks automatiskt som
  "Egen överföring" och påverkar inte uträkningen.
"""
from __future__ import annotations

import hashlib
import io
import logging
import re
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from openpyxl import load_workbook

from .db import UNITS

log = logging.getLogger(__name__)
TOLERANS = timedelta(days=3)
EXCEL_TYPER = {"Köp", "Sälj", "Avgift", "Mottaget", "Justering"}
TXID_BTC = re.compile(r"\b[0-9a-f]{64}\b")
TXID_SOL = re.compile(r"\b[1-9A-HJ-NP-Za-km-z]{80,90}\b")


def _iso(dt: datetime) -> str:
    return dt.astimezone(ZoneInfo("UTC")).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _tid(v, tz: str) -> datetime | None:
    """Datumcellen kan vara ett riktigt datum eller text som '2025-03' / '2025'."""
    z = ZoneInfo(tz)
    if isinstance(v, datetime):
        return (v if v.time() != time(0) else v.replace(hour=12)).replace(tzinfo=z)
    if isinstance(v, date):
        return datetime.combine(v, time(12), z)
    if v is None:
        return None
    s = str(v).strip()
    for fmt, l in (("%Y-%m-%d %H:%M", 16), ("%Y-%m-%d", 10), ("%Y-%m", 7), ("%Y", 4)):
        try:
            d = datetime.strptime(s[:l], fmt)
            return d.replace(hour=12 if l <= 10 else d.hour, day=d.day, tzinfo=z)
        except ValueError:
            continue
    return None


def _num(v) -> Decimal:
    if v in (None, ""):
        return Decimal(0)
    return Decimal(str(v).replace(",", ".").replace(" ", ""))


def _hitta_blad(wb, asset: str):
    if asset in wb.sheetnames:
        return wb[asset]
    for ws in wb.worksheets:
        h = [str(c.value or "") for c in ws[4]] if ws.max_row >= 4 else []
        if any(f"Köpt/mottaget {asset}" in x for x in h):
            return ws
    return None


def las_excel(data: bytes, tz: str = "Europe/Stockholm") -> list[dict]:
    wb = load_workbook(io.BytesIO(data), data_only=False)
    rader = []
    for asset in UNITS:
        ws = _hitta_blad(wb, asset)
        if ws is None:
            continue
        u = UNITS[asset]
        foreg: datetime | None = None
        for r in range(5, ws.max_row + 1):
            typ = ws[f"C{r}"].value
            if typ not in EXCEL_TYPER:
                continue
            t = _tid(ws[f"A{r}"].value, tz)
            if t is None:
                continue
            # behåll radernas ordning: varje rad minst en sekund efter föregående
            if foreg is not None and t <= foreg:
                t = foreg + timedelta(seconds=1)
            foreg = t
            e, f, g, h, i = (_num(ws[f"{c}{r}"].value) for c in "EFGHI")
            p = str(ws[f"P{r}"].value or "")
            m = (TXID_BTC if asset == "BTC" else TXID_SOL).search(p)
            rad = {"asset": asset, "tid": _iso(t), "typ": typ, "antal_in": 0, "antal_ut": 0, "avgift": 0,
                   "sek_belopp": None, "beskrivning": str(ws[f"D{r}"].value or "") or None,
                   "notering": (p.replace(m.group(0), "").strip(" ·") if m else p) or None,
                   "txid": m.group(0) if m else None, "excel_rad": f"{ws.title}!{r}"}
            if typ in ("Köp", "Mottaget"):
                rad.update(antal_in=int(e * u), sek_belopp=float(f))
            elif typ == "Sälj":
                rad.update(antal_ut=int(g * u), avgift=int(h * u), sek_belopp=float(i))
            elif typ == "Avgift":
                rad.update(avgift=int((h if h > 0 else g) * u), sek_belopp=float(i))
            elif typ == "Justering":
                rad.update(antal_ut=int(g * u), avgift=int(h * u))
            rader.append(rad)
    return rader


def importera_excel(db, data: bytes, tz: str = "Europe/Stockholm") -> dict:
    """Ersätter tidigare Excel-import med innehållet i filen och kopplar mot kedjan."""
    rader = las_excel(data, tz)
    if not rader:
        raise ValueError("Hittade inga rader. Filen ska ha bladen BTC och/eller SOL i samma upplägg som "
                         "'Krypto genomsnittsmetoden BTC + SOL.xlsx'.")
    # Kedjetransaktioner som var kopplade till den gamla importen ska kunna kopplas om
    db.delete_kalla("excel")
    for n, r in enumerate(rader):
        db.insert(id=f"excel:{r['asset']}:{n:04d}", asset=r["asset"], kalla="excel", txid=r["txid"], tid=r["tid"],
                  typ=r["typ"], antal_in=r["antal_in"], antal_ut=r["antal_ut"], avgift=r["avgift"],
                  sek_belopp=r["sek_belopp"], sek_forslag=None, status="klar", beskrivning=r["beskrivning"],
                  notering=r["notering"])
    sista = max(datetime.fromisoformat(r["tid"].replace("Z", "+00:00")).astimezone(ZoneInfo(tz)).date() for r in rader)
    db.set_meta("excel_till", sista.isoformat())
    db.set_meta("excel_hash", hashlib.sha256(data).hexdigest())
    kopplade = koppla(db, tz)
    return {"rader": len(rader), "till": sista.isoformat(), "kopplade": kopplade}


def importera_mapp(db, mapp: Path, tz: str) -> dict | None:
    """Läser automatiskt in den senaste .xlsx-filen i /config/import om den är ny eller ändrad."""
    if not mapp.is_dir():
        return None
    filer = sorted(mapp.glob("*.xlsx"), key=lambda p: p.stat().st_mtime)
    if not filer:
        return None
    data = filer[-1].read_bytes()
    if hashlib.sha256(data).hexdigest() == db.get_meta("excel_hash"):
        return None
    res = importera_excel(db, data, tz)
    log.info("Importerade %s: %s", filer[-1].name, res)
    return res


def _t(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _matchar(k, e) -> bool:
    if k["asset"] != e["asset"] or abs(_t(k["tid"]) - _t(e["tid"])) > TOLERANS:
        return False
    if k["antal_in"] > 0:
        return e["typ"] in ("Köp", "Mottaget") and e["antal_in"] == k["antal_in"]
    if e["typ"] == "Sälj":
        return e["antal_ut"] == k["antal_ut"] and e["avgift"] == k["avgift"]
    if e["typ"] == "Avgift":
        return k["antal_ut"] == 0 and e["avgift"] == k["avgift"]
    return False


def koppla(db, tz: str = "Europe/Stockholm") -> int:
    """Slår ihop kedjetransaktioner med motsvarande Excel-/manuella rader. Returnerar antal kopplingar."""
    till = db.get_meta("excel_till")
    till = date.fromisoformat(till) if till else None
    n = 0
    alla = [dict(r) for r in db.all()]
    lediga = [r for r in alla if r["kalla"] in ("excel", "manuell") and not r["txid"]]
    # i tidsordning: lika stora transaktioner samma dag kopplas till Excel-raderna i samma ordning
    for k in sorted((r for r in alla if r["kalla"] == "kedja"), key=lambda r: r["tid"]):
        kandidater = [e for e in lediga if _matchar(k, e)]
        if kandidater:
            e = min(kandidater, key=lambda e: e["tid"])
            db.update(e["id"], txid=k["txid"])
            db.delete(k["id"])
            lediga.remove(e)
            n += 1
            continue
        lokal = _t(k["tid"]).astimezone(ZoneInfo(tz)).date()
        auto = k["status"] == "ny" or (k["notering"] or "").startswith("Automatiskt")
        if till and lokal <= till and auto and k["antal_in"] > 0:
            db.update(k["id"], typ="Egen överföring", status="klar", sek_belopp=None,
                      notering="Flytt till plånboken – köpet finns redan i Excel-historiken")
    return n
