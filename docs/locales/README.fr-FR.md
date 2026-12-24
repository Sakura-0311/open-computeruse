# Open Computer Use MCP (v4.0.0) — Guide de démarrage rapide

> Langue par défaut de cette archive : **Français (`fr-FR`)** via `package-locale.json`. Vous pouvez changer de langue à tout moment depuis le menu déroulant en haut à droite de `opencomputeruse.exe` ; la préférence est conservée dans `%LOCALAPPDATA%\OpenComputerUse\`.

## 1. Démarrage rapide (Console Windows & HTTPS distant)

1. Extrayez l'archive dans un dossier permanent.
2. Exécutez `install.ps1` dans PowerShell pour initialiser `.venv` (ou lancez `uv sync --frozen --extra browser --extra ocr --extra capture` + `uv run --no-sync python -m playwright install chromium`).
3. Lancez **`opencomputeruse.exe`**, choisissez **Quotidien sûr** (défaut) ou **Accès complet**, puis cliquez sur **Démarrer MCP**.
4. Cliquez sur **Copier** pour récupérer l'URL HTTPS MCP et l'ajouter à votre connecteur Gemini.

### Mode local `--stdio` (Claude Desktop / Cursor / Codex)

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

Les préautorisations stdio locales s'appliquent uniquement à la connexion directe avec `--stdio --no-bridge` ; le hub partagé par défaut (`--stdio`) conserve l'approbation normale.

## 2. Tunnel public & OAuth 2.1

- La configuration du tunnel reste dans `.state/`, tandis que **les clients OAuth 2.1 (`oauth-clients.json`), la langue d'interface et l'état de mise à jour sont persistés dans `%LOCALAPPDATA%\OpenComputerUse\`**.
- La mise à jour à chaud vérifie `SHA256SUMS.txt` et préserve intégralement vos paramètres et identifiants OAuth sans aucune reconfiguration.

## 3. Garde-fous de sécurité

- Arrêt d’urgence global : `Ctrl+Alt+F11` en mode quotidien sécurisé, `Esc` en accès complet. Pendant une saisie au premier plan, `Esc` interrompt les saisies suivantes, mais ne remplace pas l’arrêt global du mode sécurisé.
- La liaison de fenêtre, le blocage des champs mot de passe, la confirmation de suppression et les limites `data_roots` restent actifs.

## 4. Dépannage

- **Port occupé** : Vérifiez qu'aucune autre instance de `opencomputeruse.exe` ne tourne déjà en arrière-plan.
- **Journaux de mise à jour** : Consultez `%LOCALAPPDATA%\OpenComputerUse\update.log`.

## Mode extension sans domaine (Tailscale Funnel)

Sans domaine ni VPS, Tailscale Funnel fournit une URL HTTPS publique fixe (`https://<node>.<tailnet>.ts.net/mcp`) :

1. Installez et connectez Tailscale sur ce PC.
2. Activez HTTPS et Funnel pour ce nœud dans la console Tailscale.
3. Démarrez le service local dans `opencomputeruse.exe`, activez **Mode extension sans domaine (Tailscale Funnel)** puis copiez l’URL.

## Extension pour les onglets réels · Pont déconnecté

Sélectionnez le mode et le navigateur, enregistrez les sites et Native Host, chargez le dossier `extension` puis redémarrez le service. Attendez la connexion avant de saisir un code. Les autorisations de lecture compatibles restent valables. Confirmez chaque clic. Renouvelez l’association après la fermeture de l’onglet.

`tool_profile = "gemini_v1_real_tab"` · `real_tab_allowed_origins = ["https://example.com"]` · Native Host

## Sidekick : ACP natif (expérimental)

Ouvrez la connexion au modèle local et choisissez ACP. OCU recherche en lecture seule les CLI locales admissibles et les points d'entrée Node connus, sans démarrer d'agent. Un candidat unique peut remplir le chemin ; sélectionnez-le s'il y en a plusieurs, ou indiquez un chemin manuellement. La détection ne signifie ni connexion, ni authentification, ni autorisation. La confirmation explicite et le test restent nécessaires.
