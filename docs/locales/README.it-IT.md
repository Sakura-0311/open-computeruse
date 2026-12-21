# Open Computer Use MCP (v3.7.0) — Guida rapida

> Lingua predefinita di questo pacchetto: **Italiano (`it-IT`)** impostata in `package-locale.json`. Puoi cambiare lingua in qualsiasi momento dal menu in alto a destra in `Open Computer Use.exe`; la scelta viene salvata in `%LOCALAPPDATA%\OpenComputerUse\`.

## 1. Avvio rapido (Console Desktop & HTTPS remoto)

1. Estrai l'archivio in una cartella permanente.
2. Esegui `install.ps1` in PowerShell per preparare `.venv` (oppure `uv sync`).
3. Avvia **`Open Computer Use.exe`**, seleziona **Uso sicuro** (predefinito) o **Accesso completo** e clicca su **Avvia MCP**.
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

## 2. Tunnel e OAuth 2.1

- I dati del tunnel restano in `.state/`, mentre **i client OAuth 2.1 (`oauth-clients.json`), la lingua UI e lo stato degli aggiornamenti persistono in `%LOCALAPPDATA%\OpenComputerUse\`**.
- Gli aggiornamenti verificano `SHA256SUMS.txt` preservando configurazioni e credenziali OAuth esistenti.

## 3. Protezioni di sicurezza

- Premi `Esc` in qualsiasi momento per l'arresto d'emergenza immediato.
- Restano sempre attivi protezione campi password, conferma eliminazioni, lease delle finestre e limiti `data_roots`.

## 4. Risoluzione dei problemi

- **Porta occupata**: assicurati che non vi siano altre istanze di `Open Computer Use.exe` attive in background.
- **Log aggiornamenti**: controlla `%LOCALAPPDATA%\OpenComputerUse\update.log`.

## Modalità estensione senza dominio (Tailscale Funnel)

Senza dominio o VPS, Tailscale Funnel fornisce un indirizzo HTTPS pubblico fisso (`https://<node>.<tailnet>.ts.net/mcp`):

1. Installa e accedi a Tailscale su questo PC.
2. Abilita HTTPS e Funnel per questo nodo nella console Tailscale.
3. Avvia il servizio locale in `Open Computer Use.exe`, attiva **Modalità estensione senza dominio (Tailscale Funnel)** e copia l’URL.

## Estensione per schede reali · Ponte disconnesso

Scegli modalità e browser, salva i siti, registra Native Host, carica la cartella `extension` e riavvia il servizio. Attendi la connessione prima di inserire il codice. Puoi riutilizzare le autorizzazioni di lettura valide. Conferma ogni clic. Ripeti l’abbinamento dopo la chiusura della scheda.

`tool_profile = "gemini_v1_real_tab"` · `real_tab_allowed_origins = ["https://example.com"]` · Native Host
