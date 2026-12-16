# Worum es geht

Ein einziger normaler Serverdienst liefert den aktuellen amtlichen Verkehrsstand an die App. Keine KI im Regelbetrieb, keine Nutzer- oder Routendaten in Logs, kein Ereignisarchiv. Dieses Paket benötigt Python 3.11+, systemd und den vorhandenen HTTPS-Proxy. Die Definitionen unter `ops/` sind installierbare Vorlagen; Installation und öffentliche Erreichbarkeit müssen getrennt nachgewiesen werden.

## Vor der Umstellung

1. Bestehende Dienste/Timer und Port 8123 prüfen. Einen vorhandenen Sammler je Quelle übernehmen statt einen zweiten starten. Der Erstbetrieb wählt ausschließlich `de-be-berlin`, `de-nw-works`, `lu-cita`, `fi-traffic-announcements`. Bonn daily, Lyon und Wien sind nicht im Erstbetrieb.
2. Python-Version, freien Speicher und Loopback-Port prüfen. Dienstcode aus einem geprüften unveränderlichen Quellpaket nach `/opt/vanperience-traffic/versions/<version>` kopieren. Keine Rohproben, Laufzeitdaten, Historie oder interne Projektdateien mitnehmen. Alle Tests im Paket ohne Netz laufen lassen.
3. Ein vorhandenes dediziertes Dienstkonto nutzen oder ein Systemkonto ohne Anmeldung und Home-Verzeichnis anlegen. Code nur lesbar, `/run/vanperience-traffic` privat, lokal und flüchtig. Auf dem Ziel `/run` als tmpfs prüfen. Weder Laufzeitverzeichnis noch Arbeitsspeicherabbilder sichern; Core-Dumps sind in den Units deaktiviert. Das getrennte private Verzeichnis `/var/lib/vanperience-traffic-policy` (0700) enthält ausschließlich leere technische Dateien `<Quellenkennung>.hold` nach einem Zugriffsstopp. Keine Verkehrs-, Orts- oder Nutzerinformationen dort speichern. Bestehende Sperrvermerke bei jedem Versionswechsel und Rückweg bewahren. Globale Logsammler und Proxy-Vorgaben vor Anschluss prüfen.
4. Die bisherige **Code-/Proxy-/Unit-Konfiguration** und ihren Stand sichern. Niemals den Ereigniszustand sichern oder zurückspielen. Nur der Code darf Versionen haben.

Vor einem Versionswechsel Zeitgeber, Sammler, Leser, Löschdienst, Zustandsverwaltung und Ziel ausdrücklich zusammen anhalten und anschließend jede Unit einzeln als inaktiv bestätigen. Das Anhalten nur des übergeordneten Ziels hat im gemessenen Betreiberwechsel das Ende aller `PartOf`-Dienste nicht rechtzeitig bestätigt. Erst nach beendeten alten Prozessen Code oder Units wechseln. Eine Stoppfunktion nicht in einer Oder-Kette aufrufen, die ihre Fehlerprüfung unterdrückt. Aktuelle leere Zugriffshalte dabei behalten.

## Installieren

`current` zeigt auf genau eine geprüfte Codeversion. Die Dateien `ops/vanperience-traffic-*` nach `/etc/systemd/system/` installieren. Alle Units nennen denselben Dienstbenutzer, denselben Codepfad und dieselben Quellen; bei Anpassungen zusammen ändern. Vor Start `systemd-analyze verify` und `systemctl daemon-reload` ausführen.

```sh
systemctl start vanperience-traffic-state.service
systemctl start vanperience-traffic-expirer.service
systemctl start vanperience-traffic-collector.service
```

Der erste Sammlerlauf muss mit echtem amtlichem Zeitstempel gelingen. Mit `python3 -B -m traffic.metrics --state-dir /run/vanperience-traffic --source de-be-berlin --source de-nw-works --source lu-cita --source fi-traffic-announcements --source nl-ndw-closures --source fr-dir-events --source es-dgt-incidents --source be-vl-verkeerscentrum --source cy-cynap-events --source it-bz-roadworks --source is-vegagerdin --source es-navarra-incidencias` nur anonyme Statuszahlen prüfen. Keine Ereignisdatei ins Terminal oder Protokoll kopieren. Dann Reader starten, intern die vier Quellgebiete und einen Gegenkorridor prüfen. Reader, Sammler und Löschprozess lesen genau denselben Stand. Der separate Löschprozess bleibt auch bei gestörter Quelle aktiv.

Der tatsächlich geprüfte Betreiber nutzt Caddy 2.6.2, kein nginx. Dafür `ops/caddy-traffic.inc` in die bestehende API-Site integrieren und vor einem Reload mit `caddy adapt` sowie `caddy validate` prüfen. Einen bestehenden Fehlerhandler zusammenführen; Access-Logs und DEBUG bleiben für den Verkehrspfad aus. Die Vorlage behandelt auch einen ausgefallenen Leser ohne Zugriffsdaten im regulären Fehlerprotokoll. Für andere Betreiber mit nginx gibt es alternativ `ops/nginx-location.conf`, dort `nginx -t` vor Reload. Standort-/Query-/Zugriffsprotokolle, zusätzliche CDN-/APM-Protokolle und Fehlerausgaben müssen für diesen Pfad deaktiviert sein. Keine zusätzliche öffentliche Buchse und keine Weiterleitung von Nutzerheaders an amtliche Quellen.

Der Proxy überschreibt `X-Traffic-Peer` mit der tatsächlichen Gegenstelle; ein vom Client gesetzter Wert darf nie übernommen werden. Der Leser begrenzt zentral auf zwei Anfragen je Sekunde und Gegenstelle, kurzfristig sechs. Eine zusätzliche Gesamtgrenze von 100/s, kurzfristig 600, schützt den einzelnen Leser. Nur mit einem flüchtigen Zufallsschlüssel gebildete Hashwerte liegen im RAM, maximal 8.192; nach zehn Sekunden Inaktivität entfernt der Leser sie auch ohne weitere Anfrage in seinem Prüftakt (0,5 s), also spätestens nach rund 10,5 s, bei einer gerade laufenden Anfrage nach deren Ende. Keine IP-Adresse, Route oder Anfrage wird gespeichert oder protokolliert. Fehlende/ungültige Header teilen ein einziges anonymes Kontingent. Bei HTTP 429 mit `Retry-After: 1` dürfen Clients keine Daten über ihre bisherige Ablaufgrenze halten. Mehrere Nutzer hinter einer gemeinsamen Adresse teilen das Kontingent; vor Erhöhung echte parallele Rasteranfragen und Durchsatz messen. Bei Übernahme vorhandener Betreibergrenzen den bisherigen Wrapper gezielt durch den direkten Leser ersetzen; niemals beide Grenzen oder zwei Sammler parallel betreiben. Sechs Abrufe, anschließende Begrenzung, Wiederzulassung und ein unabhängiger Client sind im getrennten Prüfweg nachzuweisen.

```sh
systemctl enable --now vanperience-traffic.target
systemctl list-timers vanperience-traffic-collector.timer --no-pager
systemctl is-active vanperience-traffic-expirer.service vanperience-traffic-reader.service
```

Der Timer prüft zentral alle 30 s, welche Quelle fällig ist. Die Quelle selbst begrenzt ihre Abrufe: Berlin 300 s, NRW 600 s, Luxemburg 60 s, Finnland 60 s (ein Sammler, zwei feste JSON/DATEX-Ressourcen mit bedingter Revalidierung). Niederlande 600 s mit bedingtem Abruf: NDW antwortete am 16.12. nach drei Abrufen in vier Minuten mit 429, und 429 hält die Quelle bis zur Freigabe durch den Betreiber an; den Takt nie unter 600 s senken. Frankreich 600 s mit gzip und bedingtem Abruf; die Datei erscheint etwa stündlich, deshalb gilt sie bis 7.200 s nach publicationTime. Spanien 600 s mit gzip, aber ohne ETag und Last-Modified, also jedes Mal voll (rund 0,2 MB übertragen, 6,6 MB entpackt); die Datei wird minütlich neu geschrieben, gilt bis 1.800 s nach publicationTime. Wächst sie über 8.000.000 B entpackt, fällt die Quelle aus, statt abgeschnitten zu werden. Validatoren reduzieren unveränderte Übertragungen. Nach 3.600 s erzwingt der Sammler einen Vollabruf. Die Sammler-CLI verlangt `--control-dir /var/lib/vanperience-traffic-policy`. Bei 401/403/429 bleibt die Quelle mittels leerer Sperrdatei dauerhaft angehalten, bis eine dokumentierte Betreiberprüfung den Zugriff wieder erlaubt. Keine automatische Entsperrung durch Neustart, URL-/Regeländerung oder Leeren von `/run`. Eine bewusste Wiederaufnahme verlangt außerdem das Entfernen des alten flüchtigen Sperrstatus, ohne alte Ereignisse zurückzuspielen.

## Abnahme auf dem Ziel

- Echte amtliche Generation annehmen; deren Publikationsalter, ersten Beobachtungszeitpunkt, Abrufdauer, Übertragungsmenge und HTTP-Auslieferungszeit messen. Beobachtetes Publikationsalter ist kein Beweis der Verzögerung einer neuen Sperrmeldung. Für echte Änderungsverzögerung einen amtlich datierten Wechsel und seine erste Annahme beobachten, nur anonyme Zeitdifferenzen speichern.
- Mit synthetischen Daten in einem **getrennten flüchtigen Prüfverzeichnis**: Richtung/Gegenrichtung/Rampe, Teilzeitfenster, Netz aus, Quellenablauf, Endzeit, Widerruf, leere vollständige Folge, Neustart und Rückweg prüfen. Abgelaufene Kennung darf danach in keiner aktuellen Zustandsdatei oder verwaisten temporären Datei mehr stehen. Synthetische Kennungen dürfen als Testbeleg protokolliert werden.
- Echter HTTPS-Abruf und App-Empfang separat prüfen. `complete=false` bleibt unverändert. Mehrere erfolgreiche Proben belegen weder ein ganzes Land noch alle Straßentypen.
- Speicher und CPU messen. Insbesondere NRW liefert trotz angebotenem gzip in der aktuellen Probe 4.385.333 Byte unkomprimiert. Bei 600 s sind das bis etwa 632 MB/Tag Nutzdaten. Gzip wird nicht als Einsparung behauptet. Berlin hat HTTP 304 mit 0 Nutzdaten nachweislich unterstützt.

## Rückweg

Zuerst den neuen HTTPS-Pfad deaktivieren, Ziel deaktivieren und alle beteiligten Units wie oben ausdrücklich stoppen und einzeln inaktiv bestätigen; danach flüchtigen Ereigniszustand verwerfen. Vorherigen Code/Proxy/Units wiederherstellen und prüfen. Die aktuellen leeren Sperrvermerke im getrennten Policy-Verzeichnis behalten, nie aus einer alten Sicherung ersetzen oder durch den Rückweg aufheben. Keine alte Ereignisdatei, keinen Cache, keinen Datenbankstand zurückspielen. Gegebenenfalls frischen leeren Zustand als unbekannt beginnen. Die App muss abhängige Sperren bei Fehler und Ablauf verwerfen. Bei Erfolg sichern, dass genau ein Timer und ein Löschprozess aktiv sind.

## Betriebsgrenze

Ohne gelieferte amtliche Daten gibt es keine sekundengenaue Aussage. Bei stündlicher Quellpublikation kann ein häufiger Abruf keine vorherige Kenntnis erzeugen. Der Dienst liefert Teilabdeckung mit Ablaufgrenzen; ungeprüfte Straßen und Länder bleiben unbekannt. Push/Abos und Sequenzen werden je Quelle bevorzugt, sobald eine dokumentierte Schnittstelle samt Wiederanlauf-/Lückenprüfung verfügbar ist. Die vier Erstquellen sind Vollbestände mit bedingten Abrufen, keine behaupteten Pushfeeds.

## Exit-Code des Sammlers (ab 16.12.2026)

Der Sammler endet mit 69, wenn eine Quelle gesperrt ist (`blocked`, `held`, also 401, 403 oder 429) oder wenn dieselbe Quelle dreimal hintereinander `unavailable` oder `stale` meldet (`FAILURE_ALARM` in `traffic/collector.py`). Ein einzelner Fehlversuch endet mit 0, steht aber mit Zählerstand im Lauf-Protokoll (`"failures": {"de-nw-works": 1}`) und im flüchtigen Zustand. Der nächste erfolgreiche Abruf setzt den Zähler zurück. Für Nutzer ändert sich nichts: Die alten Meldungen einer ausgefallenen Quelle gelten weiter bis `fresh_until` (letzter Erfolg plus TTL, höchstens Publikation plus Höchstalter), danach liefert die Quelle `stale` ohne Meldungen.
