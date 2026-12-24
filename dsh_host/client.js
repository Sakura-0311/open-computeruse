/* DSH 0.1.7-alpha.1 / 0.3.0-rc.3 client closure-factory artifact.
 * Official shared client form: packages/client/tsdown.client.ts.
 * This UI is guidance only. No Host Remote, fetch, process, browser automation,
 * download or installation action is registered. The independent Windows
 * installer performs local detection and explicit native confirmation.
 */
window.__ModuleLoader__.load({
  id: 'dsh-sidekick',
  factory: (require) => {
    const React = require('react')
    const h = React.createElement
    const NS = 'dshSidekick.installGuide'
    const command = '.\\Install-OCU.cmd'
    const en = {
      tab: 'dsh-Sidekick setup',
      title: 'Download or install OpenComputerUse',
      explanation: 'dsh-Sidekick does not install OpenComputerUse automatically. Installation is a separate local Windows action.',
      step1: 'Locate the trusted dsh-Sidekick package, or extract its official package. Open the folder containing install-ocu.ps1. Do not run a script from an unrelated folder.',
      step2: 'In that trusted package folder, double-click Install-OCU.cmd. Alternatively, type powershell in File Explorer\'s address bar, press Enter, and run the command below.',
      step3: "The local Windows helper checks common installation locations. If OCU or the target directory already exists, it stops without overwriting. Otherwise it asks for confirmation before downloading and again before launching the verified package.",
      commandLabel: 'Local PowerShell command',
      copy: 'Copy command',
      copied: 'Command copied. Nothing has been installed.',
      copyManual: 'Clipboard unavailable. Select and copy the command above manually.',
      existingTitle: 'Already installed?',
      existing: 'Open the OpenComputerUse console, go to Local Model Connection, and select dsh-Sidekick Host (experimental). Review and explicitly approve the scoped connection. Its installer and the DSH bridge are separate permissions.',
      privacy: 'This page does not read your local installation, credentials, paths or version. It does not contact a model or run a command. If this browser is remote, use the computer that owns the DSH installation.',
      repository:'Official GitHub project and downloads', featuresTitle:'What is available after connection?',
      features:'dsh-Sidekick provides only the native DSH planning/local ASR bridge and installation guidance. OpenComputerUse provides the desktop capsule, voice subtitles and interruption, computer/MCP actions, authorization gates, browser and public tunnels. Features follow the OCU settings and approvals.',language:'Display language',
    }
    const zh = {
      tab: 'dsh-Sidekick 安装指引',
      title: '下载或安装 OpenComputerUse',
      explanation: 'dsh-Sidekick 不会自动安装 OpenComputerUse。安装是独立的 Windows 本机操作。',
      step1: '找到可信的 dsh-Sidekick 插件包，或解压官方提供的插件包。打开包含 install-ocu.ps1 的文件夹，不要在无关目录中运行脚本。',
      step2: '在可信插件包目录中双击 Install-OCU.cmd。也可以在资源管理器地址栏输入 powershell 并按回车，运行下方命令。',
      step3: "本机 Windows 安装助手检查常见安装位置；发现已有 OCU 或目标目录时停止，不覆盖。否则下载前明确确认，校验后启动前再次确认。",
      commandLabel: '本机 PowerShell 命令',
      copy: '复制命令',
      copied: '命令已复制，未执行任何安装。',
      copyManual: '无法访问剪贴板，请手动选中并复制上方命令。',
      existingTitle: '已经安装？',
      existing: '打开 OpenComputerUse 控制台，进入“本地模型连接”，选择 dsh-Sidekick Host（实验性），阅读并明确批准范围授权。安装和 DSH 桥接是两项独立权限。',
      privacy: '本页不读取本机安装、凭据、路径或版本，不调用模型，不运行命令。若你正在通过远程浏览器访问，请在 DSH 所在的 Windows 电脑上操作。',
      repository:'GitHub 官方项目与下载', featuresTitle:'连接后可以使用什么？',
      features:'dsh-Sidekick 仅提供 DSH 原生规划／本地 ASR 桥接及安装引导。联装 OpenComputerUse 后，OCU 提供桌面胶囊、语音字幕与打断、电脑／MCP 操作、授权门、浏览器及公网隧道；各项功能遵循 OCU 本体的设置及授权。',language:'界面语言',
    }
    const dictionaries = {en,zh,...{
  "zh-tw": {
    "tab": "dsh-Sidekick 安裝指引",
    "title": "下載或安裝 OpenComputerUse",
    "explanation": "dsh-Sidekick 不會自動安裝 OpenComputerUse；安裝是獨立的 Windows 本機操作。",
    "step1": "找到可信的 dsh-Sidekick 外掛套件，或解壓官方提供的套件，開啟含 install-ocu.ps1 的資料夾。勿在不相關目錄執行腳本。",
    "step2": "在可信外掛套件資料夾中按兩下 Install-OCU.cmd。也可在檔案總管位址列輸入 powershell、按 Enter，再執行下方命令。",
    step3: "本機 Windows 安裝助手會檢查常見安裝位置；發現已有 OCU 或目標資料夾時停止，不覆蓋。否則下載前明確確認，驗證後啟動前再次確認。",
    "commandLabel": "本機 PowerShell 命令",
    "copy": "複製命令",
    "copied": "命令已複製，未執行安裝。",
    "copyManual": "無法使用剪貼簿，請手動選取並複製上方命令。",
    "existingTitle": "已安裝？",
    "existing": "開啟 OpenComputerUse 主控台，進入本機模型連線，選擇 dsh-Sidekick Host（實驗性），閱讀並明確批准範圍授權。安裝和 DSH 橋接是獨立權限。",
    "privacy": "本頁不讀取安裝、憑證、路徑或版本，不呼叫模型，也不執行命令。遠端瀏覽時請在 DSH 所在的 Windows 電腦操作。",
    "repository": "GitHub 官方專案與下載",
    "featuresTitle": "連線後可使用什麼？",
    "features": "dsh-Sidekick 僅提供 DSH 原生規劃／本機 ASR 橋接及安裝引導。聯裝 OpenComputerUse 後，OCU 提供桌面膠囊、語音字幕與打斷、電腦／MCP 操作、授權門、瀏覽器及公網隧道。各功能須依 OCU 本身開關與授權使用。",
    "language": "介面語言"
  },
  "ja": {
    "tab": "dsh-Sidekick インストール案内",
    "title": "OpenComputerUse のダウンロード・インストール",
    "explanation": "dsh-Sidekick は OpenComputerUse を自動インストールしません。別途 Windows 本体で操作します。",
    "step1": "信頼できる dsh-Sidekick パッケージ、または公式配布パッケージを展開し、install-ocu.ps1 のあるフォルダーを開いてください。無関係な場所からスクリプトを実行しないでください。",
    "step2": "信頼できるパッケージフォルダー内の Install-OCU.cmd をダブルクリックしてください。またはエクスプローラーのアドレスバーに powershell と入力し、Enter を押して下のコマンドを実行します。",
    step3: "Windows のローカルセットアップは一般的なインストール場所を確認し、既存の OCU または対象フォルダーがあれば上書きせず停止します。なければダウンロード前と検証済みパッケージの起動前に確認します。",
    "commandLabel": "ローカル PowerShell コマンド",
    "copy": "コマンドをコピー",
    "copied": "コピー済み。インストールしていません。",
    "copyManual": "クリップボードが使えません。上のコマンドを手動でコピーしてください。",
    "existingTitle": "インストール済みの場合",
    "existing": "OpenComputerUse コンソールのローカルモデル接続で dsh-Sidekick Host（実験的）を選択し、権限範囲を明示的に承認してください。インストールと DSH 接続は別々の許可です。",
    "privacy": "このページはインストール情報、認証情報、パス、バージョンを読み取らず、モデルもコマンドも実行しません。リモートブラウザーの場合は DSH が動く Windows PC で操作してください。",
    "repository": "公式 GitHub プロジェクト・ダウンロード",
    "featuresTitle": "接続後に使える機能",
    "features": "dsh-Sidekick が提供するのは DSH ネイティブ計画・ローカル ASR ブリッジとインストール案内のみです。OpenComputerUse はデスクトップカプセル、音声字幕と中断、PC/MCP 操作、認可ゲート、ブラウザー、公開トンネルを提供します。各機能は OCU の設定と許可に従います。",
    "language": "表示言語"
  },
  "ko": {
    "tab": "dsh-Sidekick 설치 안내",
    "title": "OpenComputerUse 다운로드 및 설치",
    "explanation": "dsh-Sidekick은 OpenComputerUse를 자동 설치하지 않습니다. Windows에서 별도의 로컬 작업이 필요합니다.",
    "step1": "신뢰할 수 있는 dsh-Sidekick 패키지 또는 공식 배포 파일을 압축 해제하고 install-ocu.ps1이 있는 폴더를 엽니다. 관련 없는 폴더에서 스크립트를 실행하지 마세요.",
    "step2": "신뢰할 수 있는 패키지 폴더에서 Install-OCU.cmd를 두 번 클릭하세요. 또는 파일 탐색기 주소 표시줄에 powershell을 입력하고 Enter를 누른 뒤 아래 명령을 실행하세요.",
    step3: "로컬 Windows 설치 도우미는 일반적인 설치 위치를 확인합니다. 기존 OCU 또는 대상 폴더가 있으면 덮어쓰지 않고 중지합니다. 없으면 다운로드 전과 검증된 패키지 실행 전에 각각 확인합니다.",
    "commandLabel": "로컬 PowerShell 명령",
    "copy": "명령 복사",
    "copied": "명령을 복사했습니다. 설치하지 않았습니다.",
    "copyManual": "클립보드를 사용할 수 없습니다. 위 명령을 직접 복사하세요.",
    "existingTitle": "이미 설치했나요?",
    "existing": "OpenComputerUse 콘솔의 로컬 모델 연결에서 dsh-Sidekick Host(실험적)를 선택하고 범위 권한을 명시적으로 승인하세요. 설치와 DSH 연결은 별도 권한입니다.",
    "privacy": "이 페이지는 설치 정보, 자격 증명, 경로 또는 버전을 읽지 않으며 모델이나 명령을 실행하지 않습니다. 원격 브라우저라면 DSH가 실행되는 Windows PC에서 진행하세요.",
    "repository": "공식 GitHub 프로젝트 및 다운로드",
    "featuresTitle": "연결 후 사용 가능한 기능",
    "features": "dsh-Sidekick은 DSH 네이티브 계획/로컬 ASR 브리지 및 설치 안내만 제공합니다. OpenComputerUse는 데스크톱 캡슐, 음성 자막 및 중단, PC/MCP 작업, 권한 승인, 브라우저, 공개 터널을 제공합니다. 각 기능은 OCU 설정과 권한을 따릅니다.",
    "language": "표시 언어"
  },
  "de": {
    "tab": "dsh-Sidekick Einrichtungsanleitung",
    "title": "OpenComputerUse herunterladen oder installieren",
    "explanation": "dsh-Sidekick installiert OpenComputerUse nicht automatisch. Die Installation ist eine separate lokale Windows-Aktion.",
    "step1": "Öffne das vertrauenswürdige dsh-Sidekick-Paket oder entpacke das offiziell bereitgestellte Paket. Öffne den Ordner mit install-ocu.ps1; starte keine Skripte aus anderen Ordnern.",
    "step2": "Doppelklicke im vertrauenswürdigen Paketordner auf Install-OCU.cmd. Alternativ kannst du powershell in die Adressleiste des Explorers eingeben, Enter drücken und den folgenden Befehl ausführen.",
    step3: "Der lokale Windows-Assistent prüft übliche Installationsorte. Ist OCU oder der Zielordner bereits vorhanden, stoppt er ohne Überschreiben. Andernfalls bittet er vor dem Download und erneut vor dem Start des geprüften Pakets um Bestätigung.",
    "commandLabel": "Lokaler PowerShell-Befehl",
    "copy": "Befehl kopieren",
    "copied": "Befehl kopiert. Es wurde nichts installiert.",
    "copyManual": "Zwischenablage nicht verfügbar. Markiere und kopiere den Befehl manuell.",
    "existingTitle": "Bereits installiert?",
    "existing": "Öffne die OpenComputerUse-Konsole, gehe zu Lokale Modellverbindung und wähle dsh-Sidekick Host (experimentell). Genehmige den beschriebenen Berechtigungsumfang ausdrücklich. Installation und DSH-Brücke sind getrennte Berechtigungen.",
    "privacy": "Diese Seite liest keine Installationsdaten, Zugangsdaten, Pfade oder Versionen, ruft kein Modell auf und führt keine Befehle aus. Nutze bei einem Remote-Browser den Windows-PC mit DSH.",
    "repository": "Offizielles GitHub-Projekt und Downloads",
    "featuresTitle": "Funktionen nach der Verbindung",
    "features": "dsh-Sidekick liefert nur die native DSH-Planung, lokale ASR-Brücke und Installationsanleitung. OpenComputerUse bietet Desktop-Kapsel, Sprachuntertitel und Unterbrechung, PC/MCP-Steuerung, Berechtigungsprüfung, Browser und öffentlichen Tunnel. Funktionen unterliegen den OCU-Einstellungen und Genehmigungen.",
    "language": "Anzeigesprache"
  },
  "fr": {
    "tab": "Guide d'installation dsh-Sidekick",
    "title": "Télécharger ou installer OpenComputerUse",
    "explanation": "dsh-Sidekick n'installe pas automatiquement OpenComputerUse. L'installation est une action Windows locale distincte.",
    "step1": "Localisez le paquet dsh-Sidekick de confiance ou extrayez le paquet officiel. Ouvrez le dossier contenant install-ocu.ps1. N'exécutez pas de script depuis un dossier sans rapport.",
    "step2": "Dans le dossier du paquet de confiance, double-cliquez sur Install-OCU.cmd. Sinon, saisissez powershell dans la barre d'adresse de l'Explorateur, appuyez sur Entrée et exécutez la commande ci-dessous.",
    step3: "L’assistant Windows local vérifie les emplacements d’installation courants. Si OCU ou le dossier cible existe déjà, il s’arrête sans écraser. Sinon il demande une confirmation avant le téléchargement, puis avant le lancement du paquet vérifié.",
    "commandLabel": "Commande PowerShell locale",
    "copy": "Copier la commande",
    "copied": "Commande copiée. Rien n'a été installé.",
    "copyManual": "Presse-papiers indisponible. Sélectionnez et copiez manuellement la commande ci-dessus.",
    "existingTitle": "Déjà installé ?",
    "existing": "Ouvrez la console OpenComputerUse, puis Connexion au modèle local. Sélectionnez dsh-Sidekick Host (expérimental) et approuvez explicitement la portée. L'installation et le pont DSH ont des autorisations distinctes.",
    "privacy": "Cette page ne lit ni installation, ni identifiants, ni chemins, ni version, n'appelle aucun modèle et n'exécute aucune commande. Avec un navigateur distant, utilisez le PC Windows qui héberge DSH.",
    "repository": "Projet GitHub officiel et téléchargements",
    "featuresTitle": "Fonctions après connexion",
    "features": "dsh-Sidekick fournit uniquement le pont de planification native DSH/ASR locale et le guide d'installation. OpenComputerUse fournit la capsule de bureau, les sous-titres vocaux et l'interruption, les actions PC/MCP, les contrôles d'autorisation, le navigateur et le tunnel public. Ces fonctions suivent les réglages et autorisations OCU.",
    "language": "Langue d'affichage"
  },
  "it": {
    "tab": "Guida d'installazione dsh-Sidekick",
    "title": "Scarica o installa OpenComputerUse",
    "explanation": "dsh-Sidekick non installa automaticamente OpenComputerUse. L'installazione è un'azione Windows locale separata.",
    "step1": "Individua il pacchetto dsh-Sidekick attendibile o estrai il pacchetto ufficiale. Apri la cartella con install-ocu.ps1. Non eseguire script da cartelle estranee.",
    "step2": "Nella cartella del pacchetto attendibile, fai doppio clic su Install-OCU.cmd. In alternativa, digita powershell nella barra degli indirizzi di Esplora file, premi Invio ed esegui il comando seguente.",
    step3: "L’assistente Windows locale controlla le posizioni di installazione comuni. Se OCU o la cartella di destinazione esiste già, si ferma senza sovrascrivere. Altrimenti chiede conferma prima del download e prima di avviare il pacchetto verificato.",
    "commandLabel": "Comando PowerShell locale",
    "copy": "Copia comando",
    "copied": "Comando copiato. Nulla è stato installato.",
    "copyManual": "Appunti non disponibili. Seleziona e copia manualmente il comando sopra.",
    "existingTitle": "Già installato?",
    "existing": "Apri la console OpenComputerUse, vai a Connessione modello locale e seleziona dsh-Sidekick Host (sperimentale). Approva esplicitamente l'ambito. Installazione e ponte DSH hanno autorizzazioni separate.",
    "privacy": "Questa pagina non legge installazioni, credenziali, percorsi o versioni, non chiama modelli né esegue comandi. Se usi un browser remoto, opera sul PC Windows con DSH.",
    "repository": "Progetto GitHub ufficiale e download",
    "featuresTitle": "Funzioni dopo la connessione",
    "features": "dsh-Sidekick offre solo il ponte di pianificazione DSH nativa/ASR locale e la guida all'installazione. OpenComputerUse offre capsula desktop, sottotitoli vocali e interruzione, azioni PC/MCP, controllo autorizzazioni, browser e tunnel pubblico. Le funzioni seguono le impostazioni e autorizzazioni OCU.",
    "language": "Lingua di visualizzazione"
  },
  "ru": {
    "tab": "Руководство dsh-Sidekick",
    "title": "Загрузка или установка OpenComputerUse",
    "explanation": "dsh-Sidekick не устанавливает OpenComputerUse автоматически. Установка — отдельное локальное действие Windows.",
    "step1": "Найдите доверенный пакет dsh-Sidekick или распакуйте официальный пакет. Откройте папку с install-ocu.ps1. Не запускайте скрипт из посторонней папки.",
    "step2": "В папке доверенного пакета дважды щёлкните Install-OCU.cmd. Или введите powershell в адресной строке Проводника, нажмите Enter и выполните команду ниже.",
    step3: "Локальный помощник Windows проверяет типичные места установки. Если OCU или целевая папка уже существует, он прекращает работу без перезаписи. Иначе он запрашивает подтверждение перед загрузкой и перед запуском проверенного пакета.",
    "commandLabel": "Локальная команда PowerShell",
    "copy": "Скопировать команду",
    "copied": "Команда скопирована. Ничего не установлено.",
    "copyManual": "Буфер обмена недоступен. Выделите и скопируйте команду вручную.",
    "existingTitle": "Уже установлено?",
    "existing": "Откройте консоль OpenComputerUse, перейдите к подключению локальной модели и выберите dsh-Sidekick Host (экспериментально). Явно подтвердите область разрешений. Установка и мост DSH требуют отдельных разрешений.",
    "privacy": "Эта страница не читает данные установки, учётные данные, пути или версии, не вызывает модель и не выполняет команды. При удалённом браузере используйте Windows-компьютер с DSH.",
    "repository": "Официальный GitHub-проект и загрузки",
    "featuresTitle": "Возможности после подключения",
    "features": "dsh-Sidekick предоставляет только мост нативного планирования DSH/локального ASR и руководство. OpenComputerUse предоставляет настольную капсулу, голосовые субтитры и прерывание, действия ПК/MCP, проверку разрешений, браузер и публичный туннель. Функции подчиняются настройкам и разрешениям OCU.",
    "language": "Язык интерфейса"
  }
}}
    const labels = {auto:'DSH / Auto',en:'English',zh:'简体中文','zh-tw':'繁體中文',ja:'日本語',ko:'한국어',de:'Deutsch',fr:'Français',it:'Italiano',ru:'Русский'}
    function Guide({ t }) {
      const [language, setLanguage] = React.useState('auto')
      const tr = key => language==='auto' ? t(key) : dictionaries[language][key]
      const [feedback, setFeedback] = React.useState('')
      async function copy() {
        try {
          if (!globalThis.navigator?.clipboard?.writeText) throw new Error('unavailable')
          await globalThis.navigator.clipboard.writeText(command)
          setFeedback('copied')
        } catch {
          setFeedback('copyManual')
        }
      }
      const sectionStyle = { display:'grid', gap:12, maxWidth:720, padding:'12px 0', lineHeight:1.55 }
      const commandStyle = { width:'100%', boxSizing:'border-box', fontFamily:'monospace', fontSize:'0.95em',
        padding:10, border:'1px solid currentColor', borderRadius:6, background:'transparent', color:'inherit' }
      const btnStyle = { padding:'8px 14px', border:'1px solid currentColor', borderRadius:8,
        background:'transparent', color:'inherit', cursor:'pointer', width:'fit-content' }
      return h('section',{style:sectionStyle,'aria-label':tr('title')},
        h('h2',{style:{margin:0}},tr('title')),
        h('label',null,tr('language'),' ',h('select',{value:language,onChange:e=>setLanguage(Object.hasOwn(labels,e.currentTarget.value)?e.currentTarget.value:'auto'),'aria-label':tr('language')},...Object.entries(labels).map(([key,label])=>h('option',{key,value:key},label)))),
        h('p',{style:{margin:0}},h('a',{href:'https://github.com/Sakura-0311/open-computeruse',target:'_blank',rel:'noopener noreferrer'},tr('repository'))),
        h('p',{style:{margin:0}},tr('explanation')),
        h('ol',{style:{margin:0,paddingLeft:24}},
          h('li',{style:{marginBottom:8}},tr('step1')),
          h('li',{style:{marginBottom:8}},tr('step2')),
          h('li',null,tr('step3'))),
        h('label',null,tr('commandLabel'),
          h('input',{style:commandStyle,value:command,readOnly:true,'aria-label':tr('commandLabel'),onFocus:e=>e.currentTarget.select()})),
        h('button',{type:'button',style:btnStyle,onClick:copy},tr('copy')),
        h('p',{role:'status','aria-live':'polite',style:{margin:0,minHeight:'1.4em'}},feedback?tr(feedback):''),
        h('h3',{style:{margin:'12px 0 0'}},tr('featuresTitle')),
        h('p',{style:{margin:0}},tr('features')),
        h('h3',{style:{margin:'12px 0 0'}},tr('existingTitle')),
        h('p',{style:{margin:0}},tr('existing')),
        h('p',{style:{margin:0,fontSize:'0.9em',opacity:0.8}},tr('privacy')))
    }
    function apply(ctx) {
      ctx.effect(() => ctx.locale.register(NS,dictionaries), 'open-computeruse: install guide dictionaries')
      const t = ctx.locale.bind(NS)
      // The official slot-injection API installs only while the named slot
      // is declared. Alpha uses Settings Plugins; rc.3 moved it to Plugins.
      // Neither dependency on a retired plugin package nor an app-version
      // guess is needed; the two slots have mutually exclusive declarations.
      for (const slot of ['settings.plugins.tab','plugins.tab']) {
        ctx.slots.inject(slot, () => ctx.slots.register({
          name:slot,id:'dsh-sidekick-install-guide',
          order:90,label:()=>t('tab'),locale:NS,
        },Guide))
      }
    }
    return { apply, inject:['slots','locale'] }
  },
})
