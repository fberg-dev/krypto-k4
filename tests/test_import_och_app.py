import importlib
from pathlib import Path

MOONPAY = '''"id","operation","baseCurrency","baseCurrencyAmount","createdAt","quoteCurrency","quoteCurrencyAmount","feeAmount","extraFeeAmount","networkFeeAmount","status"
"x1","buy","sek",466.00,"2030-03-01T10:00:00.000Z","btc",0.00055,20.00,10.00,4.00,"completed"
"x2","buy","sek",466.00,"2030-03-01T10:05:00.000Z","btc",,20.00,10.00,4.00,"failed"
'''
RAMP = '''"Transaction Type","Date","Status","Source Amount","Source Asset","Destination Amount","Destination Asset"
"BUY","2030-01-15","COMPLETED","300","SEK","0.00031234","BTC"
'''


def test_tolka_csv():
    from app.importers import tolka_csv
    k, kop = tolka_csv(MOONPAY)
    assert k == "MoonPay" and len(kop) == 1
    assert kop[0]["antal"] == 55000 and abs(kop[0]["sek"] - 500.00) < 0.001
    k, kop = tolka_csv(RAMP)
    assert k == "Ramp" and kop[0]["antal"] == 31234 and kop[0]["sek"] == 300


def _app(tmp_path: Path, monkeypatch):
    (tmp_path / "config.yml").write_text("""
synk_intervall_minuter: 0
ingaende_balans:
  BTC: {datum: 2029-12-31, antal: 0.003, omkostnadsbelopp: 3000}
""", encoding="utf-8")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    import app.config, app.main
    importlib.reload(app.config)
    m = importlib.reload(app.main)
    m.STATE.clear()
    return m


def test_matchning_och_sidor(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    m = _app(tmp_path, monkeypatch)
    with TestClient(m.app) as c:
        db = m.STATE["db"]
        db.insert(id="BTC:t1", asset="BTC", kalla="kedja", txid="t1", tid="2030-03-01T10:10:00Z", typ="Köp",
                  antal_in=55000, antal_ut=0, avgift=0, sek_belopp=None, sek_forslag=950.0, status="ny",
                  beskrivning="Inkommande", notering=None)
        db.insert(id="BTC:t2", asset="BTC", kalla="kedja", txid="t2", tid="2030-04-01T10:00:00Z", typ="Sälj",
                  antal_in=0, antal_ut=90000, avgift=500, sek_belopp=None, sek_forslag=800.0, status="ny",
                  beskrivning="Utgående", notering=None)
        r = c.post("/import", files={"fil": ("m.csv", MOONPAY.encode(), "text/csv")}, follow_redirects=False)
        assert r.status_code == 303
        t = db.get("BTC:t1")
        assert t["status"] == "klar" and abs(t["sek_belopp"] - 500) < 0.001
        for url in ("/", "/transaktioner/BTC", "/transaktioner/SOL", "/k4?ar=2030", "/import", "/halsa"):
            assert c.get(url).status_code == 200, url
        r = c.post("/tx/BTC:t2/spara", data={"typ": "Sälj", "sek_belopp": "", "notering": "test", "anvand_forslag": "1"},
                   follow_redirects=False)
        assert r.status_code == 303 and db.get("BTC:t2")["sek_belopp"] == 800.0
        r = c.post("/tx/ny", data={"asset": "SOL", "tid": "2030-05-01T12:00", "typ": "Mottaget", "antal": "0,002",
                                   "sek_belopp": "0"}, follow_redirects=False)
        assert r.status_code == 303 and len(db.all("SOL")) == 1
        x = c.get("/export.xlsx?ar=2030")
        assert x.status_code == 200 and x.content[:2] == b"PK"
        assert "K4" in c.get("/k4?ar=2030").text


def test_basic_auth(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    (tmp_path / "config.yml").write_text("synk_intervall_minuter: 0\nauth: {anvandare: jo, losenord: hemligt}\n")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    import app.config, app.main
    importlib.reload(app.config)
    m = importlib.reload(app.main)
    m.STATE.clear()
    with TestClient(m.app) as c:
        assert c.get("/").status_code == 401
        assert c.get("/", auth=("jo", "hemligt")).status_code == 200


def test_miljovariabler(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("BTC_XPUB", "zpubA, zpubB")
    monkeypatch.setenv("SOL_ADRESSER", "SolX")
    monkeypatch.setenv("WEB_ANVANDARE", "jo")
    monkeypatch.setenv("WEB_LOSENORD", "x")
    monkeypatch.setenv("SYNK_MINUTER", "5")
    import app.config
    c = importlib.reload(app.config).load(tmp_path / "finns-inte.yml")
    assert c.btc_xpubs == ["zpubA", "zpubB"] and c.sol_adresser == ["SolX"]
    assert c.auth_anvandare == "jo" and c.synk_intervall_minuter == 5


def test_valkomstsida_och_excel_upload(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SYNK_MINUTER", "0")
    import app.config, app.main
    importlib.reload(app.config)
    m = importlib.reload(app.main)
    m.STATE.clear()
    from tests.test_historik import _excel
    with TestClient(m.app) as c:
        assert "Kom igång" in c.get("/").text
        r = c.post("/import/excel", files={"fil": ("h.xlsx", _excel(), "application/octet-stream")}, follow_redirects=False)
        assert r.status_code == 303 and "6+rader" in r.headers["location"]
        assert "Kom igång" not in c.get("/").text
