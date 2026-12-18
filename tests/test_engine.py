"""Genomsnittsmetoden med påhittade siffror (räknade för hand)."""
from decimal import Decimal

from app.engine import berakna, k4

S = 10**8


def tx(i, tid, typ, a_in=0, a_ut=0, fee=0, sek=None, status="klar"):
    return {"id": str(i), "asset": "BTC", "kalla": "test", "txid": None, "tid": tid, "typ": typ,
            "antal_in": round(a_in * S), "antal_ut": round(a_ut * S), "avgift": round(fee * S),
            "sek_belopp": sek, "sek_forslag": None, "status": status, "beskrivning": "", "notering": None}


RADER = [
    tx(0, "2029-12-31T22:59:59Z", "Ingående balans", a_in=0.003, sek=3000),
    tx(1, "2030-01-10T10:00:00Z", "Köp", a_in=0.001, sek=900),
    tx(2, "2030-02-01T10:00:00Z", "Sälj", a_ut=0.002, fee=0.00001, sek=1800),
    tx(3, "2030-03-01T10:00:00Z", "Köp", a_in=0.002, sek=1700),
    tx(4, "2030-03-01T11:00:00Z", "Köp", a_in=0.002, sek=1700),
    tx(5, "2030-04-01T10:00:00Z", "Sälj", a_ut=0.003, fee=0.00001, sek=2700),
]


def test_kedjan():
    r = berakna(RADER, "BTC")
    # 3900 / 0,004 * 0,00201 = 1959,75
    assert r[2].omk_avyttrat == Decimal("1959.75") and r[2].resultat == Decimal("-159.75")
    assert abs(r[5].resultat - Decimal("16.50")) < Decimal("0.01")
    assert r[-1].innehav == Decimal("0.00298")
    assert abs(r[-1].omk_total - Decimal("2656.75")) < Decimal("0.01")


def test_k4():
    res = k4({"BTC": berakna(RADER, "BTC")}, 2030)
    assert (res["vinst"], res["forlust"]) == (17, 160)
    assert res["avdrag70"] == 112
    assert len(res["affarer"]) == 2


def test_ingaende_balans_ger_ingen_affar():
    assert k4({"BTC": berakna(RADER, "BTC")}, 2029)["affarer"] == []


def test_egen_overforing_avyttrar_bara_avgiften():
    rader = [tx(0, "2030-01-01T10:00:00Z", "Köp", a_in=0.01, sek=10000),
             tx(1, "2030-02-01T10:00:00Z", "Egen överföring", a_ut=0.005, fee=0.0001, sek=8)]
    r = berakna(rader, "BTC")
    assert r[1].avyttrat == Decimal("0.0001")
    assert r[1].innehav == Decimal("0.0099")
    assert r[1].resultat == Decimal(8) - Decimal(100)


def test_justering_raknas_inte_i_k4():
    rader = [tx(0, "2030-01-01T10:00:00Z", "Köp", a_in=0.01, sek=10000),
             tx(1, "2030-02-01T10:00:00Z", "Justering", fee=0.001)]
    r = berakna(rader, "BTC")
    assert not r[1].k4 and r[1].innehav == Decimal("0.009")
    assert k4({"BTC": r}, 2030)["affarer"] == []


def test_ignorera_och_varning():
    rader = [tx(0, "2030-01-01T10:00:00Z", "Ignorera", a_in=1, sek=1),
             tx(1, "2030-02-01T10:00:00Z", "Sälj", a_ut=0.1, sek=100)]
    r = berakna(rader, "BTC")
    assert r[0].innehav == 0
    assert r[1].varningar
