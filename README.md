# Opgavemonitorering

En konservativ monitor for offentlige Handyhand-opgaver til Bugtens Maler. Den
afgiver ikke bud og kontakter ikke kunder. Facebook-gruppen er ikke tilgængelig
uden login og er derfor deaktiveret; DSY indsamles ikke.

## Sådan virker den

GitHub Actions starter hvert 15. minut inden for et bredt UTC-interval. Koden
kontrollerer `08:00 <= lokal tid < 21:00` i Europe/Copenhagen, også ved
sommertid, før der hentes data og under browserens forespørgsler. Manuelle
kørsler er altid dry-run. Automatisk e-mail er slået fra, indtil variablen
`EMAILS_ENABLED` udtrykkeligt sættes til `true`.

Monitoren undersøger højst 30 kort og otte detaljer pr. kørsel. Kun opgaver,
der udtrykkeligt er åbne, højst 24 timer gamle, matcher malerarbejde og har
angivet et lille omfang, kvalificerer. Udtrykkeligt store opgaver fravælges;
der er ingen fast grænse for kvadratmeter. Ord som "lille" og "en væg" er
kun grove signaler for en enmandsvirksomhed og garanterer ikke, at opgaven
faktisk er lille. Opgaver med uklart omfang kan blive overset. Som en
forsigtig geografisk afgrænsning accepteres kun en offentlig stedsangivelse
`Greve` eller `Greve, 2670`: den eksakte afstand er stadig ukendt. Andre byer
betragtes som ukendt afstand, ikke som inden for 30 km. Det dækker **ikke**
den ønskede radius: relevante opgaver i nærliggende byer udelades. De
offentlige kort viser by og detaljesiden kan vise by og postnummer, men ingen
verificerbar afstand for den enkelte opgave. Siden tilbyder et radiusfilter,
men viser ikke dets afstandsgrundlag eller præcision; det benyttes ikke som
bevis for, at en opgave ligger inden for radius. Ingen ekstern geokodning
anvendes. Uden et godkendt, verificerbart afstandsgrundlag kan dækningen ikke
udvides forsvarligt.

Opgaver med mere end tre udtrykkeligt angivne bud fravælges. Ukendt budantal
forbliver ukendt; kommentarer tælles ikke som bud. Scoren er 45 point for en
kvalificeret opgave, plus 25 for alder under to timer, 25 for højst tre
udtrykkeligt angivne bud og 5 for et angivet, fortolkeligt budget. Budgettets
størrelse påvirker ikke berettigelsen eller scoren, og der er ingen beløbsgrænse.
Kun identitets- og normaliserede
indholdshashes for e-mails, der er sendt, gemmes i `seen.json`. Dry-run gemmer
ikke hashes, sender ikke e-mails og logger kun optællinger, aldrig beskrivelser.

## Opsætning og kontrol

1. Aktivér Actions og kør workflowet manuelt inden for tidsvinduet. Kontrollér
   optællinger og kildeadgang, før e-mail aktiveres. Et nulresultat kan skyldes
   de strenge filtre og validerer ikke i sig selv konkrete leads.
2. Opret repository secrets `SMTP_HOST`, `SMTP_USER`, `SMTP_PASSWORD`,
   `SMTP_FROM` og `SMTP_TO`; `SMTP_PORT` er valgfri og standard er 465.
   SMTP-forbindelsen bruger TLS fra start (SMTP_SSL). Gem aldrig værdierne i Git.
3. Når dry-run er godkendt, sæt repository-variablen `EMAILS_ENABLED` til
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
