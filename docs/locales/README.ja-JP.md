# Open Computer Use MCP (v4.0.0) — 日本語クイックスタート

> このパッケージの初期表示言語は **日本語 (`ja-JP`)** です（`package-locale.json` で指定）。`opencomputeruse.exe` 右上の言語メニューからいつでも 9 言語を切り替え可能で、設定は `%LOCALAPPDATA%\OpenComputerUse\` に保存されます。

## 1. クイックスタート（デスクトップコンソール / リモート HTTPS）

1. 本アーカイブを任意の固定フォルダへ展開します。
2. PowerShell で `install.ps1`（または `uv sync --frozen --extra browser --extra ocr --extra capture` + `uv run --no-sync python -m playwright install chromium`）を実行し、`.venv` 環境を準備します。
3. **`opencomputeruse.exe`** を起動し、**セーフ日常**（既定）または **フルアクセス** を選んで **MCP を開始** をクリックします。
4. **URL をコピー** から HTTPS MCP エンドポイントを取得し、Gemini MCP コネクタに設定します。

### ローカル `--stdio` モード（Claude Desktop / Cursor / Codex 対応）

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

ローカル stdio の事前承認は `--stdio --no-bridge` による直接接続のみが対象です。既定の共有ハブ（`--stdio`）では従来の承認が必要です。

## 2. トンネル & OAuth 2.1 設定

- トンネル設定は `.state/` に、**OAuth 2.1 クライアント登録情報（`oauth-clients.json`）、言語設定、更新状態は `%LOCALAPPDATA%\OpenComputerUse\` に永続保存**されます。
- 安全アップデートは `SHA256SUMS.txt` を検証し、既存設定と OAuth 資格情報を保持したまま更新するため再接続は不要です。

## 3. セキュリティ保護

- グローバル緊急停止は安全日常モードでは `Ctrl+Alt+F11`、完全アクセスでは `Esc` です。前景入力中の `Esc` は後続入力を中止しますが、安全日常のグローバル緊急停止とは異なります。 パスワード入力保護、削除確認、ウィンドウリース境界および `data_roots` 制限が常時有効です。

## 4. トラブルシューティング

- **ポート使用中エラー**：既存の `opencomputeruse.exe` や Python プロセスを停止してから再起動してください。
- **更新ログの確認**：`%LOCALAPPDATA%\OpenComputerUse\update.log` を確認してください。

## ドメイン不要拡張モード（Tailscale Funnel）

独自ドメインや VPS がない場合は、Tailscale Funnel を使って固定 HTTPS 公開 URL（`https://<node>.<tailnet>.ts.net/mcp`）を取得できます。

1. この PC に Tailscale をインストールしてサインインします。
2. Tailscale 管理コンソールでこのノードの HTTPS と Funnel を有効にします。
3. `opencomputeruse.exe` でローカルサービスを起動し、「ドメイン不要拡張モード（Tailscale Funnel）」を有効にして URL をコピーします。

## 実際のタブの拡張機能 · ブリッジ未接続

モードとブラウザーを選択し、サイトを保存して Native Host を登録します。`extension` フォルダーを読み込み、サービスを再起動します。接続後にコードを入力してください。対応する読み取り許可は再利用できます。クリックは毎回確認が必要です。タブを閉じたら再度ペアリングしてください。

`tool_profile = "gemini_v1_real_tab"` · `real_tab_allowed_origins = ["https://example.com"]` · Native Host

## Sidekick：ネイティブ ACP（実験的）

ローカルモデル接続で ACP を選択します。OCU は対応するローカル CLI または既知の Node エントリーポイントを読み取り専用で検索し、エージェントを起動しません。候補が1つならパスを自動入力し、複数なら選択、見つからなければ手動で指定します。検出はログイン、接続、許可を意味しません。明示的な確認と接続テストが必要です。
