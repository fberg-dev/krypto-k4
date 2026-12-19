"""Webbgränssnitt för krypto-k4."""
from __future__ import annotations

import logging
import secrets
import threading
import uuid
from contextlib import asynccontextmanager
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import config as cfgmod
from . import engine, excel, historik, importers, sync
from .db import DB, DECIMALER, TYPER, UNITS
from .teman import TEMAN

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("krypto-k4")

HERE = Path(__file__).parent
STATE: dict = {}
try:
    VERSION = (HERE.parent / "VERSION").read_text().strip()
except OSError:
    VERSION = "dev"


def hamta_state():
    if "db" not in STATE:
        cfg = cfgmod.load()
        db = DB(cfgmod.DATA_DIR / "krypto.db")
        sync.las_in_balans(db, cfg)
        try:
            historik.importera_mapp(db, cfgmod.DATA_DIR / "import", cfg.tidszon)
        except Exception:  # noqa: BLE001
            log.exception("Kunde inte läsa Excel i import-mappen")
        STATE.update(cfg=cfg, db=db)
    return STATE


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = hamta_state()
    if not s["cfg"].btc_xpubs and not s["cfg"].btc_adresser and not s["cfg"].sol_adresser:
        log.warning("Inga adresser i %s – bara manuella transaktioner fungerar.", cfgmod.CONFIG_PATH)
    sync.starta_bakgrund(s["db"], s["cfg"])
    yield


app = FastAPI(title="krypto-k4", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = Jinja2Templates(directory=HERE / "templates")
security = HTTPBasic(auto_error=False)


@app.middleware("http")
async def ingen_gammal_cache(request: Request, call_next):
    """Webbläsaren ska alltid hämta aktuell stilmall och sidor efter en uppdatering."""
    svar = await call_next(request)
    svar.headers["Cache-Control"] = "no-cache"
    return svar


def auth(cred: HTTPBasicCredentials | None = Depends(security)):
    cfg = hamta_state()["cfg"]
    if not cfg.auth_anvandare:
        return
    ok = cred is not None and secrets.compare_digest(cred.username, cfg.auth_anvandare) \
        and secrets.compare_digest(cred.password, cfg.auth_losenord or "")
    if not ok:
        raise HTTPException(401, "Inloggning krävs", headers={"WWW-Authenticate": "Basic"})


# ---------- formattering
def fmt_sek(v, dec: int = 2) -> str:
    if v is None:
        return "–"
    s = f"{float(v):,.{dec}f}".replace(",", " ").replace(".", ",")
    return s.replace("-", "−")


def fmt_antal(v, asset: str = "BTC") -> str:
    if v is None:
        return "–"
    return f"{Decimal(v):.{DECIMALER.get(asset, 8)}f}".replace(".", ",")


def fmt_tid(s: str) -> str:
    return engine.lokal_tid(s, hamta_state()["cfg"].tidszon).strftime("%Y-%m-%d %H:%M")


templates.env.filters.update(sek=fmt_sek, antal=fmt_antal, tid=fmt_tid)
templates.env.globals['TEMAN'] = TEMAN
templates.env.globals['VERSION'] = VERSION


def _dec(v: str | None) -> Decimal | None:
    if v is None or str(v).strip() == "":
        return None
    try:
        return Decimal(str(v).replace(" ", "").replace("\u00a0", "").replace(",", "."))
    except InvalidOperation:
        raise HTTPException(400, f"Ogiltigt tal: {v}")


def rader_per_asset():
    s = hamta_state()
    return {a: engine.berakna(s["db"].all(a), a, s["cfg"].tidszon) for a in s["cfg"].assets}


def ar_lista(rpa) -> list[int]:
    ar = {r.ar for rader in rpa.values() for r in rader}
    ar.add(datetime.now(ZoneInfo(hamta_state()["cfg"].tidszon)).year)
    return sorted(ar, reverse=True)


# ---------- sidor
@app.get("/", response_class=HTMLResponse, dependencies=[Depends(auth)])
def oversikt(request: Request):
    s = hamta_state()
    rpa = rader_per_asset()
    innehav = []
    for a, rader in rpa.items():
        sista = rader[-1] if rader else None
        innehav.append({"asset": a, "antal": sista.innehav if sista else 0, "omk": sista.omk_total if sista else 0,
                        "snitt": sista.snitt if sista else 0, "nya": s["db"].count_nya(a),
                        "varningar": sum(len(r.varningar) for r in rader)})
    ar = datetime.now(ZoneInfo(s["cfg"].tidszon)).year
    return templates.TemplateResponse(request, "index.html", {
        "innehav": innehav, "k4": engine.k4(rpa, ar), "ar": ar,
        "senaste": s["db"].get_meta("senaste_synk"), "fel": s["db"].get_meta("senaste_synk_fel"),
        "cfg": s["cfg"], "excel_till": s["db"].get_meta("excel_till"), "har_data": bool(s["db"].all()),
    })


@app.post("/synka", dependencies=[Depends(auth)])
def synka_nu():
    s = hamta_state()
    threading.Thread(target=sync.synka, args=(s["db"], s["cfg"]), daemon=True).start()
    return RedirectResponse("/?synkar=1", status_code=303)


@app.get("/transaktioner/{asset}", response_class=HTMLResponse, dependencies=[Depends(auth)])
def transaktioner(request: Request, asset: str, bara_nya: int = 0):
    asset = asset.upper()
    if asset not in UNITS:
        raise HTTPException(404)
    s = hamta_state()
    rader = engine.berakna(s["db"].all(asset), asset, s["cfg"].tidszon)
    visas = [r for r in rader if r.tx["status"] == "ny"] if bara_nya else rader
    return templates.TemplateResponse(request, "transaktioner.html", {
        "asset": asset, "rader": list(reversed(visas)), "typer": TYPER, "bara_nya": bara_nya,
        "assets": s["cfg"].assets, "nya": s["db"].count_nya(asset),
    })


@app.post("/tx/{tx_id:path}/spara", dependencies=[Depends(auth)])
def spara_tx(tx_id: str, typ: str = Form(...), sek_belopp: str = Form(""), notering: str = Form(""),
             anvand_forslag: str = Form("")):
    s = hamta_state()
    t = s["db"].get(tx_id)
    if not t:
        raise HTTPException(404)
    if typ not in TYPER:
        raise HTTPException(400, "Okänd typ")
    belopp = _dec(sek_belopp)
    if belopp is None and anvand_forslag and t["sek_forslag"] is not None:
        belopp = Decimal(str(t["sek_forslag"]))
    s["db"].update(tx_id, typ=typ, sek_belopp=float(belopp) if belopp is not None else None,
                   notering=notering.strip() or None, status="klar")
    return RedirectResponse(f"/transaktioner/{t['asset']}#{tx_id}", status_code=303)


@app.post("/tx/{tx_id:path}/oppna", dependencies=[Depends(auth)])
def oppna_tx(tx_id: str):
    s = hamta_state()
    t = s["db"].get(tx_id)
    if not t:
        raise HTTPException(404)
    s["db"].update(tx_id, status="ny")
    return RedirectResponse(f"/transaktioner/{t['asset']}#{tx_id}", status_code=303)


@app.post("/tx/{tx_id:path}/radera", dependencies=[Depends(auth)])
def radera_tx(tx_id: str):
    s = hamta_state()
    t = s["db"].get(tx_id)
    if not t:
        raise HTTPException(404)
    if t["kalla"] != "manuell":
        raise HTTPException(400, "Bara manuella transaktioner kan raderas. Välj typen Ignorera i stället.")
    s["db"].delete(tx_id)
    return RedirectResponse(f"/transaktioner/{t['asset']}", status_code=303)


@app.post("/tx/ny", dependencies=[Depends(auth)])
def ny_tx(asset: str = Form(...), tid: str = Form(...), typ: str = Form(...), antal: str = Form(""),
          avgift: str = Form(""), sek_belopp: str = Form(""), beskrivning: str = Form(""), notering: str = Form("")):
    s = hamta_state()
    asset = asset.upper()
    if asset not in UNITS or typ not in TYPER:
        raise HTTPException(400)
    u = UNITS[asset]
    a = _dec(antal) or Decimal(0)
    f = _dec(avgift) or Decimal(0)
    lokal = datetime.fromisoformat(tid).replace(tzinfo=ZoneInfo(s["cfg"].tidszon))
    utc = lokal.astimezone(ZoneInfo("UTC")).isoformat().replace("+00:00", "Z")
    inkop = typ in ("Köp", "Mottaget", "Ingående balans")
    belopp = _dec(sek_belopp)
    s["db"].insert(id=f"manuell:{uuid.uuid4()}", asset=asset, kalla="manuell", txid=None, tid=utc, typ=typ,
                   antal_in=int(a * u) if inkop else 0, antal_ut=0 if inkop else int(a * u), avgift=int(f * u),
                   sek_belopp=float(belopp) if belopp is not None else None, sek_forslag=None, status="klar",
                   beskrivning=beskrivning.strip() or "Manuell", notering=notering.strip() or None)
    return RedirectResponse(f"/transaktioner/{asset}", status_code=303)


@app.get("/k4", response_class=HTMLResponse, dependencies=[Depends(auth)])
def k4_sida(request: Request, ar: int | None = None):
    s = hamta_state()
    rpa = rader_per_asset()
    ar = ar or datetime.now(ZoneInfo(s["cfg"].tidszon)).year
    nya = sum(1 for rader in rpa.values() for r in rader if r.ar == ar and r.tx["status"] == "ny")
    return templates.TemplateResponse(request, "k4.html", {"k4": engine.k4(rpa, ar), "ar": ar, "ar_lista": ar_lista(rpa),
                                                           "ogranskade": nya})


@app.get("/export.xlsx", dependencies=[Depends(auth)])
def export(ar: int | None = None):
    s = hamta_state()
    ar = ar or datetime.now(ZoneInfo(s["cfg"].tidszon)).year
    data = excel.bygg(s["db"], s["cfg"].assets, ar, s["cfg"].tidszon)
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="krypto-k4-{ar}.xlsx"'})


@app.get("/import", response_class=HTMLResponse, dependencies=[Depends(auth)])
def import_sida(request: Request, meddelande: str = ""):
    db = hamta_state()["db"]
    return templates.TemplateResponse(request, "import.html", {"kop": db.kop(), "meddelande": meddelande,
                                                               "excel_till": db.get_meta("excel_till")})


@app.post("/import/excel", dependencies=[Depends(auth)])
async def import_excel(fil: UploadFile = File(...)):
    s = hamta_state()
    try:
        res = historik.importera_excel(s["db"], await fil.read(), s["cfg"].tidszon)
    except Exception as e:  # noqa: BLE001
        return RedirectResponse(f"/import?meddelande=Fel:+{str(e)[:200]}", status_code=303)
    c = s["cfg"]
    sync.skriv_excel(s["db"], c)
    if c.btc_xpubs or c.btc_adresser or c.sol_adresser:
        threading.Thread(target=sync.synka, args=(s["db"], c), daemon=True).start()
    return RedirectResponse(f"/import?meddelande=Excel:+{res['rader']}+rader+till+och+med+{res['till']},"
                            f"+{res['kopplade']}+kopplade+till+kedjan", status_code=303)


@app.post("/import", dependencies=[Depends(auth)])
async def import_csv(fil: UploadFile = File(...)):
    s = hamta_state()
    text = (await fil.read()).decode("utf-8-sig", errors="replace")
    kalla, kop = importers.tolka_csv(text)
    if kalla == "okänd":
        return RedirectResponse("/import?meddelande=Okänt+CSV-format+(stöds:+MoonPay,+Ramp)", status_code=303)
    nya = sum(s["db"].insert_kop(**k) for k in kop)
    matchade = importers.matcha(s["db"])
    return RedirectResponse(f"/import?meddelande={kalla}:+{nya}+nya+köp,+{matchade}+kopplade+till+transaktioner",
                            status_code=303)


@app.get("/halsa")
def halsa():
    s = hamta_state()
    return {"ok": True, "senaste_synk": s["db"].get_meta("senaste_synk")}
