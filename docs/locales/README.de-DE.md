# Open Computer Use MCP (v4.0.0) — Schnellstartanleitung

> Standardsprache dieses Pakets: **Deutsch (`de-DE`)** über `package-locale.json`. Sie können die Sprache jederzeit oben rechts in `opencomputeruse.exe` wechseln; Ihre Auswahl wird unter `%LOCALAPPDATA%\OpenComputerUse\` gespeichert.

## 1. Schnellstart (Desktop-Konsole & Remote-HTTPS)

1. Entpacken Sie das Archiv in ein dauerhaftes Verzeichnis.
2. Führen Sie `install.ps1` in PowerShell aus (oder `uv sync --frozen --extra browser --extra ocr --extra capture` + `uv run --no-sync python -m playwright install chromium`), um `.venv` einzurichten.
3. Starten Sie **`opencomputeruse.exe`**, wählen Sie **Sicherer Alltag** (Standard) oder **Vollzugriff** und klicken Sie auf **MCP starten**.
4. Klicken Sie auf **URL kopieren** und fügen Sie den HTTPS-Endpunkt in Gemini ein.

### Lokaler `--stdio`-Modus (Claude Desktop / Cursor / Codex)

```json
{
  "mcpServers": {
    "open-computeruse": {
      "command": "open-computeruse",
      "args": ["--stdio"]
    }
  }
}
```

Lokale stdio-Vorabgenehmigungen gelten nur für die direkte Verbindung mit `--stdio --no-bridge`; der standardmäßige gemeinsame Hub (`--stdio`) verwendet weiterhin die normale Genehmigung.

## 2. Tunnel & OAuth 2.1

- Tunnel-Daten liegen unter `.state/`, während **OAuth-2.1-Clients (`oauth-clients.json`), Sprachpräferenz und Update-Status dauerhaft in `%LOCALAPPDATA%\OpenComputerUse\` gesichert werden**.
- Sichere Updates prüfen `SHA256SUMS.txt` und überschreiben niemals Benutzerdaten oder OAuth-Zugänge.

## 3. Sicherheitsgrenzen

- Globaler Not-Aus: `Ctrl+Alt+F11` im sicheren Alltag, `Esc` bei Vollzugriff. Während der Vordergrundeingabe stoppt `Esc` weitere Eingaben, ersetzt aber nicht den globalen Not-Aus im sicheren Alltag.
- Fenster-Leasing, Passwortfeldschutz, Löschbestätigungen und `data_roots`-Grenzen bleiben durchgängig aktiv.

## 4. Fehlerbehebung

- **Port belegt**: Beenden Sie vorab laufende `opencomputeruse.exe`- oder Python-Prozesse.
- **Update-Protokoll**: Siehe `%LOCALAPPDATA%\OpenComputerUse\update.log`.

## Domainloser Erweiterungsmodus (Tailscale Funnel)

Ohne eigene Domain oder VPS erhalten Sie über Tailscale Funnel eine feste öffentliche HTTPS-URL (`https://<node>.<tailnet>.ts.net/mcp`):

1. Installieren und melden Sie Tailscale auf diesem PC an.
2. Aktivieren Sie HTTPS und Funnel für diesen Knoten in der Tailscale-Adminkonsole.
3. Starten Sie den lokalen Dienst in `opencomputeruse.exe`, aktivieren Sie **Domainloser Erweiterungsmodus (Tailscale Funnel)** und kopieren Sie die URL.

## Erweiterung für echte Tabs · Brücke getrennt

Modus und Browser auswählen, Websites speichern, Native Host registrieren, Ordner `extension` laden und Dienst neu starten. Den Code erst nach der Verbindung eingeben. Passende Leserechte bleiben gültig. Jeden Klick einzeln bestätigen. Nach dem Schließen des Tabs erneut koppeln.

`tool_profile = "gemini_v1_real_tab"` · `real_tab_allowed_origins = ["https://example.com"]` · Native Host

## Sidekick: natives ACP (experimentell)

Öffnen Sie die lokale Modellverbindung und wählen Sie ACP. OCU sucht schreibgeschützt nach geeigneten lokalen CLIs oder bekannten Node-Einstiegspunkten, ohne Agenten zu starten. Bei einem Treffer kann der Pfad ausgefüllt werden; wählen Sie bei mehreren Treffern selbst oder geben Sie den Pfad manuell an. Erkennung bedeutet weder Anmeldung noch Verbindung oder Berechtigung. Explizite Bestätigung und Verbindungstest sind weiterhin erforderlich.
