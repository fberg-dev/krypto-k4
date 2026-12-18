"""Exporterar till samma Excel-upplägg som "Krypto genomsnittsmetoden BTC + SOL.xlsx".

Indata blir blå celler, allt annat är formler – så Excel räknar själv och du kan fortsätta i Excel.
"""
from __future__ import annotations

import io
from decimal import Decimal

from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation

from .db import UNITS
from .engine import lokal_tid

A = lambda **k: Font(name="Arial", **k)  # noqa: E731
BLA, FET, NORM, GRON = A(color="0000FF"), A(bold=True), A(), A(color="008000")
GUL = PatternFill("solid", fgColor="FFFF00")
HUVUD = PatternFill("solid", fgColor="D9E1F2")
GRA = PatternFill("solid", fgColor="F2F2F2")
JUST = PatternFill("solid", fgColor="FFF2CC")
TOMMA = 60
NAMN = {"BTC": "Bitcoin (BTC)", "SOL": "Solana (SOL)"}


def _rad_till_excel(r: dict, tz: str):
    """Översätter en transaktion till Excel-bladets kolumner (typ, E, F, G, H, I)."""
    u = Decimal(UNITS[r["asset"]])
    a_in, a_ut, fee = (Decimal(r[k] or 0) / u for k in ("antal_in", "antal_ut", "avgift"))
    sek = r["sek_belopp"] if r["sek_belopp"] is not None else r["sek_forslag"]
    typ = r["typ"]
    if typ == "Ignorera" or (typ == "Egen överföring" and fee == 0):
        return None
    if typ in ("Köp", "Ingående balans"):
        return "Köp", float(a_in), sek or 0, None, None, None
    if typ == "Mottaget":
        return "Mottaget", float(a_in), sek or 0, None, None, None
    if typ == "Sälj":
        return "Sälj", None, None, float(a_ut), float(fee), sek or 0
    if typ in ("Avgift", "Egen överföring"):
        return "Avgift", None, None, None, float(fee if fee > 0 else a_ut), sek or 0
    if typ == "Justering":
        return "Justering", None, None, float(a_ut), float(fee), None
    return None


def _kedja(wb, asset: str, rows, tz: str):
    ws = wb.create_sheet(asset)
    ws["A1"] = f"{asset} – genomsnittsmetoden (export från krypto-k4)"
    ws["A1"].font = A(bold=True, size=14)
    ws["A2"] = "Blå kolumner = indata. Allt annat är formler. Nya rader skrivs på första tomma raden i datumordning."
    ws["A2"].font = A(italic=True, size=9)
    hdr = ["Datum", "År", "Typ", "Beskrivning", f"Köpt/mottaget {asset}", "Köpbelopp SEK (inkl. avgifter)",
           f"Sålt/skickat {asset}", f"Nätverksavgift {asset}", "Försäljningspris SEK", f"Avyttrat {asset} totalt",
           f"Innehav {asset} efter", "Omkostnadsbelopp totalt efter", "Omkostnadsbelopp för avyttrat",
           "Vinst/förlust SEK", f"Snitt omk./{asset} efter", "Källa / notering"]
    R = 4
    for i, h in enumerate(hdr, 1):
        c = ws.cell(R, i, h)
        c.font, c.fill = FET, HUVUD
        c.alignment = Alignment(wrap_text=True, vertical="top")
    dv = DataValidation(type="list", formula1='"Köp,Sälj,Avgift,Mottaget,Justering"', allow_blank=True)
    ws.add_data_validation(dv)
    data = [(r, x) for r in rows if (x := _rad_till_excel(dict(r), tz))]
    first = R + 1
    last = first + len(data) + TOMMA - 1
    for n in range(len(data) + TOMMA):
        r = first + n
        if n < len(data):
            tx, (typ, e, f, g, h, i) = data[n]
            ws[f"A{r}"] = lokal_tid(tx["tid"], tz).replace(tzinfo=None)
            ws[f"C{r}"], ws[f"D{r}"] = typ, tx["beskrivning"] or ""
            for col, v in zip("EFGHI", (e, f, g, h, i)):
                ws[f"{col}{r}"] = v
            ws[f"P{r}"] = " · ".join(x for x in (tx["notering"], tx["txid"]) if x)
            if tx["sek_belopp"] is None and tx["sek_forslag"] is not None:
                ws[f"{'F' if typ in ('Köp', 'Mottaget') else 'I'}{r}"].comment = Comment(
                    "Automatiskt marknadsvärde (Binance + Riksbanken). Byt gärna mot värdet plånboken visade.", "krypto-k4")
            fill = GRA if typ in ("Sälj", "Avgift") else JUST if typ == "Justering" else None
            if fill:
                for col in "ABCDEFGHIJKLMNO":
                    ws[f"{col}{r}"].fill = fill
        for col in "ACDEFGHI":
            ws[f"{col}{r}"].font = BLA
        ws[f"P{r}"].font = A(size=9, color="595959")
        dv.add(f"C{r}")
        P = lambda c: f"N(INDEX({c}:{c},ROW()-1))"  # noqa: E731
        ws[f"B{r}"] = f'=IF(A{r}="","",IF(ISNUMBER(A{r}),YEAR(A{r}),VALUE(LEFT(A{r},4))))'
        ws[f"J{r}"] = f"=N(G{r})+N(H{r})"
        ws[f"M{r}"] = f"=IF(J{r}>0,{P('L')}/{P('K')}*J{r},0)"
        ws[f"K{r}"] = f"={P('K')}+N(E{r})-J{r}"
        ws[f"L{r}"] = f"={P('L')}+N(F{r})-M{r}"
        ws[f"N{r}"] = f'=IF(AND(J{r}>0,C{r}<>"Justering"),N(I{r})-M{r},"")'
        ws[f"O{r}"] = f"=IF(K{r}>0,L{r}/K{r},0)"
        for col in "BJKLMNO":
            ws[f"{col}{r}"].font = NORM
        ws[f"A{r}"].number_format = "yyyy-mm-dd hh:mm"
        for col in "EGHJK":
            ws[f"{col}{r}"].number_format = "0.000000000" if asset == "SOL" else "0.00000000"
        for col in "FILMN":
            ws[f"{col}{r}"].number_format = '#,##0.00;-#,##0.00;"-"'
        ws[f"O{r}"].number_format = "#,##0"
    c = last + 2
    ws[f"D{c}"], ws[f"K{c}"] = f"Kontroll: {asset} kvar enligt uträkningen", f"=K{last}"
    ws[f"D{c + 1}"] = "Saldo i plånboken (fyll i)"
    ws[f"K{c + 1}"].font, ws[f"K{c + 1}"].fill = BLA, GUL
    ws[f"D{c + 2}"], ws[f"K{c + 2}"] = "Skillnad (ska vara ≈ 0)", f'=IF(K{c + 1}="","",K{c + 1}-K{c})'
    for k in (c, c + 1, c + 2):
        ws[f"K{k}"].number_format = "0.000000000"
        ws[f"D{k}"].font = FET
    for k, v in dict(A=16, B=6, C=11, D=30, E=13, F=14, G=13, H=12, I=13, J=12, K=12, L=14, M=14, N=13, O=12, P=46).items():
        ws.column_dimensions[k].width = v
    ws.row_dimensions[R].height = 45
    ws.freeze_panes = f"E{first}"
    return first, last


def bygg(db, assets: list[str], ar: int, tz: str = "Europe/Stockholm") -> bytes:
    wb = Workbook()
    wb.remove(wb.active)
    omraden = {a: _kedja(wb, a, db.all(a), tz) for a in assets}
    k4 = wb.create_sheet("K4", 0)
    k4["A1"] = "Bilaga K4 avsnitt D – kryptovalutor"
    k4["A1"].font = A(bold=True, size=14)
    k4["A3"], k4["B3"] = "Inkomstår:", ar
    k4["A3"].font, k4["B3"].font, k4["B3"].fill = FET, BLA, GUL
    k4["A4"] = "Vinster och förluster var för sig per valuta. Hela kronor. Justeringsrader räknas inte."
    k4["A4"].font = A(italic=True, size=9)
    for i, t in enumerate(["Beteckning", "Avser", "Antal", "Försäljningspris", "Omkostnadsbelopp", "Vinst", "Förlust"], 1):
        x = k4.cell(6, i, t)
        x.font, x.fill = FET, HUVUD
    r = 7
    for a in assets:
        f, l = omraden[a]
        rng = lambda c: f"{a}!${c}${f}:${c}${l}"  # noqa: E731
        for lbl, cond in (("affärer med vinst", '">0"'), ("affärer med förlust", '"<0"')):
            base = f'{rng("B")},$B$3,{rng("N")},{cond}'
            k4[f"A{r}"], k4[f"B{r}"] = NAMN.get(a, a), lbl
            k4[f"C{r}"] = f"=SUMIFS({rng('J')},{base})"
            k4[f"D{r}"] = f"=ROUND(SUMIFS({rng('I')},{base}),0)"
            k4[f"E{r}"] = f"=ROUND(SUMIFS({rng('M')},{base}),0)"
            k4[f"F{r}"] = f"=IF(D{r}-E{r}>0,D{r}-E{r},0)"
            k4[f"G{r}"] = f"=IF(D{r}-E{r}<0,E{r}-D{r},0)"
            for col in "CDE":
                k4[f"{col}{r}"].font = GRON
            k4[f"C{r}"].number_format = "0.000000000"
            for col in "DEFG":
                k4[f"{col}{r}"].number_format = '#,##0;-#,##0;"-"'
            r += 1
    k4[f"A{r}"] = "Summa"
    k4[f"A{r}"].font = FET
    for col in "DEFG":
        k4[f"{col}{r}"] = f"=SUM({col}7:{col}{r - 1})"
        k4[f"{col}{r}"].font = FET
        k4[f"{col}{r}"].number_format = '#,##0;-#,##0;"-"'
    k4[f"A{r + 2}"], k4[f"G{r + 2}"] = "Skattepliktig vinst (100 %)", f"=F{r}"
    k4[f"A{r + 3}"], k4[f"G{r + 3}"] = "Avdragsgill förlust (70 %)", f"=ROUND(G{r}*0.7,0)"
    k4[f"A{r + 4}"], k4[f"G{r + 4}"] = "Ungefärlig skatteeffekt (30 %)", f"=ROUND((G{r + 2}-G{r + 3})*0.3,0)"
    for k in (2, 3, 4):
        k4[f"A{r + k}"].font = FET
        k4[f"G{r + k}"].number_format = '#,##0;-#,##0;"-"'
    for k, v in dict(A=28, B=22, C=14, D=17, E=18, F=10, G=10).items():
        k4.column_dimensions[k].width = v
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
