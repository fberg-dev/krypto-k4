# krypto-k4

En liten Docker-container för Unraid som följer dina BTC- och SOL-adresser, räknar fram
**genomsnittsmetoden** och tar fram beloppen till **bilaga K4 avsnitt D**. Räkningen är samma
som i Excel-filen *Krypto genomsnittsmetoden BTC + SOL.xlsx*.

- **Läser bara.** Den behöver bara din publika nyckel (xpub/zpub) eller dina adresser, aldrig din
  seed phrase eller dina privata nycklar.
- **Hittar nya transaktioner automatiskt** (var tionde minut som standard). Du får en gul rad att
  märka upp, och gärna en notis i mobilen via ntfy.
- **Föreslår marknadsvärdet i SEK** vid tidpunkten: pris i EUR från Binance och kurs EUR→SEK från
  Riksbanken. Du kan alltid skriva in värdet som plånboken visade i stället.
- **Hämtar köpbelopp från MoonPay och Ramp.** Ladda upp deras CSV-fil, så kopplas beloppet
  (inklusive alla avgifter) till rätt insättning.
- **Exporterar till Excel** i samma upplägg som tidigare, med formler, så att du kan fortsätta där.

> Uträkningen följer genomsnittsmetoden som Skatteverket beskriver. Kontrollera alltid beloppen
> innan du deklarerar – programmet ersätter inte en skatterådgivare.

## Installera på Unraid

Den installeras som vilken container som helst. Inga config-filer behövs.

1. **Lägg mallen på Unraid (en gång):** kopiera `unraid/krypto-k4.xml` till
   `\\<unraid>\flash\config\plugins\dockerMan\templates-user\my-krypto-k4.xml`.
2. **Docker → Add Container → Template: krypto-k4.** Fyll i fälten:
   - *BTC xpub/zpub* (eller *BTC-adresser*) och *SOL-adresser*.
   - Valfritt: *Webb-användare/lösenord* och *Notis (ntfy)*.

   Tryck **Apply**.
3. **Öppna WebUI** och ladda upp din Excel-fil (*Krypto genomsnittsmetoden BTC + SOL.xlsx*) i rutan
   "Kom igång". Hela historiken läses in och kopplas till kedjan. Klart.

Vill du ändra något senare: Docker → krypto-k4 → **Edit**.

> Imagen hämtas från `ghcr.io/fberg-dev/krypto-k4`. Är paketet privat måste Unraid logga in en gång
> (`docker login ghcr.io`). Görs paketet publikt (GitHub → fberg-dev → Packages → krypto-k4 →
> Package settings → Change visibility) behövs ingen inloggning. Imagen innehåller bara kod, inga
> av dina uppgifter.

### Hur Excel-historiken kopplas ihop med kedjan

- En transaktion på kedjan med samma antal (och samma avgift vid försäljning), högst tre dagar
  ifrån en Excel-rad, **kopplas till Excel-raden**. Dina belopp i kronor behålls och
  transaktions-id:t sparas. Ingenting läggs till två gånger.
- Inkommande transaktioner före Excel-filens sista datum som inte matchar något är flyttar från dina
  egna plånböcker. De märks automatiskt som *Egen överföring* och påverkar inte uträkningen.
- Bara transaktioner som kommer **efter** historiken blir gula och behöver märkas upp.
- Laddar du upp en ny version av Excel-filen ersätts den förra importen, och kopplingarna görs om.

Avancerat: allt kan också sättas i `/config/config.yml` (se `config.example.yml`), till exempel
`startdatum` och `ingaende_balans` om du saknar Excel-historik. Fälten i Unraid-mallen går före config.yml.

### Var hittar jag min xpub i Exodus?

Leta efter något i stil med *Bitcoin → … → View public key / xpub* (namnet skiljer mellan
versioner). Om det inte finns kan du i stället lista adresserna under `btc.adresser`. Ta med
**alla** adresser Exodus använt, även växeladresser, annars ser utgående belopp för stora ut.

## Så märker du upp en transaktion

Nya transaktioner blir gula. Välj typ, kontrollera beloppet och tryck **Spara**.

| Typ | Används för | SEK-fältet |
|---|---|---|
| Köp | Köpt krypto (MoonPay, Ramp, börs) | Vad du betalade, inklusive alla avgifter |
| Mottaget | Fått utan att köpa (bonus, gåva) | Omkostnadsbelopp, oftast 0 |
| Sälj | Sålt, betalat för något, skickat till någon annan, betalat med Exodus-kortet | Värdet i SEK vid tillfället |
| Egen överföring | Flytt mellan **dina egna** plånböcker | Värdet av nätverksavgiften |
| Avgift | Bara en avgift har dragits | Avgiftens värde |
| Justering | Rättar antalet utan att räknas i K4 | – |
| Ingående balans | Startläget (bara om du inte har Excel-historik) | Omkostnadsbelopp |
| Ignorera | Räknas inte alls (t.ex. skräp-insättningar) | – |

**Regler** (samma som i Excel): vid en försäljning avyttras skickat belopp **plus** nätverksavgiften,
och försäljningspriset är värdet av det som skickades. Avgiften blir på så sätt en
försäljningskostnad.

## K4

Under **K4** väljer du inkomstår. Där finns vinster och förluster per valuta (hela kronor), varje
affär för sig, 70 % av förlusten och en ungefärlig skatteeffekt. Knappen **Ladda ner Excel** ger
en fil med formler, så att Excel räknar själv.

## Säkerhet

- I repot och i imagen finns bara kod. Dina adresser ligger i containerns inställningar på Unraid,
  och databasen och Excel-filen bara i `/mnt/user/appdata/krypto-k4`. `.gitignore` stoppar
  `config.yml`, databaser, CSV- och Excel-filer.
- Din xpub kan inte flytta pengar, men den avslöjar hela din BTC-historik. Behandla den som privat.
- Ska webbsidan nås utifrån (t.ex. via Cloudflare Tunnel): fyll i Webb-användare och Webb-lösenord, och gärna
  Cloudflare Access framför.
- Adresserna frågas mot mempool.space och Solanas publika RPC. Vill du inte att de ska veta vilka
  adresser du följer kan du peka `btc.api` mot en egen mempool-nod.

## Begränsningar

- Följer bara BTC och SOL (inte SPL-tokens på Solana).
- Kedjan kan inte veta *varför* något skickades. Därför märker du upp varje utgående transaktion.
- Hur köp med Exodus-kortet syns på kedjan är inte testat än. Kontrollera första kortköpet.

## Utveckling

```bash
pip install -r requirements-dev.txt
pytest -q
DATA_DIR=./data uvicorn app.main:app --reload --port 8080
```

Testerna använder bara påhittade belopp, plus den officiella BIP84-testvektorn för adresser.

## Ny version

Ändra numret i `VERSION` och lägg release-texten i `release-notes/<version>.md`. När det pushas till `main` skapar GitHub automatiskt tagg, release och imagen `ghcr.io/fberg-dev/krypto-k4:<version>`.

## Licens

MIT – se [LICENSE](LICENSE).
