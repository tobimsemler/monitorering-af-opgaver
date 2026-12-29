# Opgavemonitorering

En monitor for offentlige Handyhand-opgaver til Bugtens Maler. Den afgiver
ikke bud og kontakter ikke kunder. Facebook-kilden er deaktiveret; DSY
indsamles ikke.

## Sådan virker den

En ekstern cron-job.org-tidsplan skal starte GitHub Actions hvert 15. minut
i tidszonen Europe/Copenhagen. Der er ingen indbygget GitHub-tidsplan. Koden
kontrollerer `08:00 <= lokal tid < 21:00` i Europe/Copenhagen, også ved
sommertid, før der hentes data og under browserens forespørgsler. Manuelle
kørsler bruger `dry-run` som standard. `live` følger samme regler for afsendelse
og `seen.json` som en automatisk kørsel; `test-email` sender kun en testbesked
og henter ingen opgaver. Automatisk e-mail er slået fra, indtil variablen
`EMAILS_ENABLED` udtrykkeligt sættes til `true`.

På Handyhand undersøger monitoren højst 90 kort (den henter flere via "Indlæs
flere opgaver", så opgaver fra natten kommer med) og åbner højst otte detaljer efter
filtrering på titelrelevans, sted og alder. Kun opgaver,
der udtrykkeligt er åbne, højst 24 timer gamle og matcher malerarbejde (også
sammensatte ord som "sprøjtemaling" og "maleropgave"), kvalificerer. Kun
udtrykkeligt store opgaver (fx "hele huset", "facade" og "totalrenovering")
fravælges; der er ingen fast grænse for kvadratmeter, så vurder selv omfanget.

Monitoren bruger Handyhands offentlige filter på 75 km fra Greve som et bredt
første søgefelt, ikke som bevis for en bestemt afstand. Hvis filteret ikke kan
anvendes, bruges Handyhands offentlige standardliste i stedet. I begge
tilfælde beregnes en omtrentlig **luftlinje mellem stedernes referencepunkter**;
det er ikke en adresseafstand eller køreafstand. Kendte byer inden for ca.
50 km og de angivne nordsjællandske byer accepteres. Nordsjælland er eksplicit
medtaget, også hvor et bypunkt ligger mere end 50 km væk; den brede angivelse
`Nordsjælland` accepteres uden et opdigtet kilometertal. Køge, Bjæverskov og
Ringsted indgår også. Afstanden og dens usikkerhed vises i e-mailen.

De statiske stednavne og referencepunkter findes i `config.json` og dækker
ikke alle lokaliteter: på Handyhand udelades ukendte eller uafklarede steder,
selv om de kan ligge i området. Byen bruges også når opgaven har postnummer; postnummeret
bruges ikke som præcis adresse. Punkterne bygger på
[GeoNames' postnummeroversigt for Region Sjælland](https://www.geonames.org/postal-codes/DK/20/region-sjaelland.html),
[Region Hovedstaden](https://www.geonames.org/postal-codes/DK/17/region-hovedstaden.html?page=3)
og [København](https://www.geonames.org/2618425/copenhagen.html)
© GeoNames, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
Der foretages ingen ekstern geokodning under kørslen. Handyhands
søgefilter, de første 90 kort og grænsen på otte detaljer kan også medføre
oversete opgaver; filterets egen afstandsberegning er ikke dokumenteret.

Facebook-koden er bevaret, men `facebook_enabled` er `false`, fordi GitHub-runneren
ikke kunne indlæse offentlige opslag. Når den er aktiveret, undersøges Facebook
uden login via gruppens offentlige side, med højst ti
topniveauopslag i den rækkefølge siden viser dem. Den rækkefølge er ikke
nødvendigvis kronologisk. Adgang, indlæsning og afkortet tekst kan begrænse
antallet og medføre oversete opslag; ingen loginmur omgås. Hvis Facebook ikke
kan læses, logges en advarsel, og Handyhand behandles stadig. Opslag med
genkendelige malerord og kendt alder inden for samme tidsgrænse vurderes;
delinger fravælges, hvor de kan identificeres. Et kendt sted mere end 50 km i
luftlinje fra Greve fravælges. Ukendt eller tvetydig lokation medtages og
markeres som ukendt; steder, der ikke findes i `config.json`, kan ikke
afstandsvurderes. I modsætning til Handyhand kræver Facebook-opslag ikke en
udtrykkelig status som åben, og store opgaver fravælges ikke. Mailen indeholder
det direkte opslaglink. Budget og bud medtages kun ved udtrykkelig angivelse;
kommentarer er ikke bud.

Opgaver med mere end tre bud er tilladt. Ukendt budantal forbliver ukendt;
kommentarer tælles ikke som bud. Scoren er 45 point for en
kvalificeret opgave eller opslag, plus 25 for alder under to timer, 25 for højst tre
udtrykkeligt angivne bud og 5 for et angivet, fortolkeligt budget. Budgettets
størrelse påvirker ikke berettigelsen eller scoren, og der er ingen beløbsgrænse.
Kun identitets- og normaliserede
indholdshashes for e-mails, der er sendt, gemmes i `seen.json`. Dry-run gemmer
ikke hashes og sender ikke e-mails. En eksplicit dry-run logger også opgave-ID
og egnethed for undersøgte detaljer, men aldrig titler eller beskrivelser.

## Opsætning og kontrol

1. Aktivér Actions og kør workflowet manuelt inden for tidsvinduet. Kontrollér
   optællinger og kildeadgang, før e-mail aktiveres. Et nulresultat kan skyldes
   de strenge filtre og validerer ikke i sig selv konkrete leads.
2. Aktivér [totrinsbekræftelse](https://myaccount.google.com/security) på
   Gmail-kontoen, og opret en [appadgangskode](https://myaccount.google.com/apppasswords).
   Gem den selv som repository secret `SMTP_PASSWORD` under Settings → Secrets
   and variables → Actions. Del den ikke i chat eller Git.
3. Opret også secrets `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_FROM` og
   `SMTP_TO`. For Gmail bruges `smtp.gmail.com`, `587` og Gmail-adressen for
   de sidste tre. Port 587 bruger STARTTLS; port 465 bruger SMTP_SSL.
   Kør workflowet manuelt med `mode=test-email` for at sende én testmail.
   Testmailen fungerer uden `EMAILS_ENABLED` og ændrer ikke `seen.json`.
4. Når dry-run og testmail er godkendt, sæt repository-variablen `EMAILS_ENABLED` til
   `true`. Repositoryets Actions-token skal have tilladelse til at skrive til
   standardbranchen, så sendte hashes kan committes. `live` er kun tilladt på
   `main`. Workflowet opdaterer først til nyeste `main`, kører serialiseret og
   forsøger også at gemme tilstanden efter en fejl. GitHub kan erstatte en
   ventende kørsel med en nyere; serialisering er ikke en garanteret kø.

### Ekstern tidsplan på cron-job.org

1. Opret selv en fine-grained GitHub personal access token med adgang kun til
   dette repository og repository-tilladelsen **Actions: Read and write**.
   Tokenen giver cron-job.org mulighed for at starte workflows; betragt den som
   en adgangskode, vælg udløbsdato, og forny den før udløb. Del den ikke i chat,
   Git, URL eller logs.
2. Opret et job på [cron-job.org](https://console.cron-job.org/) med tidszone
   `Europe/Copenhagen`, timerne 08–20 og minutterne 7, 22, 37 og 52 alle dage.
   Det giver 52 kald dagligt, inklusive sommertid.
3. I jobbets avancerede HTTP-indstillinger vælges `POST` til
   `https://api.github.com/repos/tobimsemler/monitorering-af-opgaver/actions/workflows/monitor.yml/dispatches`.
   Tilføj headers `Accept: application/vnd.github+json`,
   `Content-Type: application/json` og `Authorization: Bearer <TOKEN>`,
   hvor `<TOKEN>` erstattes direkte i cron-job.org med tokenen. Body er
   `{"ref":"main","inputs":{"mode":"live"}}`.
4. Aktivér fejlbeskeder i cron-job.org og kontrollér efter første kald både
   jobhistorikken dér og selve Actions-kørslen. Et vellykket API-kald betyder
   kun, at GitHub accepterede udløsningen, ikke at monitoren lykkedes.
   Cron-job.org modtager og opbevarer tokenen som en tredjepart; tilbagekald den
   hos GitHub ved mistanke om kompromittering.

SMTP-afsendelse og Git-push er ikke en atomisk transaktion: ved et nedbrud
efter afsendelse eller en afvist push kan en besked blive sendt igen. En
beskyttet standardbranch eller ændringer samtidig med workflowet kan forhindre
persistens; overvåg derfor fejlede Actions-kørsler. Systemet garanterer ikke
præcis én levering.

Lokalt: `pip install -r requirements.txt`, `python -m playwright install chromium`,
`python -m unittest discover -s tests` og `python main.py --dry-run`. På Windows
kræves desuden tidszonedata, fx Python-pakken `tzdata`; Actions kører på Linux.
