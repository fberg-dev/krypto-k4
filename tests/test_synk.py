"""Hela synken med fejkade API-svar (mempool.space, Binance, Riksbanken)."""
import json

import httpx

from app.chains.btc import BtcKlient, adress
from app.config import Config
from app.db import DB
from app.prices import Priser
from app.sync import synka

ZPUB = "zpub6rFR7y4Q2AijBEqTUquhVz398htDFrtymD9xYYfG1m4wAcvPhXNfE3EfH1r1ADqtfSdVCToUG868RvUUkgDKf31mGDtKsAYz2oz2AGutZYs"
A0 = adress(ZPUB, 0, 0)
C0 = adress(ZPUB, 1, 0)
IN_TX = {"txid": "in1", "fee": 300, "status": {"confirmed": True, "block_time": 1893500000},
         "vin": [{"prevout": {"scriptpubkey_address": "x", "value": 100000}}],
         "vout": [{"scriptpubkey_address": A0, "value": 90000}]}
UT_TX = {"txid": "ut1", "fee": 1000, "status": {"confirmed": True, "block_time": 1896000000},
         "vin": [{"prevout": {"scriptpubkey_address": A0, "value": 90000}}],
         "vout": [{"scriptpubkey_address": "y", "value": 50000}, {"scriptpubkey_address": C0, "value": 39000}]}


def handler(req: httpx.Request):
    u = str(req.url)
    if "mempool" in u:
        p = req.url.path.removeprefix("/api")
        anv = {A0: [UT_TX, IN_TX], C0: [UT_TX]}
        if p.endswith("/txs"):
            return httpx.Response(200, json=anv.get(p.split("/")[2], []))
        if "/txs/chain/" in p:
            return httpx.Response(200, json=[])
        adr = p.split("/")[2]
        n = len(anv.get(adr, []))
        return httpx.Response(200, json={"chain_stats": {"tx_count": n}, "mempool_stats": {"tx_count": 0}})
    if "binance" in u:
        return httpx.Response(200, json=[[0, "0", "0", "0", "60000.00"]])
    if "riksbank" in u:
        return httpx.Response(200, json=[{"date": "2026-01-20", "value": 11.0}])
    return httpx.Response(404)


def test_synk(tmp_path):
    http = httpx.Client(transport=httpx.MockTransport(handler))
    db = DB(tmp_path / "k.db")
    cfg = Config(btc_xpubs=[ZPUB], btc_gap_limit=3, synk_intervall_minuter=0, btc_api="https://mempool.space/api")
    res = synka(db, cfg, btc=BtcKlient(cfg.btc_api, http, paus=0), priser=Priser(db, http))
    assert res["nya"] == 2 and not res["fel"]
    rader = {r["txid"]: r for r in db.all("BTC")}
    assert rader["in1"]["typ"] == "Köp" and rader["in1"]["antal_in"] == 90000
    assert rader["ut1"]["typ"] == "Sälj" and rader["ut1"]["antal_ut"] == 50000 and rader["ut1"]["avgift"] == 1000
    # förslag: 0.0005 BTC * 60000 EUR * 11 = 330 kr
    assert rader["ut1"]["sek_forslag"] == 330.0
    # andra synken lägger inte till dubbletter och rör inte dina ändringar
    db.update("BTC:ut1", sek_belopp=333.0, status="klar")
    assert synka(db, cfg, btc=BtcKlient(cfg.btc_api, http, paus=0), priser=Priser(db, http))["nya"] == 0
    assert db.get("BTC:ut1")["sek_belopp"] == 333.0


def test_429_vantar_och_forsoker_igen(monkeypatch):
    import app.chains.btc as b
    sov = []
    monkeypatch.setattr(b.time, "sleep", lambda s: sov.append(s))
    svar = iter([httpx.Response(429, headers={"Retry-After": "3"}),
                 httpx.Response(200, json={"chain_stats": {"tx_count": 2}, "mempool_stats": {"tx_count": 0}})])
    http = httpx.Client(transport=httpx.MockTransport(lambda req: next(svar)))
    assert BtcKlient("https://mempool.space/api", http, paus=0).antal_tx("x") == 2
    assert 10 in sov


def test_cache_minskar_fragor():
    anrop = []

    def raknande(req):
        anrop.append(str(req.url))
        return handler(req)

    http = httpx.Client(transport=httpx.MockTransport(raknande))
    cache = {}
    k = BtcKlient("https://mempool.space/api", http, cache=cache, paus=0)
    forsta = k.hamta([ZPUB], [], "p2wpkh", 3)
    n1 = len(anrop)
    anrop.clear()
    andra = BtcKlient("https://mempool.space/api", http, cache=cache, paus=0).hamta([ZPUB], [], "p2wpkh", 3)
    assert len(forsta) == 2 and andra == []           # inget nytt andra gången
    assert len(anrop) < n1                             # och färre frågor
    assert not any("/txs" in u for u in anrop)         # inga transaktionslistor hämtas i onödan
