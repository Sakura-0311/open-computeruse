# Open Computer Use MCP (v4.0.0) — Guida rapida

> Lingua predefinita di questo pacchetto: **Italiano (`it-IT`)** impostata in `package-locale.json`. Puoi cambiare lingua in qualsiasi momento dal menu in alto a destra in `opencomputeruse.exe`; la scelta viene salvata in `%LOCALAPPDATA%\OpenComputerUse\`.

## 1. Avvio rapido (Console Desktop & HTTPS remoto)

1. Estrai l'archivio in una cartella permanente.
2. Esegui `install.ps1` in PowerShell per preparare `.venv` (oppure `uv sync --frozen --extra browser --extra ocr --extra capture` + `uv run --no-sync python -m playwright install chromium`).
3. Avvia **`opencomputeruse.exe`**, seleziona **Uso sicuro** (predefinito) o **Accesso completo** e clicca su **Avvia MCP**.
4. Clicca su **Copia URL** e incolla l'endpoint HTTPS nella configurazione MCP di Gemini.

### Modalità locale `--stdio` (Claude Desktop / Cursor / Codex)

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

Le preautorizzazioni stdio locali valgono solo per la connessione diretta con `--stdio --no-bridge`; l'hub condiviso predefinito (`--stdio`) usa ancora l'approvazione normale.

## 2. Tunnel e OAuth 2.1

- I dati del tunnel restano in `.state/`, mentre **i client OAuth 2.1 (`oauth-clients.json`), la lingua UI e lo stato degli aggiornamenti persistono in `%LOCALAPPDATA%\OpenComputerUse\`**.
- Gli aggiornamenti verificano `SHA256SUMS.txt` preservando configurazioni e credenziali OAuth esistenti.

## 3. Protezioni di sicurezza

- Arresto d’emergenza globale: `Ctrl+Alt+F11` in modalità quotidiana sicura, `Esc` in accesso completo. Durante l’input in primo piano `Esc` interrompe gli input successivi, ma non sostituisce l’arresto globale della modalità sicura.
- Restano sempre attivi protezione campi password, conferma eliminazioni, lease delle finestre e limiti `data_roots`.

## 4. Risoluzione dei problemi

- **Porta occupata**: assicurati che non vi siano altre istanze di `opencomputeruse.exe` attive in background.
- **Log aggiornamenti**: controlla `%LOCALAPPDATA%\OpenComputerUse\update.log`.

## Modalità estensione senza dominio (Tailscale Funnel)

Senza dominio o VPS, Tailscale Funnel fornisce un indirizzo HTTPS pubblico fisso (`https://<node>.<tailnet>.ts.net/mcp`):

1. Installa e accedi a Tailscale su questo PC.
2. Abilita HTTPS e Funnel per questo nodo nella console Tailscale.
3. Avvia il servizio locale in `opencomputeruse.exe`, attiva **Modalità estensione senza dominio (Tailscale Funnel)** e copia l’URL.

## Estensione per schede reali · Ponte disconnesso

Scegli modalità e browser, salva i siti, registra Native Host, carica la cartella `extension` e riavvia il servizio. Attendi la connessione prima di inserire il codice. Puoi riutilizzare le autorizzazioni di lettura valide. Conferma ogni clic. Ripeti l’abbinamento dopo la chiusura della scheda.

`tool_profile = "gemini_v1_real_tab"` · `real_tab_allowed_origins = ["https://example.com"]` · Native Host

## Sidekick: ACP nativo (sperimentale)

Apri la connessione al modello locale e scegli ACP. OCU cerca in sola lettura le CLI locali idonee e i punti di ingresso Node noti, senza avviare agenti. Un solo candidato può compilare il percorso; scegli tra più candidati o indica il percorso manualmente. Il rilevamento non equivale ad accesso, connessione o autorizzazione. Conferma esplicita e test di connessione sono ancora necessari.
