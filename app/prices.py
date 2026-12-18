"""Marknadsvärde i SEK vid en viss tidpunkt.

1. Pris i EUR per minut från Binance (BTCEUR / SOLEUR), ingen nyckel behövs.
2. EUR→SEK från Riksbankens öppna API (SEKEURPMI, senaste bankdag ≤ datum).
Reserv: CoinGecko (dagspris i SEK), med valfri API-nyckel.

Värdet är ett förslag – du kan alltid skriva in värdet som plånboken visade.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import httpx

log = logging.getLogger(__name__)

BINANCE = {"BTC": "BTCEUR", "SOL": "SOLEUR"}
COINGECKO = {"BTC": "bitcoin", "SOL": "solana"}


class Priser:
    def __init__(self, db=None, http: httpx.Client | None = None, coingecko_nyckel: str | None = None):
        self.db = db
        self.http = http or httpx.Client(timeout=20)
        self.cg = coingecko_nyckel

    def _cache(self, k: str, fn):
        if self.db is not None:
            v = self.db.get_meta(k)
            if v is not None:
                return Decimal(v)
        v = fn()
        if v is not None and self.db is not None:
            self.db.set_meta(k, v)
        return v

    def eur_pris(self, asset: str, tid: datetime) -> Decimal | None:
        ms = int(tid.timestamp() * 1000)
        for intervall in ("1m", "1h", "1d"):
            r = self.http.get("https://api.binance.com/api/v3/klines",
                              params={"symbol": BINANCE[asset], "interval": intervall, "startTime": ms - 60_000, "limit": 1})
            r.raise_for_status()
            d = r.json()
            if d:
                return Decimal(d[0][4])
        return None

    def eursek(self, dag: date) -> Decimal | None:
        def hamta():
            fran = (dag - timedelta(days=10)).isoformat()
            r = self.http.get(f"https://api.riksbank.se/swea/v1/Observations/SEKEURPMI/{fran}/{dag.isoformat()}")
            r.raise_for_status()
            obs = [o for o in r.json() if o.get("value") is not None]
            return Decimal(str(obs[-1]["value"])) if obs else None
        return self._cache(f"eursek:{dag.isoformat()}", hamta)

    def coingecko_sek(self, asset: str, dag: date) -> Decimal | None:
        headers = {"x-cg-demo-api-key": self.cg} if self.cg else {}
        r = self.http.get(f"https://api.coingecko.com/api/v3/coins/{COINGECKO[asset]}/history",
                          params={"date": dag.strftime("%d-%m-%Y"), "localization": "false"}, headers=headers)
        r.raise_for_status()
        v = (((r.json().get("market_data") or {}).get("current_price")) or {}).get("sek")
        return Decimal(str(v)) if v is not None else None

    def sek_pris(self, asset: str, tid_iso: str) -> Decimal | None:
        """SEK per hel BTC/SOL vid tidpunkten."""
        tid = datetime.fromisoformat(tid_iso.replace("Z", "+00:00")).astimezone(timezone.utc)

        def hamta():
            try:
                eur = self.eur_pris(asset, tid)
                kurs = self.eursek(tid.date())
                if eur is not None and kurs is not None:
                    return (eur * kurs).quantize(Decimal("0.01"))
            except Exception as e:  # noqa: BLE001
                log.warning("Binance/Riksbanken misslyckades för %s %s: %s", asset, tid_iso, e)
            try:
                return self.coingecko_sek(asset, tid.date())
            except Exception as e:  # noqa: BLE001
                log.warning("CoinGecko misslyckades för %s %s: %s", asset, tid_iso, e)
            return None
        return self._cache(f"pris:{asset}:{tid.replace(second=0).isoformat()}", hamta)
