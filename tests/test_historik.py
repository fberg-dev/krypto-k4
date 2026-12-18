"""Excel-historik + kedjan: inget dubbelt, inget att märka upp."""
import io
from datetime import datetime
from decimal import Decimal

from openpyxl import Workbook

from app import engine, historik, sync
from app.chains import KedjeTx
from app.config import Config
from app.db import DB


def _excel() -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "BTC"
    ws["E4"] = "Köpt/mottaget BTC"
    rader = [
        ("2029-03", "Köp", "Börs", 0.002, 2000, None, None, None, ""),
        ("2029-06", "Sälj", "Börs", None, None, 0.001, 0.00001, 1100, ""),
        (datetime(2030, 1, 15), "Köp", "Ramp", 0.00031234, 300, None, None, None, ""),
        (datetime(2030, 3, 1), "Köp", "MoonPay", 0.00055, 500, None, None, None, ""),
        (datetime(2030, 3, 1), "Köp", "MoonPay", 0.00055, 500, None, None, None, ""),
        (datetime(2030, 3, 1), "Sälj", "Plånbok", None, None, 0.0009, 0.000005, 800, ""),
    ]
    for i, (a, c, d, e, f, g, h, i_, p) in enumerate(rader, start=5):
        for col, v in zip("ACDEFGHIP", (a, c, d, e, f, g, h, i_, p)):
            ws[f"{col}{i}"] = v
        ws[f"N{i}"] = "=1+1"  # formler ska ignoreras
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


class FastPris:
    def sek_pris(self, asset, tid):
        return Decimal(700000)


KEDJA = [
    KedjeTx("BTC", "aa" * 32, "2029-08-01T10:00:00Z", 100000, 0, 0, "Köp"),          # flytt från egen börs
    KedjeTx("BTC", "bb" * 32, "2030-01-15T09:00:00Z", 31234, 0, 0, "Köp"),
    KedjeTx("BTC", "cc" * 32, "2030-03-01T09:00:00Z", 55000, 0, 0, "Köp"),
    KedjeTx("BTC", "dd" * 32, "2030-03-01T10:00:00Z", 55000, 0, 0, "Köp"),
    KedjeTx("BTC", "ee" * 32, "2030-03-01T11:00:00Z", 0, 90000, 500, "Sälj"),
    KedjeTx("BTC", "ff" * 32, "2030-12-01T12:00:00Z", 0, 10000, 500, "Sälj"),       # ny efter historiken
]


def test_excel_och_kedja_kopplas(tmp_path):
    db = DB(tmp_path / "k.db")
    res = historik.importera_excel(db, _excel())
    assert res["rader"] == 6 and res["till"] == "2030-03-01"
    for _ in range(2):  # två synkar ger samma resultat
        sync.spara(db, Config(), FastPris(), KEDJA)
        historik.koppla(db)
    rader = [dict(r) for r in db.all("BTC")]
    assert len(rader) == 8                       # 6 från Excel + flytten + den nya försäljningen
    assert db.count_nya() == 0                   # inget att märka upp – allt fylls i automatiskt
    ny = db.get("BTC:" + "ff" * 32)
    assert ny["typ"] == "Sälj" and ny["sek_belopp"] == 70.0 and ny["status"] == "klar"
    flytt = db.get("BTC:" + "aa" * 32)
    assert flytt["typ"] == "Egen överföring" and flytt["status"] == "klar"
    moon = [r for r in rader if r["kalla"] == "excel" and r["antal_in"] == 55000]
    assert [r["txid"] for r in moon] == ["cc" * 32, "dd" * 32]  # samma ordning som på kedjan
    salj = [r for r in rader if r["kalla"] == "excel" and r["typ"] == "Sälj" and r["antal_ut"] == 90000][0]
    assert salj["txid"] == "ee" * 32 and salj["sek_belopp"] == 800


def test_ny_import_ersatter_och_kopplar_om(tmp_path):
    db = DB(tmp_path / "k.db")
    historik.importera_excel(db, _excel())
    sync.spara(db, Config(), FastPris(), KEDJA)
    historik.koppla(db)
    historik.importera_excel(db, _excel())      # samma fil igen, t.ex. efter ändring i Excel
    sync.spara(db, Config(), FastPris(), KEDJA)
    historik.koppla(db)
    excelrader = [r for r in db.all("BTC") if r["kalla"] == "excel"]
    assert len(excelrader) == 6
    assert sum(1 for r in excelrader if r["txid"]) == 4
    assert len(db.all("BTC")) == 8


def test_radordning_bevaras():
    rader = historik.las_excel(_excel())
    tider = [r["tid"] for r in rader]
    assert tider == sorted(tider) and len(set(tider)) == len(tider)
    r = engine.berakna([dict(x, id=str(i), sek_forslag=None, status="klar", kalla="excel") for i, x in enumerate(rader)], "BTC")
    assert r[1].resultat == Decimal(1100 - 1010)
