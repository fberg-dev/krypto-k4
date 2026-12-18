from dataclasses import dataclass


@dataclass
class KedjeTx:
    """En transaktion så som den påverkar dina egna adresser (belopp i minsta enhet)."""
    asset: str
    txid: str
    tid: str          # ISO UTC
    antal_in: int     # mottaget till dig (netto) om transaktionen är inkommande
    antal_ut: int     # skickat till någon annan
    avgift: int       # nätverksavgift som du betalade
    forslag_typ: str  # Köp / Sälj / Egen överföring / Avgift
