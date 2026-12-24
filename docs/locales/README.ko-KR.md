# Open Computer Use MCP (v4.0.0) — 한국어 빠른 시작

> 이 배포 패키지의 기본 UI 언어는 **한국어 (`ko-KR`)**입니다(`package-locale.json` 참조). `opencomputeruse.exe` 우측 상단 드롭다운에서 언제든 9개 언어로 전환할 수 있으며, 설정은 `%LOCALAPPDATA%\OpenComputerUse\`에 저장됩니다.

## 1. 빠른 시작 (데스크톱 콘솔 & 원격 HTTPS)

1. 압축 파일을 영구 폴더에 압축 해제합니다.
2. PowerShell에서 `install.ps1`(또는 `uv sync --frozen --extra browser --extra ocr --extra capture` + `uv run --no-sync python -m playwright install chromium`)을 실행하여 `.venv` 환경을 준비합니다.
3. **`opencomputeruse.exe`**를 실행하고 **안전 일상**(기본값) 또는 **전체 액세스** 모드를 선택한 후 **MCP 시작**을 클릭합니다.
4. **주소 복사**를 눌러 HTTPS MCP URL을 Gemini MCP 커넥터에 붙여넣습니다.

### 로컬 `--stdio` 모드 (Claude Desktop / Cursor / Codex)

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

로컬 stdio 사전 승인은 `--stdio --no-bridge` 직접 연결에만 적용됩니다. 기본 공유 허브(`--stdio`)는 기존 승인 절차를 사용합니다.

## 2. 터널 및 OAuth 2.1 구성

- 터널 구성은 `.state/`에 저장되며, **OAuth 2.1 동적 클라이언트 기록(`oauth-clients.json`), 언어 기본 설정 및 업데이트 상태는 `%LOCALAPPDATA%\OpenComputerUse\`에 영구 보존**됩니다.
- 자동 업데이트 시 `SHA256SUMS.txt`를 검증하고 사용자 설정과 OAuth 자격 증명을 그대로 유지하므로 클라이언트를 다시 연결할 필요가 없습니다.

## 3. 보안 가드레일

- 전역 긴급 중지는 안전 일상 모드에서 `Ctrl+Alt+F11`, 전체 액세스에서 `Esc`입니다. 전경 입력 중 `Esc`는 후속 입력을 중단하지만 안전 일상의 전역 긴급 중지를 대체하지 않습니다. 암호 필드 보호, 삭제 확인, 창 바인딩 및 `data_roots` 경계가 항상 적용됩니다.

## 4. 문제 해결

- **포트 사용 중**: 이미 실행 중인 `opencomputeruse.exe` 또는 백엔드 프로세스를 종료한 후 다시 시도하세요.
- **업데이트 로그**: `%LOCALAPPDATA%\OpenComputerUse\update.log`를 확인하세요.

## 도메인 없는 확장 모드(Tailscale Funnel)

자체 도메인이나 VPS가 없다면 Tailscale Funnel로 고정 HTTPS 공용 주소(`https://<node>.<tailnet>.ts.net/mcp`)를 사용할 수 있습니다.

1. 이 PC에 Tailscale을 설치하고 로그인합니다.
2. Tailscale 관리 콘솔에서 이 노드의 HTTPS 및 Funnel을 활성화합니다.
3. `opencomputeruse.exe`에서 로컬 서비스를 시작한 뒤 **도메인 없는 확장 모드(Tailscale Funnel)**를 켜고 주소를 복사합니다.

## 실제 탭 확장 프로그램 · 브리지 연결 끊김

모드와 브라우저를 선택하고 사이트를 저장한 뒤 Native Host를 등록하세요. `extension` 폴더를 로드하고 서비스를 다시 시작하세요. 연결된 후 코드를 입력하세요. 일치하는 읽기 권한은 재사용되며 클릭마다 확인이 필요합니다. 탭을 닫으면 다시 페어링하세요.

`tool_profile = "gemini_v1_real_tab"` · `real_tab_allowed_origins = ["https://example.com"]` · Native Host

## Sidekick: 네이티브 ACP(실험 기능)

로컬 모델 연결에서 ACP를 선택하세요. OCU는 적격 로컬 CLI 또는 알려진 Node 진입점을 읽기 전용으로 찾아 에이전트를 실행하지 않습니다. 후보가 하나면 경로를 채우고 여러 개면 선택하며 없으면 직접 지정하세요. 탐지는 로그인, 연결 또는 권한 부여를 의미하지 않습니다. 명시적 확인과 연결 테스트가 필요합니다.
