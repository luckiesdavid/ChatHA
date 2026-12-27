# ChatHA

ChatHA ist eine eigenständige Home-Assistant-App für den Chat mit lokalen Modellen aus Ollama und aus OpenAI-kompatiblen Servern wie vLLM. Im Chat wählst du zwischen drei Modi:

| Modus | Was passiert | Braucht |
| --- | --- | --- |
| **Modell + HA-Werkzeuge** | Das Modell liest Sensoren, Verläufe, Zustände und Automationskonfigurationen (z. B. Blueprint-Eingaben) und schaltet Geräte. ChatHA führt die Werkzeuge selbst über die HA-API aus. | Ollama oder vLLM mit einem Modell, das Tool-Calling kann |
| **Modell direkt** | Reiner Chat mit einem lokalen Modell ohne Zugriff auf Home Assistant | Ollama oder vLLM |
| **HA-MCP** | Die Frage geht an einen Konversationsagenten in Home Assistant, der seine eigenen Werkzeuge nutzt | Einen eingerichteten HA-Konversationsagenten |

Die beiden Modell-Modi bieten Modellwahl, Streaming, Tokenstatistiken und einen Stopp-Knopf.

## Voraussetzungen

- Home Assistant OS oder Supervised, denn nur dort gibt es den App-Store.
- Ein Ollama- oder vLLM-Server im lokalen Netz mit einer privaten IPv4-Adresse, zum Beispiel `192.168.x.x`.
- Für den Modus „Modell + HA-Werkzeuge“ ein Modell mit Tool-Calling, zum Beispiel `qwen3` oder `llama3.1`.
- Nur für den Modus HA-MCP: ein Konversationsagent in Home Assistant, zum Beispiel aus der Ollama-Integration.
- Ein Administratorkonto in Home Assistant.

## Installation in Home Assistant

### 1. Repository hinzufügen

1. In Home Assistant **Einstellungen → Apps → App-Store** öffnen.
2. Oben rechts das Drei-Punkte-Menü öffnen und **Repositories** wählen.
3. `https://github.com/luckiesdavid/ChatHA` eintragen und **Hinzufügen** klicken.
4. Den Dialog schließen. Im Drei-Punkte-Menü **Nach Updates suchen** wählen und die Seite neu laden.
5. **ChatHA** in der Liste öffnen und **Installieren** klicken. Home Assistant baut den Container lokal, das dauert ein paar Minuten.

Alternativ als lokale App: Den Ordner `ki_chat` in die Freigabe `addons` kopieren, zum Beispiel über die Samba-App. Danach im App-Store **Nach Updates suchen**. ChatHA erscheint unter **Lokale Apps**.

### 2. Eigene Benutzer-ID ermitteln

1. Im eigenen Profil (unten links auf den Namen klicken) den **Erweiterten Modus** einschalten.
2. **Einstellungen → Personen → Benutzer** öffnen und das eigene Administratorkonto anklicken.
3. Die angezeigte **ID** kopieren. Das ist eine 32-stellige Zeichenkette aus Ziffern und den Buchstaben a–f.

### 3. `users.json` anlegen

ChatHA startet nur, wenn diese Datei existiert. Sie liegt im öffentlichen Konfigurationsordner der App:

- Installation aus GitHub: `addon_configs/<kennung>_ki_chat`. Die Kennung vor `_ki_chat` vergibt Home Assistant. Der Ordner entsteht bei der Installation.
- Lokale Installation: `addon_configs/local_ki_chat`.

Die Datei lässt sich zum Beispiel über die Samba-App oder die App „Studio Code Server“ anlegen. Inhalt ist eine JSON-Liste der zugelassenen Administrator-IDs:

```json
["0123456789abcdef0123456789abcdef"]
```

Nur Benutzer-IDs eintragen, niemals Tokens oder Passwörter.

### 4. App konfigurieren

Im Reiter **Konfiguration** der App:

**Ollama** – nur ausfüllen, wenn du Ollama nutzt

| Feld | Option | Bedeutung |
| --- | --- | --- |
| IP-Adresse | `ollama.host` | Private IPv4-Adresse des Ollama-Servers. Ohne Ollama leer lassen |
| Port | `ollama.port` | Normalerweise `11434` |

**vLLM und andere OpenAI-kompatible Server** – je Server ein Eintrag, siehe [vLLM anbinden](#vllm-anbinden)

| Feld | Option | Bedeutung |
| --- | --- | --- |
| Name | `vllm_servers[].name` | Frei wählbar, steht in der Modellauswahl vor dem Modellnamen |
| Adresse | `vllm_servers[].url` | Zum Beispiel `http://192.168.1.20:8000/v1` |
| API-Schlüssel | `vllm_servers[].api_key` | Nur nötig, wenn der Server mit `--api-key` läuft |

**Home Assistant** – was das Modell darf

| Feld | Option | Bedeutung |
| --- | --- | --- |
| Geräte schalten erlauben | `home_assistant.control_devices` | Ausgeschaltet kann das Modell im Werkzeug-Modus nur lesen |
| Änderungen an Automationen vorschlagen | `home_assistant.propose_automations` | Gespeichert wird erst nach Klick auf **Übernehmen**. Standard: aus |
| Konversationsagent für HA-MCP | `home_assistant.mcp_agent` | Nur für HA-MCP: Entitäts-ID, z. B. `conversation.home_assistant` |

**Antworten**

| Feld | Option | Bedeutung |
| --- | --- | --- |
| Zeitlimit | `answers.timeout` | Maximale Wartezeit pro Anfrage in Sekunden (15–180) |
| Hinweise für das Modell | `answers.notes` | Ein Hinweis pro Eintrag, z. B. `PV heute = sensor.pv_all_energie_daily in kWh`. Den mitgelieferten Autarkie-Hinweis an eigene Sensoren anpassen |

Die Entitäts-ID des Agenten steht unter **Einstellungen → Sprachassistenten** oder in der Entitätsliste mit dem Präfix `conversation.`.

### 5. Starten

1. Im Reiter **Info** auf **Starten** klicken.
2. **In der Seitenleiste anzeigen** einschalten.
3. Im Reiter **Protokoll** steht nach erfolgreichem Start `ChatHA ready on ingress port 8099`. Fehlt `users.json`, steht dort der Fehler. Server mit einer nicht privaten oder fehlerhaften Adresse überspringt ChatHA und nennt sie dort.
4. ChatHA über die Seitenleiste öffnen, oben rechts den Modus (vorausgewählt: **Modell + HA-Werkzeuge**) und direkt darunter ein Modell wählen.
5. Zum Testen zum Beispiel fragen: „Wie warm ist es im Wohnzimmer?“ Unter der Antwort zeigt „Werkzeugaufrufe“, welche Entitäten gelesen oder geschaltet wurden.

## vLLM anbinden

ChatHA spricht mit jedem Server, der die OpenAI-Chat-API anbietet. An einem laufenden vLLM muss für den Modus „Modell direkt“ nichts geändert werden.

1. Im Reiter **Konfiguration** unter **vLLM und andere OpenAI-kompatible Server** auf **Hinzufügen** klicken. Name zum Beispiel `OpenAI LAN`, Adresse `http://192.168.1.20:8000/v1`. Die Adresse nicht im Abschnitt **Ollama** eintragen, der bleibt ohne Ollama leer.
2. Läuft vLLM mit `--api-key`, den Schlüssel im selben Eintrag bei **API-Schlüssel** eintragen.
3. Speichern und die App neu starten. In der Modellauswahl erscheinen die Modelle als `OpenAI LAN: <Modell-ID>` und, falls eingetragen, die von Ollama.

Für den Modus „Modell + HA-Werkzeuge“ muss vLLM mit Tool-Calling gestartet sein: `--enable-auto-tool-choice` und ein zum Modell passender `--tool-call-parser`, für Qwen 4 laut vLLM-Dokumentation `--tool-call-parser qwen4 --reasoning-parser qwen4`. Welcher Parser zu welchem Modell gehört, steht in der [vLLM-Dokumentation](https://docs.vllm.ai/en/latest/features/tool_calling.html). Fehlt das, meldet ChatHA es bei der ersten Frage in diesem Modus.

Test von einem Rechner im selben Netz, listet die Modelle auf:

```bash
curl http://192.168.1.20:8000/v1/models
```

## Verbindung prüfen

**Im Protokoll:** Nach jedem Start steht im Reiter **Protokoll** für jeden Server entweder `OK` mit den gefundenen Modellen oder `NOT reachable` mit dem Grund.

**Mit `curl`** von einem Rechner im selben Netz, IP und Modellname anpassen. Vorhandene Modelle auflisten:

```bash
curl http://192.168.1.10:11434/api/tags
```

Eine Antwort erzeugen:

```bash
curl http://192.168.1.10:11434/api/chat -d '{"model":"qwen3","stream":false,"messages":[{"role":"user","content":"Antworte nur mit OK."}]}'
```

Tool-Calling prüfen. Klappt es, enthält die Antwort `tool_calls`:

```bash
curl http://192.168.1.10:11434/api/chat -d '{"model":"qwen3","stream":false,"messages":[{"role":"user","content":"Wie warm ist es im Wohnzimmer? Nutze das Werkzeug."}],"tools":[{"type":"function","function":{"name":"get_temperature","description":"Temperatur eines Raums","parameters":{"type":"object","properties":{"room":{"type":"string"}},"required":["room"]}}}]}'
```

Klappt `curl` nur direkt auf dem Ollama-Rechner, lauscht Ollama nur lokal. Dann dort `OLLAMA_HOST=0.0.0.0` setzen und Ollama neu starten.

## Aktualisieren

Bei Installation aus GitHub zeigt Home Assistant neue Versionen automatisch im App-Store an. Bei lokaler Installation die Dateien im Ordner `addons/ki_chat` ersetzen und **Nach Updates suchen** wählen.

Ab Version 2.11.0 ist die Konfiguration in Abschnitte gegliedert. Vorhandene Einstellungen übernimmt ChatHA beim ersten Start nach dem Update. Die Konfiguration deshalb erst nach diesem Start öffnen oder die Seite neu laden. Der frühere Schalter „Modell testen“ entfällt.

Weitere Details zu Datenimport, Speichergrenzen und Chatmodi stehen in [DOCS.md](ki_chat/DOCS.md).
