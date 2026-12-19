from app.chains.btc import adress, tolka_tx

# BIP84-testvektor (officiell)
ZPUB = "zpub6rFR7y4Q2AijBEqTUquhVz398htDFrtymD9xYYfG1m4wAcvPhXNfE3EfH1r1ADqtfSdVCToUG868RvUUkgDKf31mGDtKsAYz2oz2AGutZYs"


def test_bip84_adresser():
    assert adress(ZPUB, 0, 0) == "bc1qcr8te4kr609gcawutmrza0j4xv80jy8z306fyu"
    assert adress(ZPUB, 1, 0) == "bc1q8c6fshw2dlwun7ekn9qwf37cu2rn755upcp6el"


def test_bip86_taproot():
    xp = "xpub6BgBgsespWvERF3LHQu6CnqdvfEvtMcQjYrcRzx53QJjSxarj2afYWcLteoGVky7D3UKDP9QyrLprQ3VCECoY49yfdDEHGCtMMj92pReUsQ"
    assert adress(xp, 0, 0, "p2tr") == "bc1p5cyxnuxmeuwuvkwfem96lqzszd02n6xdcjrs20cac6yqjjwudpxqkedrcr"


def _tx(vin, vout, fee=0, confirmed=True):
    return {"txid": "abc", "fee": fee, "status": {"confirmed": confirmed, "block_time": 1900000000},
            "vin": [{"prevout": {"scriptpubkey_address": a, "value": v}} for a, v in vin],
            "vout": [{"scriptpubkey_address": a, "value": v} for a, v in vout]}


EGNA = {"mina1", "mina2"}


def test_inkommande():
    k = tolka_tx(_tx([("annan", 50000)], [("mina1", 40000), ("annan", 9000)], fee=1000), EGNA)
    assert (k.antal_in, k.antal_ut, k.avgift, k.forslag_typ) == (40000, 0, 0, "Köp")


def test_utgaende_med_vaxel():
    k = tolka_tx(_tx([("mina1", 300000)], [("annan", 200000), ("mina2", 99000)], fee=1000), EGNA)
    assert (k.antal_in, k.antal_ut, k.avgift, k.forslag_typ) == (0, 200000, 1000, "Sälj")


def test_egen_overforing():
    k = tolka_tx(_tx([("mina1", 10000)], [("mina2", 9000)], fee=1000), EGNA)
    assert k.forslag_typ == "Egen överföring" and k.avgift == 1000 and k.antal_ut == 0


def test_obekraftad_och_ovidkommande():
    assert tolka_tx(_tx([("annan", 1)], [("mina1", 1)], confirmed=False), EGNA) is None
    assert tolka_tx(_tx([("annan", 1)], [("annan2", 1)]), EGNA) is None
