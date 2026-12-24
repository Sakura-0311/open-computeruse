# Open Computer Use MCP (v4.0.0) — 繁體中文使用指南

> 本壓縮檔預設介面語言為 **繁體中文 (`zh-TW`)**（由同目錄 `package-locale.json` 指定）。您亦可隨時在 `opencomputeruse.exe` 頂部語言下拉選單切換至其他語言，偏好會儲存在 `%LOCALAPPDATA%\OpenComputerUse\`。

## 1. 快速啟動（桌面控制台 + 遠端 HTTPS 模式）

1. 將壓縮檔解壓縮至固定目錄。
2. 以 PowerShell 執行 `install.ps1` 初始化 `.venv` 環境（或執行 `uv sync --frozen --extra browser --extra ocr --extra capture` + `uv run --no-sync python -m playwright install chromium`）。
3. 啟動 **`opencomputeruse.exe`**，選擇 **安全日常**（預設）或 **完全存取** 模式，點擊 **啟動 MCP**。
4. 點擊 **複製位址** 取得 HTTPS MCP 網址並貼上至 Gemini MCP 設定。

### 本機 `--stdio` 模式（適用於 Claude Desktop / Cursor / Codex）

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

本機 stdio 預先授權只適用於使用 `--stdio --no-bridge` 的獨立直連；預設共用中樞（`--stdio`）仍使用原本的審批流程。

## 2. 公網通道與 OAuth 2.1 設定

- 通道與加密網址設定存放於 `.state/`；**OAuth 2.1 動態用戶端記錄（`oauth-clients.json`）、語言偏好與更新狀態持久化儲存於 `%LOCALAPPDATA%\OpenComputerUse\`**。
- 熱更新流程會驗證 `SHA256SUMS.txt` 並自動保留既有設定與 OAuth 憑證，升級後無需重建 MCP 連線。

## 3. 安全機制

- 安全日常全域急停使用 `Ctrl+Alt+F11`，完全存取使用 `Esc`；前景操作時 `Esc` 可中止後續輸入，但不能取代安全日常全域急停。 密碼框保護、刪除確認與視窗 Lease 綁定始終啟用。
- **完全存取模式** 需在非系統管理員權限與 Windows Console Host 下執行，檔案存取仍受 `data_roots` 限制。

## 4. 常見疑難排解

- **連接埠被佔用**：確認是否已有其他 `opencomputeruse.exe` 或背景啟動器在執行，先停止後再啟動。
- **更新與日誌**：請檢查 `%LOCALAPPDATA%\OpenComputerUse\update.log`。

## 無網域擴充模式（Tailscale Funnel）

沒有自備網域與 VPS 時，可透過 Tailscale Funnel 取得固定 HTTPS 公網位址（`https://<node>.<tailnet>.ts.net/mcp`）：

1. 在本機安裝並登入 Tailscale 用戶端。
2. 在 Tailscale 管理後台為目前節點啟用 HTTPS 與 Funnel 權限。
3. 啟動 `opencomputeruse.exe` 本地服務後，於「無網域擴充模式（Tailscale Funnel）」卡片點擊開啟並複製接入位址。

## 實際分頁擴充功能 · 橋接已中斷

選擇目前模式和瀏覽器，儲存網站清單，註冊 Native Host，載入 `extension` 資料夾並重新啟動服務。未連線時無需輸入配對碼。可沿用既有授權，點擊網頁按鈕仍須逐次確認。關閉分頁後請重新配對。

`tool_profile = "gemini_v1_real_tab"` · `real_tab_allowed_origins = ["https://example.com"]` · Native Host

## 伴行：原生 ACP（實驗性）

開啟本機模型連線並選擇 ACP。OCU 以唯讀方式尋找合規的本機 CLI 或已知 Node 入口，不會啟動 Agent。單一候選可自動填入路徑，多個候選請主動選擇，未找到則手動瀏覽。偵測不代表已登入、已連線或已授權；仍需明確確認及連線測試。
