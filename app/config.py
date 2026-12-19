"""Läser config.yml. Allt personligt (xpub, adresser) finns bara där – aldrig i repot."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path

import yaml

DATA_DIR = Path(os.environ.get("DATA_DIR", "/config"))
CONFIG_PATH = Path(os.environ.get("CONFIG_PATH", DATA_DIR / "config.yml"))


@dataclass
class IngaendeBalans:
    asset: str
    datum: date
    antal: Decimal
    omkostnadsbelopp: Decimal


@dataclass
class Config:
    tidszon: str = "Europe/Stockholm"
    synk_intervall_minuter: int = 10
    startdatum: date | None = None
    btc_xpubs: list[str] = field(default_factory=list)
    btc_adresser: list[str] = field(default_factory=list)
    btc_skripttyp: str | None = None
    btc_gap_limit: int = 20
    btc_api: str = "https://mempool.space/api"
    sol_adresser: list[str] = field(default_factory=list)
    sol_rpc: str = "https://api.mainnet-beta.solana.com"
    ingaende_balans: list[IngaendeBalans] = field(default_factory=list)
    auth_anvandare: str | None = None
    auth_losenord: str | None = None
    ntfy_url: str | None = None
    coingecko_api_nyckel: str | None = None

    @property
    def assets(self) -> list[str]:
        a = []
        return ["BTC", "SOL"]


def _datum(v) -> date | None:
    if v in (None, ""):
        return None
    if isinstance(v, date):
        return v
    return date.fromisoformat(str(v))


def _lista(v: str | None) -> list[str]:
    """Komma, semikolon, mellanslag eller radbrytning mellan flera nycklar/adresser."""
    import re
    return [x for x in re.split(r"[,;\s]+", v or "") if x]


def fran_miljo(cfg: Config) -> Config:
    """Inställningar från Unraid-mallen (miljövariabler) går före config.yml."""
    e = os.environ
    if _lista(e.get("BTC_XPUB")):
        cfg.btc_xpubs = _lista(e["BTC_XPUB"])
    if _lista(e.get("BTC_ADRESSER")):
        cfg.btc_adresser = _lista(e["BTC_ADRESSER"])
    if e.get("BTC_SKRIPTTYP"):
        cfg.btc_skripttyp = e["BTC_SKRIPTTYP"]
    if e.get("BTC_API"):
        cfg.btc_api = e["BTC_API"].rstrip("/")
    if _lista(e.get("SOL_ADRESSER")):
        cfg.sol_adresser = _lista(e["SOL_ADRESSER"])
    if e.get("SOL_RPC"):
        cfg.sol_rpc = e["SOL_RPC"]
    if e.get("SYNK_MINUTER", "").strip():
        cfg.synk_intervall_minuter = int(e["SYNK_MINUTER"])
    if e.get("WEB_ANVANDARE"):
        cfg.auth_anvandare = e["WEB_ANVANDARE"]
        cfg.auth_losenord = e.get("WEB_LOSENORD", "")
    if e.get("NTFY_URL"):
        cfg.ntfy_url = e["NTFY_URL"]
    if e.get("TZ"):
        cfg.tidszon = e["TZ"]
    return cfg


def load(path: Path | None = None) -> Config:
    path = path or CONFIG_PATH
    if not path.exists():
        return fran_miljo(Config())
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    btc = raw.get("btc") or {}
    sol = raw.get("sol") or {}
    auth = raw.get("auth") or {}
    ib = []
    for asset, v in (raw.get("ingaende_balans") or {}).items():
        if not v:
            continue
        ib.append(IngaendeBalans(
            asset=asset.upper(),
            datum=_datum(v["datum"]),
            antal=Decimal(str(v["antal"])),
            omkostnadsbelopp=Decimal(str(v["omkostnadsbelopp"])),
        ))
    return fran_miljo(Config(
        tidszon=raw.get("tidszon", "Europe/Stockholm"),
        synk_intervall_minuter=int(raw.get("synk_intervall_minuter", 10)),
        startdatum=_datum(raw.get("startdatum")),
        btc_xpubs=[x for x in (btc.get("xpubs") or []) if x],
        btc_adresser=[x for x in (btc.get("adresser") or []) if x],
        btc_skripttyp=btc.get("skripttyp"),
        btc_gap_limit=int(btc.get("gap_limit", 20)),
        btc_api=(btc.get("api") or "https://mempool.space/api").rstrip("/"),
        sol_adresser=[x for x in (sol.get("adresser") or []) if x],
        sol_rpc=sol.get("rpc") or "https://api.mainnet-beta.solana.com",
        ingaende_balans=ib,
        auth_anvandare=auth.get("anvandare") or None,
        auth_losenord=auth.get("losenord") or None,
        ntfy_url=raw.get("ntfy_url") or None,
        coingecko_api_nyckel=raw.get("coingecko_api_nyckel") or None,
    ))
