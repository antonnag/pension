# Pension · 0.3

Eigenständige deutschsprachige Web-App für einen Haushalt. SQLite unter /data/retirement.db.
Keine Verbindung zu AJ Finance, keine Beispieldaten, kein externer Analysedienst.

## NAS mit Docker Compose v2

Quellarchiv entpacken und im Projektordner ausführen. Port 3003 ist nur auf dem NAS selbst erreichbar. HTTPS-Reverse-Proxy des NAS auf http://127.0.0.1:3003 setzen. Keine Portweiterleitung ins Internet einrichten.

    umask 077
    test -f .env || printf 'APP_PASSWORD=%s\n' "$(openssl rand -hex 24)" > .env

Das Passwort in .env im eigenen Passwortmanager sichern. Für Intel/AMD (uname -m ergibt x86_64) das separat gelieferte TAR in diesen Ordner legen und ausführen:

    docker load -i aj-retirement-os-amd64.tar
    echo "IMAGE=aj-retirement-os:local" >> .env
    docker compose up -d --no-build
    docker compose ps
    curl -fsS http://127.0.0.1:3003/health

Alternativ, auch für ARM64, aus dem Projekt mit Internetzugang bauen:

    IMAGE=pension:local docker compose up -d --build

Nach erfolgreicher GitHub-Publikation mit Leserechten auf das private GHCR-Paket:
docker login ghcr.io ausführen. In .env eine neue Zeile IMAGE=ghcr.io/antonnag/pension:latest ergänzen.
Dann docker compose pull und docker compose up -d --no-build ausführen.
GitHub Actions baut bei Push auf main nach den Tests für linux/amd64 und linux/arm64.

Das benannte Volume retirement_data bleibt bei Updates erhalten. Den Compose-Projektnamen beibehalten.
Vor Updates docker compose stop ausführen, docker compose cp retirement:/data/retirement.db ./backup.db verwenden, die Kopie geschützt ausserhalb des Projekts aufbewahren und docker compose start ausführen.
Zur Wiederherstellung im gestoppten Dienst mit vorhandenem Volume zuerst die aktuelle Datenbank sichern, dann
docker compose run --rm -T --entrypoint sh retirement -c 'cat > /data/retirement.db' < backup.db und docker compose up -d ausführen.
Kein docker compose down -v verwenden. Die Datenbank ist unverschlüsselt. NAS-Speicher und Backups schützen.

## Nutzung und Grenzen

Ein gemeinsames Passwort, nur für privaten Zugriff hinter HTTPS. Pro Upload nur ein Konto. CSV-Zeitraum manuell bestätigen, da die letzte Buchung nicht das Ende des Exports belegt. Nur vollständige, ungefilterte Exporte verwenden. Leere Monate lassen sich noch nicht separat bestätigen.
ZKB mit oder ohne Details, UBS deutsch, Raiffeisen englische Spalten, Swisscard CSV oder textbasierte deutsche Cashback-PDFs. Fremdwährungsumsätze werden zum abgerechneten CHF-Wert erfasst. Bei Swisscard pro Zeitraum ein Format verwenden. Abweichende Händlertexte aus nativen CSV können beim Abgleich mit PDF zu Dubletten führen.
Offene Bankbuchungen manuell zuordnen. Die Monatszahl enthält nur zugeordnete Ausgaben. Schweizer Kartenkäufe werden zunächst als Lebensunterhalt geführt. Kartenabrechnungen prüfen.
VIAC je Partner und Stichtag, erneute Erfassung ersetzt den Tageswert. Kapitalberechnung setzt einen kumulierten Gewinn in CHF seit Beginn voraus.
Eindeutige Gegenbuchungen in Review bestätigen. Vor produktivem Einsatz Daten kontrollieren.

Tests mit Python 3.12 und pip install -r requirements.txt, danach python -m unittest.

## NAS direkt aus der Registry

Nur compose.nas.yaml in einen eigenen Ordner kopieren, im selben Ordner .env wie oben einrichten.
Bei privatem Paket mit Leserechten bei ghcr.io anmelden. Anschliessend:

    docker compose -f compose.nas.yaml pull
    docker compose -f compose.nas.yaml up -d
    docker compose -f compose.nas.yaml ps

Bei dieser Variante auch bei allen weiteren Compose-Befehlen -f compose.nas.yaml ergänzen.

## Vermögen und Pension

Vor dem Update Datenbank sichern. Beim Start werden fehlende Tabellen ergänzt, vorhandene Buchungen und VIAC-Stände bleiben erhalten. Für alte Bankimporte den Saldo manuell nachtragen oder denselben Export mit identischer Kontozuordnung erneut importieren. Der Saldo wird auch bei übersprungenen Buchungen geprüft. Bei UBS wird der Schlusssaldo aus dem Kopf benötigt. Bei Raiffeisen und ZKB wird die Reihenfolge am letzten Buchungstag über die Saldenfolge geprüft. Bei Unklarheit manuell erfassen.

Unter /planung mit einem gemeinsamen Stichtag starten. Die Projektion verwendet jeweils den letzten Wert vor dem ersten Planmonat. Änderungen an älteren Ständen können die Projektion ändern. Guthaben aus bereits erfolgten PK-Bezügen nur einmal erfassen. Auszahlungen von Partner B im Szenario als Nettobetrag eingeben. Ausgaben und Einnahmen sind manuelle Planwerte. Die Rendite gilt nur für vorhandene Anlagen, keine automatische Wiederanlage. Die Szenarien sind reine Modellrechnungen.

## AJ Pension 0.3 · Haushalt und Planung

Das Design orientiert sich an AJ Finance. Pension bleibt eine eigene Flask-Anwendung mit separatem Volume. Kein Zugriff auf AJ Finance oder dessen Konten. Update im bestehenden Compose-Projekt nach Sicherung der SQLite-Datenbank über pull und up -d. Keine Volumes löschen. Das alte lokale TAR enthält die erste Version.

- Steering zeigt die zugeordneten Buchungen des gewählten Monats, daneben die letzten verfügbaren Vermögenswerte. Offene Buchungen und separate Konten zählen nicht als Istwerte.
- Unter Transaktionen nach Zeitraum, Konto, Text, Kartenziffern, Kategorie und absoluten Beträgen filtern. Review schlägt Zuordnungen vor. Lernen gilt für offene und neu importierte Buchungen mit gleichem normalisiertem Text und Vorzeichen. Das Entfernen einer Regel ändert frühere Zuordnungen nicht.
- Interne Überträge benötigen einen beidseitig eindeutigen Gegenbetrag auf einem anderen Haushaltskonto innerhalb von drei Kalendertagen. Die Bestätigung ordnet beide Seiten zu. Kartenausgleich separat prüfen.
- Ab drei ähnlichen Terminen bei identischem Betrag lassen sich Ausgaben als Vorschlag übernehmen. Rhythmus 1, 3, 6 oder 12 Monate. Ausgelaufene Verträge nicht erneut einplanen.
- Budget und Forecast teilen Planpositionen. Ohne Endmonat entsteht eine Einmalzahlung. Monatswerte ersetzen die jeweilige Kategorie inklusive Einzelzahlungen, leere Felder entfernen die Abweichung. Der Forecast rechnet volle Monate ab dem gewählten Start auf Basis des heutigen Guthabens, ohne zwischenzeitliche Geldflüsse oder Depotverkäufe.
- Zwei Hypotheken mit frei einzugebendem Zins und Anschlusszins. Kein Live-Zinsfeed. Monatszins auf die modellierte Restschuld vor der Monatsamortisation. Zins ist Fixkostenbestandteil, Tilgung reduziert die Liquidität. Änderungen der Zinsannahmen wirken auch auf den Modellvergleich. Die langfristige Pensionssimulation behält eigene Annahmen.
- Export erzeugt eine private JSON-Analyse in Rappen mit Monatswerten, Salden, manuellen Planbezeichnungen, Importabdeckung, Hypotheken, Depots und Rentenszenarien. Vor dem Teilen prüfen. Keine automatische Übertragung an ChatGPT. Kein Backup.
- Logs enthalten UTC-Zeit, direkte Client-IP, URL-Pfad ohne Suchparameter, Methode, Aktion und HTTP-Status. Keine Auswertung von Standort oder Aufenthaltsdauer. 2000 Einträge maximal, 250 angezeigt. Die Einstellung Hell/Dunkel bleibt im Browser.

## Version 0.4 – Import und Monatssteuerung

- Konten entstehen aus den Bankexporten. UBS/Raiffeisen: IBAN bzw. Kontonummer; Swisscard-Cashback-PDF: Kartenkontonummer. Neue Konten werden automatisch registriert, bestehende über die gleiche Kennung zugeordnet. ZKB-CSV ohne Konto-ID kann nur über bereits bekannte eindeutige Transaktionsreferenzen oder ausdrückliche Kontowahl zugeordnet werden. Beim ersten Export ohne ID «Neues Konto ohne ID erstellen» auswählen; unterschiedliche Konten einzeln importieren. Die Kontobezeichnung nach dem Import bearbeiten; Kinderkonten per «Haushalt» ausschliessen.
- Datei- und Transaktionsidentitäten werden lokal gespeichert. UBS-Zeitraum und Anfangs-/Schlusssaldo werden aus dem Exportkopf übernommen (Buchungsdatum kann vom Abschlussdatum abweichen); Swisscard-PDF liefert die Rechnungsperiode. Raiffeisen/ZKB ohne Zeitraum: vollständige Exportgrenzen optional angeben. Ohne Grenzen keine bestätigte Importabdeckung annehmen.
- Importierte Buchungen sind sofort im Ist. Regeln, Kategorieerkennung und eindeutig belegte interne Überträge werden automatisch verarbeitet. Unklare Kategorien und nicht bestätigte mögliche interne Gegenbuchungen bleiben im Review; die Bruttosummen sind bis zur Kontrolle vorläufig. Swisscard-Kartenzahlungen sind Ausgaben, Bank-Kartenabrechnungen keine zweite Ausgabe.
- Wiederkehrende Einnahmen und Kosten werden bei mindestens zwei passenden Buchungsterminen mit ähnlichen Beträgen vorgeschlagen, auch ältere Muster mit Warnhinweis. Vorschläge erst nach Prüfung übernehmen; jede bestätigte Position erhält einen editierbaren Zeitbereich. Die Automatik ersetzt keine Gesamtbudgetannahmen.
- Dashboard zeigt Kontosalden zum gewählten Stichtag, Monatsvergleich und 12-Monats-Historie. Forecast startet in der ersten nicht als Actual erfassten Periode, mindestens im aktuellen Monat. Aktueller Actual-Monat bleibt vorläufig; sein Soll ist separat sichtbar. Vor dem ersten relevanten Import vorhandene Monatspläne werden für historische Vergleiche gesichert. Ein später eingetragener Plan ist rückblickend nur ein Vergleich nach heutigem Wissensstand. Konten ohne Saldo zählen nicht als Nullguthaben.
- Vor einem Neuimport: Import → Importdaten neu beginnen → IMPORT RESET bestätigen. Ein privates SQLite-Backup im Datenvolume wird angelegt. Nur importierte Transaktionen, Importhistorie, importierte Salden und nicht manuell gepflegte Konten werden gelöscht. VIAC, manuelle Vermögenswerte, Regeln und Planpositionen bleiben erhalten. **Kein automatischer Reset bei Container-Neustarts.**
- Passwörter mindestens acht Zeichen. Zugriff zusätzlich mit Cloudflare Access schützen, keine Freigabe ins Internet ohne Zugriffsschutz.


## Reports und Archiv

Unter **Reports** einen Vermögensbericht als PDF erzeugen. Jeder Bericht wird mit eigenem Erstellungsdatum, Saldo-Datenstand und App-Version als unveränderlicher BLOB in der bestehenden SQLite-Datenbank gespeichert. Frühere Versionen bleiben auch nach Importen und Docker-Updates abrufbar. Das bestehende /data-Volume muss erhalten bleiben. Der bisherige direkte PDF-Download legt ebenfalls eine Archivkopie an. Bereits ausserhalb der App erstellte PDFs werden nicht automatisch übernommen.


## Wöchentliche VIAC-Anlageplanung (v0.8.0)

Im Forecast unter **VIAC-Anlageplanung** sowie auf der VIAC-Seite lässt sich für beide Partner je eine wöchentliche Folge aus Betrag, erstem Termin und Anzahl Wochen erfassen. Die Termine werden kalendertreu gruppiert (auch Monate mit fünf Terminen). Geplante Transfers sind keine Haushaltsausgaben: Der kurzfristige Forecast reduziert die Bankliquidität und erhöht die freien Anlagen um den identischen Betrag. Der Haushalts-Cashflow bleibt unverändert. Ein negativer Forecast-Banksaldo zeigt fehlende Liquidität; die App veranlasst keine Bankbewegung. Die langfristige Pensionsplanung übernimmt dieselben Termine monatsweise, begrenzt auf die verfügbare Liquidität, mit Rendite auf neue Einzahlungen ab dem Folgemonat.

Die separate Wiederholungserkennung betrachtet ausdrücklich als Anlage kategorisierte VIAC-Invest-Belastungen, aggregiert die letzten acht abgeschlossenen Kalenderwochen und zeigt bei mindestens vier plausibel wiederkehrenden Wochen einen Gesamtbetrag als Vorschlag. Kein automatischer Rückschluss auf den Partner oder eine neue Planposition. Historische Buchungen, Depotstände und PDF-Archive bleiben unverändert. Der JSON-Export enthält die Pläne und den getrennten Liquiditäts- und Anlagenverlauf. Die additive Tabelle `investment_plans` wird beim Start angelegt.

### Verknüpfte Pensionsplanung (v0.9)

Unter **Vermögen & Pension** kann der bestätigte Monatsplan als Grundlage für alle drei langfristigen Szenarien aktiviert werden. Im Forecast werden ab dem dort gespeicherten PK-Beginn B automatisch die zusätzliche AHV/weitere Rente und die volle PK-Rente als separate, schreibgeschützte Positionen erzeugt. Die Kapital- und Mischvarianten verwenden dieselben Monatspositionen, aber den entsprechenden PK-Anteil. Kategorie-Overrides ersetzen den Basisplan; die verknüpften B-Renten kommen separat hinzu. Die langfristige Rechnung berücksichtigt zusätzlich die individuelle Teuerung und Rendite, während im kurzfristigen Forecast keine Kursrendite unterstellt wird. Die getrennten Kosten- und Einkommensannahmen bleiben als Alternative beim Deaktivieren der Verknüpfung erhalten.

Zweckgebundene Konten werden in **Import → Kontoart** als separat markiert. Planpositionen der Kategorie **Zweckgebundene Einzahlung** erscheinen zusätzlich im Forecast, erhöhen aber weder Haushaltseinnahmen noch freies Vermögen. Sie sind keine Bankaufträge. Die übrigen Konten und historischen Buchungen bleiben erhalten. Finanzpositionen mit Saldoalter über 62 Tagen werden im Dashboard, Forecast und Export als veraltet gekennzeichnet; fehlende Auszüge werden nicht durch Schätzwerte ersetzt.

**Säule 3a:** Importierte Vorsorgekonten können als gebunden markiert werden. Sie bleiben im Nettovermögen und im PDF sichtbar, sind aber nicht Bestandteil der freien Liquidität oder der Entnahmebasis der Pensionssimulation. Bewegungen auf diesen Konten sind Anlagebewegungen.

Planpositionen der Kategorie **Gebundene Vorsorgeeinzahlung** reduzieren die freie Liquidität, erhöhen den projizierten gebundenen Bestand und zählen nicht als Konsumausgabe. Optional kann der AHV-berechtigte Teil der zusätzlichen Rente B für die geschätzte Dezemberzahlung (anteilig im Startjahr) erfasst werden; diese wird in allen Varianten synchron berücksichtigt.

**Vermögensübersicht (Dashboard, Reports, PDF):** Gesamtvermögen = freie Anlagen und sämtliche erfassten Bankguthaben einschliesslich separater Guthaben und Säule 3a, ohne Hypothekenreserve. Freies Vermögen = Gesamtvermögen ohne gebundene Vorsorge. Separate Guthaben bleiben aus der Haushaltsliquidität, dem Forecast und der Entnahmebasis der Pensionssimulation ausgeschlossen. Immobilien, Schulden und Kreditkarten gehören nicht zu diesen Finanzvermögenskennzahlen.
