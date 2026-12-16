# ChatHA

ChatHA ist eine eigenständige Home-Assistant-App. Du kannst direkt im Chat zwischen einem Home-Assistant-Agenten mit HA-MCP und Ollama wechseln. Der direkte Modus bietet Modellwahl, Streaming und Tokenstatistiken.

## Installation

- Als lokale App den Ordner `ki_chat` in die Home-Assistant-Freigabe `addons` kopieren. Danach im App-Store nach Updates suchen und ChatHA installieren.
- Bei Installation aus GitHub die Repository-Adresse im Home-Assistant-App-Store hinzufügen. Der Store liest das veröffentlichte Repository ein.
- Vor dem ersten Start im öffentlichen Konfigurationsordner der installierten App eine `users.json` mit einer JSON-Liste der zulässigen HA-Administrator-IDs anlegen. Bei lokaler Installation lautet der Ordner `addon_configs/local_ki_chat`.
- In der App-Konfiguration die private IPv4-Adresse des eigenen Ollama-Servers und die Entitäts-ID des gewünschten HA-Konversationsagenten eintragen. Für den HA-MCP-Modus braucht dieser Agent die entsprechenden Werkzeuge.
- ChatHA starten und bei Bedarf in der Seitenleiste anzeigen.

Die Update- und Importanleitung sowie die Speichergrenzen stehen in [DOCS.md](ki_chat/DOCS.md).
