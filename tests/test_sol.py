from app.chains.sol import tolka_tx

MIN = "MinAdress111"


def _tx(keys, pre, post, fee=5000, err=None):
    return {"blockTime": 1900000000, "transaction": {"message": {"accountKeys": [{"pubkey": k} for k in keys]}},
            "meta": {"preBalances": pre, "postBalances": post, "fee": fee, "err": err}}


def test_mottaget():
    k = tolka_tx("sig", _tx(["Avsandare", MIN], [5_000_000, 0], [3_000_000, 2_000_000]), {MIN})
    assert (k.antal_in, k.antal_ut, k.avgift, k.forslag_typ) == (2_000_000, 0, 0, "Köp")


def test_skickat_och_avgift():
    k = tolka_tx("sig", _tx([MIN, "Mottagare"], [10_000_000, 0], [8_995_000, 1_000_000]), {MIN})
    assert (k.antal_in, k.antal_ut, k.avgift, k.forslag_typ) == (0, 1_000_000, 5000, "Sälj")


def test_misslyckad_tx_bara_avgift():
    k = tolka_tx("sig", _tx([MIN, "X"], [10_000, 0], [5_000, 0], err={"x": 1}), {MIN})
    assert (k.antal_ut, k.avgift, k.forslag_typ) == (0, 5000, "Avgift")
