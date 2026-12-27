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

| Option | Bedeutung |
| --- | --- |
| `ollama_host` | Private IPv4-Adresse des Ollama-Servers |
| `ollama_port` | Port von Ollama, normalerweise `11434` |
| `openai_servers` | OpenAI-kompatible Server wie vLLM, einer pro Eintrag: Name und Adresse, z. B. `OpenAI LAN http://192.168.1.20:8000/v1`. Siehe [vLLM anbinden](#vllm-anbinden) |
| `openai_api_key` | Nur nötig, wenn vLLM mit `--api-key` läuft. Gilt für alle Server aus `openai_servers` |
| `timeout` | Maximale Wartezeit pro Anfrage in Sekunden (15–180) |
| `ha_mcp_agent` | Nur für HA-MCP: Entitäts-ID des Konversationsagenten, z. B. `conversation.home_assistant` |
| `ha_tool_actions` | `true`: Im Werkzeug-Modus darf das Modell Geräte schalten. `false`: nur lesen |
| `ha_tool_edit_automations` | `true`: Das Modell darf Änderungen an Automationen vorschlagen. Gespeichert wird erst nach Klick auf **Übernehmen**. Standard: `false` |
| `model_test` | `true`: Testet beim Start das Modell aus `test_model`. Standard: `false` |
| `test_model` | Name des zu testenden Modells wie in der Modellauswahl, z. B. `qwen4:35b-a3b`. Bei vLLM reicht die Modell-ID |
| `model_notes` | Hinweise für das Modell, einer pro Eintrag, z. B. `PV heute = sensor.pv_all_energie_daily in kWh`. Den mitgelieferten Autarkie-Hinweis an eigene Sensoren anpassen |

Die Entitäts-ID des Agenten steht unter **Einstellungen → Sprachassistenten** oder in der Entitätsliste mit dem Präfix `conversation.`.

### 5. Starten

1. Im Reiter **Info** auf **Starten** klicken.
2. **In der Seitenleiste anzeigen** einschalten.
3. Im Reiter **Protokoll** steht nach erfolgreichem Start `ChatHA ready on ingress port 8099`. Fehlt `users.json` oder ist die Ollama-Adresse nicht privat, steht dort der Fehler.
4. ChatHA über die Seitenleiste öffnen, oben rechts den Modus (vorausgewählt: **Modell + HA-Werkzeuge**) und direkt darunter ein Modell wählen.
5. Zum Testen zum Beispiel fragen: „Wie warm ist es im Wohnzimmer?“ Unter der Antwort zeigt „Werkzeugaufrufe“, welche Entitäten gelesen oder geschaltet wurden.

## vLLM anbinden

ChatHA spricht mit jedem Server, der die OpenAI-Chat-API anbietet. An einem laufenden vLLM muss für den Modus „Modell direkt“ nichts geändert werden.

1. Im Reiter **Konfiguration** unter **OpenAI-kompatible Server (vLLM)** einen Eintrag anlegen: `OpenAI LAN http://192.168.1.20:8000/v1`. Alles vor der Adresse ist der angezeigte Name.
2. Läuft vLLM mit `--api-key`, den Schlüssel bei `openai_api_key` eintragen.
3. Speichern und die App neu starten. In der Modellauswahl erscheinen die Modelle als `OpenAI LAN: <Modell-ID>`, zusätzlich zu denen von Ollama.

Für den Modus „Modell + HA-Werkzeuge“ muss vLLM mit Tool-Calling gestartet sein: `--enable-auto-tool-choice` und ein zum Modell passender `--tool-call-parser`, für Qwen 4 laut vLLM-Dokumentation `--tool-call-parser qwen4 --reasoning-parser qwen4`. Welcher Parser zu welchem Modell gehört, steht in der [vLLM-Dokumentation](https://docs.vllm.ai/en/latest/features/tool_calling.html). Der **Modelltest** unten zeigt, ob es klappt.

Test von einem Rechner im selben Netz, listet die Modelle auf:

```bash
curl http://192.168.1.20:8000/v1/models
```

## Modell testen

**In der App-Konfiguration:**

1. Im Reiter **Konfiguration** den Schalter **Modell testen** einschalten und bei **Zu testendes Modell** den genauen Modellnamen eintragen.
2. Speichern und die App neu starten.
3. Das Ergebnis erscheint als Benachrichtigung in Home Assistant und im Reiter **Protokoll**. Geprüft werden Server, Modell, Antwort, Tool-Calling und Home-Assistant-API.
4. Den Schalter wieder ausschalten, sonst läuft der Test bei jedem Start.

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

Weitere Details zu Datenimport, Speichergrenzen und Chatmodi stehen in [DOCS.md](ki_chat/DOCS.md).
