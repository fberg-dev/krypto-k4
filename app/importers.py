"""Läser köphistorik (CSV) från MoonPay och Ramp och kopplar köpen till insättningarna på kedjan.

På kedjan syns bara att BTC kom in – inte vad du betalade. Köpbeloppet (inklusive alla avgifter)
hämtas därför från köptjänstens egen export.
"""
from __future__ import annotations

import csv
import io
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from .db import UNITS

TOLERANS_DAGAR = 3


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _antal(asset: str, v: str) -> int:
    return int((Decimal(v) * UNITS[asset]).to_integral_value())


def tolka_csv(text: str) -> tuple[str, list[dict]]:
    """Känner igen formatet och returnerar (källa, köp)."""
    text = text.lstrip("\ufeff")
    rader = list(csv.DictReader(io.StringIO(text)))
    if not rader:
        return "okänd", []
    f = set(rader[0].keys())
    kop = []
    if {"operation", "baseCurrencyAmount", "quoteCurrency", "quoteCurrencyAmount"} <= f:
        for r in rader:
            if r["operation"].lower() != "buy" or r["status"].lower() != "completed":
                continue
            asset = r["quoteCurrency"].upper()
            if asset not in UNITS or not r["quoteCurrencyAmount"] or r["baseCurrency"].lower() != "sek":
                continue
            sek = sum(Decimal(r.get(k) or 0) for k in ("baseCurrencyAmount", "feeAmount", "extraFeeAmount", "networkFeeAmount"))
            tid = datetime.fromisoformat(r["createdAt"].replace("Z", "+00:00"))
            kop.append({"id": f"moonpay:{r['id']}", "kalla": "MoonPay", "asset": asset, "tid": _iso(tid),
                        "antal": _antal(asset, r["quoteCurrencyAmount"]), "sek": float(sek)})
        return "MoonPay", kop
    if {"Transaction Type", "Source Amount", "Destination Amount", "Destination Asset"} <= f:
        for r in rader:
            if r["Transaction Type"].upper() != "BUY" or r["Status"].upper() != "COMPLETED":
                continue
            asset = r["Destination Asset"].upper()
            if asset not in UNITS or r["Source Asset"].upper() != "SEK":
                continue
            tid = datetime.fromisoformat(r["Date"][:10]).replace(hour=12, tzinfo=timezone.utc)
            kop.append({"id": f"ramp:{r['Date']}:{r['Destination Amount']}", "kalla": "Ramp", "asset": asset,
                        "tid": _iso(tid), "antal": _antal(asset, r["Destination Amount"]), "sek": float(Decimal(r["Source Amount"]))})
        return "Ramp", kop
    return "okänd", []


def matcha(db) -> int:
    """Kopplar omatchade köp till inkommande transaktioner med samma antal inom några dagar."""
    n = 0
    redan = {k["matchad_tx"] for k in db.kop() if k["matchad_tx"]}
    for k in db.kop(endast_omatchade=True):
        kt = datetime.fromisoformat(k["tid"].replace("Z", "+00:00"))
        kandidater = []
        for t in db.all(k["asset"]):
            if t["kalla"] != "kedja" or t["antal_in"] <= 0 or t["id"] in redan:
                continue
            if t["status"] == "klar" and t["sek_belopp"] is not None and not (t["notering"] or "").startswith("Automatiskt"):
                continue
            tt = datetime.fromisoformat(t["tid"].replace("Z", "+00:00"))
            if abs(tt - kt) > timedelta(days=TOLERANS_DAGAR):
                continue
            diff = abs(t["antal_in"] - k["antal"]) / max(k["antal"], 1)
            if diff <= 0.001:
                kandidater.append((abs(tt - kt), t))
        if kandidater:
            _, t = min(kandidater, key=lambda x: x[0])
            db.update(t["id"], typ="Köp", sek_belopp=k["sek"], status="klar",
                      notering=f"{k['kalla']} {k['tid'][:10]} (matchad mot CSV)")
            db.matcha_kop(k["id"], t["id"])
            redan.add(t["id"])
            n += 1
    return n
