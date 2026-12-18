"""Genomsnittsmetoden och K4 – samma logik som Excel-filen.

Regler per typ:
  Köp / Mottaget / Ingående balans : innehav += antal_in, omkostnadsbelopp += sek
  Sälj            : avyttrat = antal_ut + avgift, försäljningspris = sek  (K4)
  Avgift          : avyttrat = avgift (eller antal_ut om avgift saknas), pris = avgiftens värde (K4)
  Egen överföring : bara nätverksavgiften avyttras (K4 om > 0); flyttat belopp räknas inte
  Justering       : avyttrat = antal_ut + avgift till snittpris, räknas INTE i K4
  Ignorera        : påverkar ingenting
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

from .db import UNITS

D0 = Decimal(0)
INKOP = {"Köp", "Mottaget", "Ingående balans"}


def parse_tid(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def lokal_tid(s: str, tz: str = "Europe/Stockholm") -> datetime:
    return parse_tid(s).astimezone(ZoneInfo(tz))


def rund(x: Decimal) -> int:
    return int(x.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _dec(v) -> Decimal | None:
    if v is None or v == "":
        return None
    return Decimal(str(v))


@dataclass
class Rad:
    tx: dict
    antal_in: Decimal
    antal_ut: Decimal
    avgift: Decimal
    sek: Decimal | None
    sek_kalla: str            # 'ditt', 'förslag', 'saknas'
    kop_sek: Decimal
    avyttrat: Decimal
    pris: Decimal | None
    omk_avyttrat: Decimal
    resultat: Decimal | None
    innehav: Decimal
    omk_total: Decimal
    snitt: Decimal
    k4: bool
    ar: int
    varningar: list[str] = field(default_factory=list)


def berakna(rows, asset: str, tz: str = "Europe/Stockholm") -> list[Rad]:
    unit = Decimal(UNITS[asset])
    Q = D0
    C = D0
    ut: list[Rad] = []
    for r in rows:
        r = dict(r)
        typ = r["typ"]
        a_in = Decimal(r["antal_in"] or 0) / unit
        a_ut = Decimal(r["antal_ut"] or 0) / unit
        fee = Decimal(r["avgift"] or 0) / unit
        mitt = _dec(r.get("sek_belopp"))
        forslag = _dec(r.get("sek_forslag"))
        sek = mitt if mitt is not None else forslag
        kalla = "ditt" if mitt is not None else ("förslag" if forslag is not None else "saknas")
        varn: list[str] = []
        kop = D0
        avy = D0
        pris = None
        k4 = False

        if typ in INKOP:
            if sek is None:
                varn.append("Köpbelopp saknas – räknas som 0 kr")
            kop = sek or D0
            Q += a_in
            C += kop
        elif typ == "Sälj":
            avy = a_ut + fee
            pris = sek
            k4 = True
        elif typ == "Avgift":
            avy = fee if fee > 0 else a_ut
            pris = sek
            k4 = True
        elif typ == "Egen överföring":
            avy = fee
            pris = sek if fee > 0 else None
            k4 = fee > 0
        elif typ == "Justering":
            avy = a_ut + fee
        # Ignorera: ingenting

        if k4 and pris is None:
            varn.append("Försäljningspris saknas – räknas som 0 kr")
            pris = D0

        omk = D0
        if avy > 0:
            if Q <= 0:
                varn.append("Avyttrar mer än du äger enligt uträkningen – saknas ett köp?")
            else:
                if avy > Q + Decimal("0.000000001"):
                    varn.append("Avyttrar mer än du äger enligt uträkningen – saknas ett köp?")
                omk = C / Q * min(avy, Q)
            Q -= avy
            C -= omk
            if Q <= 0:
                C = D0

        res = (pris - omk) if k4 else None
        ut.append(Rad(
            tx=r, antal_in=a_in, antal_ut=a_ut, avgift=fee, sek=sek, sek_kalla=kalla,
            kop_sek=kop, avyttrat=avy, pris=pris if k4 else None, omk_avyttrat=omk, resultat=res,
            innehav=Q, omk_total=C, snitt=(C / Q if Q > 0 else D0), k4=k4,
            ar=lokal_tid(r["tid"], tz).year, varningar=varn,
        ))
    return ut


def k4(rader_per_asset: dict[str, list[Rad]], ar: int) -> dict:
    """K4 avsnitt D: vinster och förluster var för sig per valuta (hela kronor), plus varje affär."""
    namn = {"BTC": "Bitcoin (BTC)", "SOL": "Solana (SOL)"}
    summeringar = []
    affarer = []
    for asset, rader in rader_per_asset.items():
        aktuella = [r for r in rader if r.k4 and r.ar == ar and r.avyttrat > 0]
        for rr in aktuella:
            p, o = rund(rr.pris), rund(rr.omk_avyttrat)
            affarer.append({"asset": asset, "beteckning": namn.get(asset, asset), "tid": rr.tx["tid"],
                            "antal": rr.avyttrat, "pris": p, "omk": o,
                            "vinst": max(p - o, 0), "forlust": max(o - p, 0), "typ": rr.tx["typ"]})
        for etikett, villkor in (("affärer med vinst", lambda x: x > 0), ("affärer med förlust", lambda x: x < 0)):
            valda = [r for r in aktuella if villkor(r.resultat)]
            p = rund(sum((r.pris for r in valda), D0))
            o = rund(sum((r.omk_avyttrat for r in valda), D0))
            summeringar.append({"asset": asset, "beteckning": namn.get(asset, asset), "avser": etikett,
                                "antal": sum((r.avyttrat for r in valda), D0), "pris": p, "omk": o,
                                "vinst": max(p - o, 0), "forlust": max(o - p, 0), "st": len(valda)})
    vinst = sum(s["vinst"] for s in summeringar)
    forlust = sum(s["forlust"] for s in summeringar)
    avdrag = rund(Decimal(forlust) * Decimal("0.7"))
    return {
        "ar": ar, "summeringar": summeringar, "affarer": affarer,
        "pris": sum(s["pris"] for s in summeringar), "omk": sum(s["omk"] for s in summeringar),
        "vinst": vinst, "forlust": forlust, "avdrag70": avdrag,
        "skatteeffekt": rund((Decimal(vinst) - avdrag) * Decimal("0.3")),
    }
