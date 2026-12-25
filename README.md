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
