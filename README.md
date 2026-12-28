# Opgavemonitorering

En konservativ monitor for offentlige Handyhand-opgaver til Bugtens Maler. Den
afgiver ikke bud og kontakter ikke kunder. Facebook-gruppen er ikke tilgængelig
uden login og er derfor deaktiveret; DSY indsamles ikke.

## Sådan virker den

GitHub Actions starter hvert 15. minut, på minut 7, 22, 37 og 52, inden for et
bredt UTC-interval. Koden
kontrollerer `08:00 <= lokal tid < 21:00` i Europe/Copenhagen, også ved
sommertid, før der hentes data og under browserens forespørgsler. Manuelle
kørsler er dry-run som standard; den eksplicitte testmail sender kun en
testbesked og henter ingen opgaver. Automatisk e-mail er slået fra, indtil variablen
`EMAILS_ENABLED` udtrykkeligt sættes til `true`.

Monitoren undersøger højst 30 kort og åbner højst otte detaljer efter
filtrering på titelrelevans, sted og alder. Kun opgaver,
der udtrykkeligt er åbne, højst 24 timer gamle, matcher malerarbejde og har
angivet et lille omfang, kvalificerer. Udtrykkeligt store opgaver fravælges;
der er ingen fast grænse for kvadratmeter. Ord som "lille" og "en væg" er
kun grove signaler for en enmandsvirksomhed og garanterer ikke, at opgaven
faktisk er lille. Opgaver med uklart omfang kan blive overset.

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
ikke alle lokaliteter: ukendte eller uafklarede steder udelades, selv om de
kan ligge i området. Byen bruges også når opgaven har postnummer; postnummeret
bruges ikke som præcis adresse. Punkterne bygger på
[GeoNames' postnummeroversigt for Region Sjælland](https://www.geonames.org/postal-codes/DK/20/region-sjaelland.html),
[Region Hovedstaden](https://www.geonames.org/postal-codes/DK/17/region-hovedstaden.html?page=3)
og [København](https://www.geonames.org/2618425/copenhagen.html)
© GeoNames, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
Der foretages ingen ekstern geokodning under kørslen. Den offentlige kildes
søgefilter, de første 30 kort og grænsen på otte detaljer kan også medføre
oversete opgaver; filterets egen afstandsberegning er ikke dokumenteret.

Opgaver med mere end tre bud er tilladt. Ukendt budantal forbliver ukendt;
kommentarer tælles ikke som bud. Scoren er 45 point for en
kvalificeret opgave, plus 25 for alder under to timer, 25 for højst tre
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
   Kør workflowet manuelt med `test_email` markeret for at sende én testmail.
   Testmailen fungerer uden `EMAILS_ENABLED` og ændrer ikke `seen.json`.
4. Når dry-run og testmail er godkendt, sæt repository-variablen `EMAILS_ENABLED` til
   `true`. Repositoryets Actions-token skal have tilladelse til at skrive til
   standardbranchen, så sendte hashes kan committes. Workflowet kører
   serialiseret og forsøger også at gemme tilstanden efter en fejl.

SMTP-afsendelse og Git-push er ikke en atomisk transaktion: ved et nedbrud
efter afsendelse eller en afvist push kan en besked blive sendt igen. En
beskyttet standardbranch eller ændringer samtidig med workflowet kan forhindre
persistens; overvåg derfor fejlede Actions-kørsler. Systemet garanterer ikke
præcis én levering.

Lokalt: `pip install -r requirements.txt`, `python -m playwright install chromium`,
`python -m unittest discover -s tests` og `python main.py --dry-run`. På Windows
kræves desuden tidszonedata, fx Python-pakken `tzdata`; Actions kører på Linux.
