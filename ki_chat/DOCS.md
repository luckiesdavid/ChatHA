# ChatHA

Öffne die App über Home Assistant und aktiviere „In der Seitenleiste anzeigen“. Die App nutzt Ingress ohne veröffentlichten Port. Der gewählte Konversationsagent und dessen Werkzeuge laufen in Home Assistant. Die Aktionen laufen unter der Identität der App. Der Zugriff ist für das bisherige Administratorkonto vorgesehen.

## Daten und Zugriff

In der SMB-Freigabe `addon_configs/local_ki_chat` enthält `users.json` eine JSON-Liste der zulässigen HA-Benutzer-IDs. Nur Administratoren eintragen. Wird ein Administrator heruntergestuft, seine ID entfernen und die App neu starten. Fehlt die Liste, verweigert die App den Start.

Beim ersten Start wird pro Benutzer die bisherige Datei `ki_chat.<Benutzer-ID>` aus demselben Verzeichnis in den privaten Speicher der App importiert. Vorhandene Daten werden nie überschrieben. Nach geprüftem Import die Importdatei entfernen. Die laufende App speichert Verläufe in `/data`. Sichere die App samt Daten mit Home Assistant vor einer Deinstallation. Die alte Integration wird nicht synchronisiert.

## Aktualisieren

Die Dateien im SMB-Ordner `addons/ki_chat` ersetzen, die Version in config.yaml erhöhen und im App-Store nach Updates suchen. Aktualisieren oder über das App-Menü neu erstellen. Ein einfacher Neustart lädt den bereits gebauten Container. Die App lässt sich unabhängig von Core stoppen und starten. Unterbrochene Anfragen werden nicht erneut gesendet.

Ab Version 2.11.0 ist die Konfiguration in Abschnitte gegliedert. Beim ersten Start nach dem Update überträgt ChatHA die bisherigen Einstellungen über die Supervisor-API, im Protokoll steht dann `Configuration moved to the new sections`. Die Konfiguration erst nach diesem Start bearbeiten. Schlägt die Übertragung fehl, versucht ChatHA es beim nächsten Start erneut.

Der Abschnitt `ollama` mit `host` und `port` bestimmt den Ollama-Server. Bleibt `host` leer, nutzt ChatHA kein Ollama. In `vllm_servers` stehen bis zu acht OpenAI-kompatible Server wie vLLM, je Eintrag `name`, `url` und bei Bedarf `api_key`, zum Beispiel `http://192.168.1.20:8000/v1`. Erlaubt ist nur `http://` mit privater IPv4-Adresse. Fehlerhafte Einträge überspringt ChatHA und nennt sie im Protokoll. Ist ein Server nicht erreichbar, bleiben die Modelle der anderen nutzbar. `answers.timeout` ist die Wartezeit in Sekunden für die Verarbeitung beim Modellserver und optional HA-MCP. Nach einem Zeitlimit kann die Aufgabe in HA weiterlaufen.

## Ressourcen

Der Prozess begrenzt seinen virtuellen Adressraum auf 256 MiB und senkt seine CPU-Priorität. Es gibt höchstens fünf gleichzeitige HTTP-Verbindungen in Bearbeitung und zwei gleichzeitige Agentenaufrufe. Zwischen zwei neuen Aufrufen liegen mindestens drei Sekunden. Die Modellliste wird höchstens alle 30 Sekunden abgefragt und der Modellstatus höchstens alle zehn Sekunden. Ein zeitüberschrittener Aufruf kann in Home Assistant noch weiterlaufen.

Die Verlaufsdateien in /data/history sind auf je 2 MiB und zusammen 4 MiB begrenzt. Ein atomarer Schreibvorgang braucht zusätzlich höchstens 2 MiB. Bei weniger als 1 GiB freiem Speicher werden Schreibzugriffe abgelehnt. Die Grenzen gelten für die Chatdaten, nicht für Container-Images, Sicherungen oder Protokolle von Home Assistant. Löschen erfolgt nur auf Anforderung. Die App akzeptiert bis zu 200 Chats je Konto, 250 Fragen pro Chat, 24.000 Zeichen pro Frage und 64 KiB pro gespeicherter Antwort. Bei Überschreitung bleibt der alte Verlauf erhalten.

Die interne App-ID bleibt local_ki_chat. Der Name in der Seitenleiste lautet ChatHA. Bei Neuinstallation users.json als Liste von HA-Administrator-IDs in addon_configs/local_ki_chat anlegen. Nur die persönliche Benutzer-ID eintragen, niemals ein Token.

## Chatmodus

Der Modus lässt sich oben rechts neben dem Modellstatus wählen, das Modell direkt darunter. Vorausgewählt ist „Modell + HA-Werkzeuge“, eine andere Auswahl merkt sich der Browser. HA-MCP nutzt den konfigurierten HA-Konversationsagenten über die Home-Assistant-API. Der Agent entscheidet anhand seiner eigenen Werkzeuge, wann HA-MCP aufgerufen wird. Die Option `home_assistant.mcp_agent` bezeichnet seine Entitäts-ID. Home Assistant liefert die fertige Antwort zurück.

Wähle „Modell direkt“, um im selben Verlauf ein lokales Modell auszuwählen. Dieser Modus zeigt den Antworttext laufend an. Nach Abschluss zeigt ChatHA Eingabe- und Ausgabetokens sowie die Generierungsgeschwindigkeit. HA-Werkzeuge stehen in diesem Modus nicht bereit. Das Ausgabelimit liegt bei 4.096 Tokens, bei vLLM-Modellen mit kleinem Kontext bei einem Viertel des Kontexts. Eine laufende Antwort lässt sich mit „Stopp“ abbrechen. Der bis dahin erzeugte Text bleibt als gestoppte Antwort im Verlauf. Bei Modellen mit Denkphase zeigt ChatHA „Modell denkt nach …“, bis Antworttext kommt. Während des Wartens zeigt eine Leiste über dem Eingabefeld den aktuellen Schritt und die verstrichene Zeit. Außerdem lassen sich unter „Zwischenschritte“ der Denktext, die Werkzeugaufrufe und der Anfang der Werkzeugergebnisse live mitlesen. Diese Zwischenschritte werden nicht gespeichert. Antworten im HA-MCP-Modus lassen sich nicht stoppen, weil Home Assistant sie selbst ausführt.

Jede Antwort hat einen Knopf zum Kopieren. Links in Antworten öffnen sich in einem neuen Tab.

## Modus „Modell + HA-Werkzeuge“

In diesem Modus braucht ChatHA nur Ollama oder vLLM. Das gewählte Modell bekommt fünf Werkzeuge, und ChatHA führt sie selbst über die Home-Assistant-API aus. Ein HA-Konversationsagent oder ein MCP-Server ist nicht nötig.

- `search_entities` findet Entitäten nach Namen oder Entitäts-ID.
- `get_state` liest Zustand und Attribute einer Entität.
- `get_history` liest den Verlauf einer Entität für bis zu 168 Stunden.
- `get_automation_config` liest die Konfiguration einer Automation oder eines Skripts. Bei Automationen aus Blueprints liefert es den Blueprint-Pfad und alle Eingaben, zum Beispiel welche Entitäten ein NSPanel auf welcher Seite steuert. Das klappt nur bei Automationen, die über die Oberfläche angelegt wurden. Automationen aus YAML-Paketen haben keine abrufbare Konfiguration.
- `call_service` führt Aktionen aus, zum Beispiel `light.turn_on`. Erlaubt sind nur diese Domänen: automation, button, climate, counter, cover, fan, humidifier, input_boolean, input_button, input_number, input_select, input_text, light, media_player, number, scene, script, select, siren, switch, timer, vacuum, valve, water_heater. Schlösser, Alarmanlagen und Systemdienste sind gesperrt. Die Entität muss zur Domäne der Aktion gehören.

Mit der Option `home_assistant.control_devices: false` bietet ChatHA nur die vier Lesewerkzeuge an. Das Modell muss Tool-Calling unterstützen, zum Beispiel Qwen 3 oder Llama 3.1 und neuer. Ein Modell ohne Tool-Unterstützung meldet einen Fehler. vLLM braucht dafür die Startoptionen `--enable-auto-tool-choice` und `--tool-call-parser`.

Pro Frage sind bis zu acht Werkzeugrunden mit je höchstens fünf Aufrufen möglich. Danach, oder wenn die Zeit knapp wird, antwortet das Modell mit dem, was es bis dahin gefunden hat. Unter jeder Antwort zeigt ChatHA die ausgeführten Werkzeugaufrufe. Auch bei Fehlern oder nach dem Stoppen bleibt die Liste sichtbar, damit du prüfen kannst, was ausgeführt wurde. Das Zeitlimit `answers.timeout` gilt für die ganze Frage einschließlich aller Werkzeugrunden. Die Uhrzeit im Prompt folgt der Zeitzone von Home Assistant.

Mit `answers.notes` gibst du dem Modell Wissen über dein Zuhause mit, ein Hinweis pro Eintrag. Passt ein Hinweis zur Frage, soll das Modell die genannten Sensoren und Formeln direkt verwenden, statt zu suchen. Insgesamt werden bis zu 4.000 Zeichen berücksichtigt. Die Hinweise gelten nur in diesem Modus. Der mitgelieferte Autarkie-Hinweis nennt Beispielsensoren und muss an die eigene Installation angepasst werden.

## Automationen bearbeiten

Mit `home_assistant.propose_automations: true` bekommt das Modell zusätzlich `propose_automation_change`. Die Option ist standardmäßig aus und unabhängig von `home_assistant.control_devices`. Das Modell kann damit nichts speichern, sondern nur einen Vorschlag machen. ChatHA zeigt ihn unter der Antwort als Vorher-Nachher-Vergleich. Erst ein Klick auf **Übernehmen** schreibt in Home Assistant.

- Bei Blueprint-Automationen werden nur einzelne Eingaben geändert. Alle übrigen bleiben erhalten.
- Bei anderen Automationen lassen sich Name, Beschreibung, Modus, Auslöser, Bedingungen und Aktionen ändern. Eine geänderte Liste wird als Ganzes ersetzt. ChatHA warnt, wenn sie dabei kürzer wird.
- ChatHA warnt auch vor Entitäten, die es in Home Assistant nicht gibt.
- Wurde die Automation seit dem Vorschlag geändert, lehnt ChatHA das Übernehmen ab.
- Eingaben entfernen, Automationen anlegen oder löschen und Skripte ändern geht nicht. Ein Vorschlag darf höchstens 16 KiB groß sein, sehr große Automationen ohne Blueprint sind ausgeschlossen.

Vor jedem Schreiben sichert ChatHA die alte Fassung in `/data/history/backups`. **Wiederherstellen** schreibt sie zurück, solange die Automation danach nicht erneut geändert wurde. Es bleiben die letzten 50 Sicherungen mit zusammen höchstens 16 MiB erhalten, ältere werden automatisch gelöscht. Die Knöpfe hängen am Chat: Wird er gelöscht, fehlt auch der Knopf zum Wiederherstellen.
