"""Presentation-only translations for trusted scope approval text.

The Scope itself and its matching keys are never translated. Dynamic values
are carried as arguments, not looked up, parsed, or re-interpreted as templates.
"""

LOCALES = ("zh-CN", "zh-TW", "en-US", "ja-JP", "ko-KR", "fr-FR", "de-DE", "it-IT", "ru-RU")
# Each row has exactly nine values in LOCALES order. Chinese keys are the
# historical internal action labels; the mapping never sees target/user data.
_ROWS = [
("确认敏感操作", "確認敏感操作", "Confirm sensitive action", "機微な操作の確認", "민감한 작업 확인", "Confirmer l’action sensible", "Sensible Aktion bestätigen", "Confermare l’azione sensibile", "Подтвердить чувствительное действие"),
("{action} · {details}",)*9,
("观察", "觀察", "Observe", "観察", "관찰", "Observer", "Beobachten", "Osservare", "Наблюдение"),
("点击和滚动", "點擊與捲動", "Click and scroll", "クリックとスクロール", "클릭 및 스크롤", "Cliquer et défiler", "Klicken und scrollen", "Clic e scorrimento", "Нажатие и прокрутка"),
("输入", "輸入", "Input", "入力", "입력", "Saisie", "Eingabe", "Inserimento", "Ввод"),
("文件读取", "檔案讀取", "Read files", "ファイル読み取り", "파일 읽기", "Lire les fichiers", "Dateien lesen", "Leggere file", "Чтение файлов"),
("文件写入", "檔案寫入", "Write files", "ファイル書き込み", "파일 쓰기", "Écrire des fichiers", "Dateien schreiben", "Scrivere file", "Запись файлов"),
("执行命令", "執行命令", "Run commands", "コマンド実行", "명령 실행", "Exécuter des commandes", "Befehle ausführen", "Eseguire comandi", "Выполнение команд"),
("启动应用", "啟動應用程式", "Launch applications", "アプリ起動", "앱 실행", "Lancer des applications", "Anwendungen starten", "Avviare applicazioni", "Запуск приложений"),
("拖拽", "拖曳", "Drag", "ドラッグ", "드래그", "Glisser", "Ziehen", "Trascinare", "Перетаскивание"),
("网页导航", "網頁導覽", "Web navigation", "ウェブ移動", "웹 탐색", "Navigation web", "Webnavigation", "Navigazione web", "Веб-навигация"),
("窗口管理", "視窗管理", "Manage windows", "ウィンドウ管理", "창 관리", "Gérer les fenêtres", "Fenster verwalten", "Gestire finestre", "Управление окнами"),
("剪贴板", "剪貼簿", "Clipboard", "クリップボード", "클립보드", "Presse-papiers", "Zwischenablage", "Appunti", "Буфер обмена"),
("仅限下方所选期限内的同类操作", "僅限下方所選期限內的同類操作", "Only operations of this type during the selected duration", "下で選択した期間内の同種の操作のみ", "아래에서 선택한 기간 동안 같은 유형의 작업만", "Uniquement les opérations de ce type pendant la durée choisie", "Nur gleichartige Vorgänge während der gewählten Dauer", "Solo operazioni dello stesso tipo nel periodo scelto", "Только операции этого типа в течение выбранного срока"),
("当前应用", "目前應用程式", "Current application", "現在のアプリ", "현재 앱", "Application actuelle", "Aktuelle Anwendung", "Applicazione corrente", "Текущее приложение"),
("观察应用窗口", "觀察應用程式視窗", "Observe application window", "アプリのウィンドウを観察", "앱 창 관찰", "Observer la fenêtre de l’application", "Anwendungsfenster beobachten", "Osservare la finestra dell’app", "Наблюдать окно приложения"),
("读取界面和窗口截图", "讀取介面及視窗截圖", "Read interface and window screenshots", "画面情報とウィンドウのスクリーンショットを読み取る", "인터페이스 및 창 화면 캡처 읽기", "Lire l’interface et les captures de fenêtre", "Oberfläche und Fenster-Screenshots lesen", "Leggere l’interfaccia e le schermate della finestra", "Читать интерфейс и снимки окна"),
("观察浏览器", "觀察瀏覽器", "Observe browser", "ブラウザーを観察", "브라우저 관찰", "Observer le navigateur", "Browser beobachten", "Osservare il browser", "Наблюдать браузер"),
("读取页面内容和截图", "讀取頁面內容及截圖", "Read page content and screenshots", "ページ内容とスクリーンショットを読み取る", "페이지 콘텐츠 및 화면 캡처 읽기", "Lire le contenu et les captures de page", "Seiteninhalt und Screenshots lesen", "Leggere contenuti e schermate della pagina", "Читать содержимое и снимки страницы"),
("读取资源管理器目录", "讀取檔案總管目錄", "Read File Explorer directory", "エクスプローラーのディレクトリを読み取る", "파일 탐색기 디렉터리 읽기", "Lire le dossier de l’Explorateur", "Explorer-Verzeichnis lesen", "Leggere la cartella di Esplora file", "Читать каталог Проводника"),
("读取已授权挂载内的活动目录和选中文件名", "讀取已授權掛載內的目前目錄及所選檔案名稱", "Read active directory and selected file names in the approved mount", "承認済みマウント内の現在のディレクトリと選択ファイル名を読み取る", "승인된 마운트의 활성 디렉터리 및 선택 파일명 읽기", "Lire le dossier actif et les noms sélectionnés dans le montage autorisé", "Aktives Verzeichnis und gewählte Dateinamen im genehmigten Mount lesen", "Leggere cartella attiva e nomi selezionati nel mount autorizzato", "Читать текущий каталог и имена выбранных файлов в разрешённом подключении"),
("列出工作区文件", "列出工作區檔案", "List workspace files", "ワークスペースのファイル一覧", "작업 공간 파일 나열", "Lister les fichiers de l’espace de travail", "Arbeitsbereichsdateien auflisten", "Elencare i file dell’area di lavoro", "Список файлов рабочей области"),
("列出已配置目录中的文件名", "列出已設定目錄中的檔案名稱", "List file names in the configured directory", "設定済みディレクトリのファイル名を一覧表示", "설정된 디렉터리의 파일 이름 나열", "Lister les noms de fichiers dans le dossier configuré", "Dateinamen im konfigurierten Verzeichnis auflisten", "Elencare i nomi dei file nella cartella configurata", "Показать имена файлов в настроенном каталоге"),
("读取文件", "讀取檔案", "Read file", "ファイルを読み取る", "파일 읽기", "Lire le fichier", "Datei lesen", "Leggere il file", "Читать файл"),
("创建文本文件", "建立文字檔案", "Create text file", "テキストファイルを作成", "텍스트 파일 만들기", "Créer un fichier texte", "Textdatei erstellen", "Creare file di testo", "Создать текстовый файл"),
("写入工作区文件", "寫入工作區檔案", "Write workspace file", "ワークスペースファイルに書き込む", "작업 공간 파일 쓰기", "Écrire un fichier de l’espace de travail", "Arbeitsbereichsdatei schreiben", "Scrivere un file dell’area di lavoro", "Записать файл рабочей области"),
("移动文件", "移動檔案", "Move file", "ファイルを移動", "파일 이동", "Déplacer le fichier", "Datei verschieben", "Spostare il file", "Переместить файл"),
("读取进程或服务状态", "讀取處理程序或服務狀態", "Read process or service status", "プロセスまたはサービスの状態を読み取る", "프로세스 또는 서비스 상태 읽기", "Lire l’état du processus ou service", "Prozess- oder Dienststatus lesen", "Leggere lo stato del processo o servizio", "Читать состояние процесса или службы"),
("运行只读 PowerShell 诊断", "執行唯讀 PowerShell 診斷", "Run read-only PowerShell diagnostics", "読み取り専用 PowerShell 診断を実行", "읽기 전용 PowerShell 진단 실행", "Exécuter un diagnostic PowerShell en lecture seule", "Schreibgeschützte PowerShell-Diagnose ausführen", "Eseguire diagnostica PowerShell in sola lettura", "Выполнить диагностику PowerShell только для чтения"),
("点击 UI 控件", "點擊 UI 控制項", "Click UI control", "UI コントロールをクリック", "UI 컨트롤 클릭", "Cliquer sur le contrôle UI", "UI-Steuerelement anklicken", "Fare clic sul controllo UI", "Нажать элемент интерфейса"),
("语义触发 UI 按钮（不移动鼠标）", "語意觸發 UI 按鈕（不移動滑鼠）", "Invoke UI button without moving the mouse", "マウスを動かさずに UI ボタンを実行", "마우스를 움직이지 않고 UI 버튼 실행", "Activer le bouton UI sans déplacer la souris", "UI-Schaltfläche ohne Mausbewegung auslösen", "Attiva il pulsante UI senza muovere il mouse", "Активировать кнопку интерфейса без движения мыши"),
("按屏幕坐标点击", "依螢幕座標點擊", "Click screen coordinates", "画面座標をクリック", "화면 좌표 클릭", "Cliquer aux coordonnées d’écran", "Bildschirmkoordinaten anklicken", "Fare clic alle coordinate dello schermo", "Нажать по координатам экрана"),
("按视觉图标锚点点击", "依視覺圖示錨點點擊", "Click visual icon anchor", "視覚アイコンのアンカーをクリック", "시각 아이콘 앵커 클릭", "Cliquer sur l’ancre de l’icône visuelle", "Visuellen Symbolanker anklicken", "Fare clic sull’ancora dell’icona", "Нажать визуальный якорь значка"),
("按本地OCR文本点击", "依本機 OCR 文字點擊", "Click local OCR text", "ローカル OCR テキストをクリック", "로컬 OCR 텍스트 클릭", "Cliquer sur le texte OCR local", "Lokalen OCR-Text anklicken", "Fare clic sul testo OCR locale", "Нажать текст локального OCR"),
("滚动窗口", "捲動視窗", "Scroll window", "ウィンドウをスクロール", "창 스크롤", "Faire défiler la fenêtre", "Fenster scrollen", "Scorrere la finestra", "Прокрутить окно"),
("输入以下文字", "輸入以下文字", "Enter the following text", "次のテキストを入力", "다음 텍스트 입력", "Saisir le texte suivant", "Folgenden Text eingeben", "Inserire il testo seguente", "Ввести следующий текст"),
("聚焦输入控件", "將焦點移至輸入控制項", "Focus input control", "入力コントロールにフォーカス", "입력 컨트롤에 포커스", "Donner le focus au champ de saisie", "Eingabefeld fokussieren", "Mettere a fuoco il campo di input", "Перевести фокус на поле ввода"),
("切换键盘焦点", "切換鍵盤焦點", "Change keyboard focus", "キーボードフォーカスを変更", "키보드 포커스 변경", "Changer le focus clavier", "Tastaturfokus ändern", "Cambiare il focus della tastiera", "Изменить фокус клавиатуры"),
("粘贴临时文本", "貼上暫存文字", "Paste temporary text", "一時テキストを貼り付け", "임시 텍스트 붙여넣기", "Coller le texte temporaire", "Temporären Text einfügen", "Incollare testo temporaneo", "Вставить временный текст"),
("在 Chrome 打开此网址", "在 Chrome 開啟此網址", "Open this URL in Chrome", "Chrome でこの URL を開く", "Chrome에서 이 URL 열기", "Ouvrir cette URL dans Chrome", "Diese URL in Chrome öffnen", "Aprire questo URL in Chrome", "Открыть этот URL в Chrome"),
("按下按键或组合键", "按下按鍵或組合鍵", "Press key or shortcut", "キーまたはショートカットを押す", "키 또는 단축키 누르기", "Appuyer sur une touche ou un raccourci", "Taste oder Tastenkürzel drücken", "Premere un tasto o una scorciatoia", "Нажать клавишу или сочетание"),
("打开应用", "開啟應用程式", "Open application", "アプリを開く", "앱 열기", "Ouvrir l’application", "Anwendung öffnen", "Aprire l’applicazione", "Открыть приложение"),
("更改窗口状态", "變更視窗狀態", "Change window state", "ウィンドウの状態を変更", "창 상태 변경", "Changer l’état de la fenêtre", "Fensterzustand ändern", "Cambiare lo stato della finestra", "Изменить состояние окна"),
("后台触发控件", "背景觸發控制項", "Invoke background control", "バックグラウンドのコントロールを実行", "백그라운드 컨트롤 실행", "Activer le contrôle en arrière-plan", "Hintergrund-Steuerelement auslösen", "Attivare il controllo in background", "Активировать фоновый элемент"),
("后台切换控件状态", "背景切換控制項狀態", "Toggle background control", "バックグラウンドのコントロールを切り替え", "백그라운드 컨트롤 전환", "Basculer le contrôle en arrière-plan", "Hintergrund-Steuerelement umschalten", "Commutare il controllo in background", "Переключить фоновый элемент"),
("后台展开控件", "背景展開控制項", "Expand background control", "バックグラウンドのコントロールを展開", "백그라운드 컨트롤 펼치기", "Développer le contrôle en arrière-plan", "Hintergrund-Steuerelement erweitern", "Espandere il controllo in background", "Развернуть фоновый элемент"),
("后台折叠控件", "背景摺疊控制項", "Collapse background control", "バックグラウンドのコントロールを折りたたむ", "백그라운드 컨트롤 접기", "Réduire le contrôle en arrière-plan", "Hintergrund-Steuerelement reduzieren", "Comprimere il controllo in background", "Свернуть фоновый элемент"),
("后台替换控件内容", "背景取代控制項內容", "Replace background control contents", "バックグラウンドのコントロール内容を置換", "백그라운드 컨트롤 내용 바꾸기", "Remplacer le contenu du contrôle en arrière-plan", "Inhalt des Hintergrund-Steuerelements ersetzen", "Sostituire il contenuto del controllo in background", "Заменить содержимое фонового элемента"),
("后台滚动", "背景捲動", "Scroll in background", "バックグラウンドでスクロール", "백그라운드 스크롤", "Défiler en arrière-plan", "Im Hintergrund scrollen", "Scorrere in background", "Прокрутить в фоне"),
("选中输入框中的全部文字", "選取輸入欄內所有文字", "Select all text in input field", "入力欄のテキストをすべて選択", "입력란의 모든 텍스트 선택", "Sélectionner tout le texte du champ", "Gesamten Text im Eingabefeld auswählen", "Selezionare tutto il testo del campo", "Выделить весь текст поля ввода"),
("替换输入框内容", "取代輸入欄內容", "Replace input field contents", "入力欄の内容を置換", "입력란 내용 바꾸기", "Remplacer le contenu du champ", "Inhalt des Eingabefelds ersetzen", "Sostituire il contenuto del campo", "Заменить содержимое поля ввода"),
("粘贴已批准的文本", "貼上已核准的文字", "Paste approved text", "承認済みテキストを貼り付け", "승인된 텍스트 붙여넣기", "Coller le texte approuvé", "Genehmigten Text einfügen", "Incollare testo approvato", "Вставить одобренный текст"),
("启动隔离浏览器", "啟動隔離瀏覽器", "Start isolated browser", "分離ブラウザーを起動", "격리 브라우저 시작", "Lancer le navigateur isolé", "Isolierten Browser starten", "Avviare il browser isolato", "Запустить изолированный браузер"),
("打开网页", "開啟網頁", "Open web page", "ウェブページを開く", "웹 페이지 열기", "Ouvrir la page web", "Webseite öffnen", "Aprire la pagina web", "Открыть веб-страницу"),
("下载 HTTPS 文件", "下載 HTTPS 檔案", "Download HTTPS file", "HTTPS ファイルをダウンロード", "HTTPS 파일 다운로드", "Télécharger un fichier HTTPS", "HTTPS-Datei herunterladen", "Scaricare file HTTPS", "Скачать файл HTTPS"),
("关闭隔离浏览器", "關閉隔離瀏覽器", "Close isolated browser", "分離ブラウザーを閉じる", "격리 브라우저 닫기", "Fermer le navigateur isolé", "Isolierten Browser schließen", "Chiudere il browser isolato", "Закрыть изолированный браузер"),
("结束会话并停止浏览器", "結束工作階段並停止瀏覽器", "End session and stop browser", "セッションを終了しブラウザーを停止", "세션을 종료하고 브라우저 중지", "Terminer la session et arrêter le navigateur", "Sitzung beenden und Browser stoppen", "Terminare la sessione e fermare il browser", "Завершить сеанс и остановить браузер"),
("连接本地浏览器 CDP", "連線至本機瀏覽器 CDP", "Connect to local browser CDP", "ローカルブラウザー CDP に接続", "로컬 브라우저 CDP 연결", "Connecter le CDP du navigateur local", "Lokalen Browser-CDP verbinden", "Connettere il CDP del browser locale", "Подключить CDP локального браузера"),
("点击网页控件", "點擊網頁控制項", "Click web control", "ウェブコントロールをクリック", "웹 컨트롤 클릭", "Cliquer sur le contrôle web", "Web-Steuerelement anklicken", "Fare clic sul controllo web", "Нажать веб-элемент"),
("输入网页文本", "輸入網頁文字", "Enter web text", "ウェブテキストを入力", "웹 텍스트 입력", "Saisir le texte web", "Webtext eingeben", "Inserire testo web", "Ввести веб-текст"),
("滚动网页", "捲動網頁", "Scroll web page", "ウェブページをスクロール", "웹 페이지 스크롤", "Faire défiler la page web", "Webseite scrollen", "Scorrere la pagina web", "Прокрутить веб-страницу"),
("填写网页输入框", "填寫網頁輸入欄", "Fill web input field", "ウェブ入力欄に入力", "웹 입력란 채우기", "Remplir le champ web", "Web-Eingabefeld ausfüllen", "Compilare il campo web", "Заполнить веб-поле"),
("V2 文件区", "V2 檔案區", "V2 file area", "V2 ファイル領域", "V2 파일 영역", "Espace fichiers V2", "V2-Dateibereich", "Area file V2", "Область файлов V2"),
("{name} · {count} 字符 · 不覆盖", "{name} · {count} 字元 · 不覆寫", "{name} · {count} characters · no overwrite", "{name} · {count} 文字 · 上書きなし", "{name} · {count} 자 · 덮어쓰기 없음", "{name} · {count} caractères · sans écrasement", "{name} · {count} Zeichen · ohne Überschreiben", "{name} · {count} caratteri · senza sovrascrittura", "{name} · {count} символов · без перезаписи"),
("{name} → {destination} · 不覆盖", "{name} → {destination} · 不覆寫", "{name} → {destination} · no overwrite", "{name} → {destination} · 上書きなし", "{name} → {destination} · 덮어쓰기 없음", "{name} → {destination} · sans écrasement", "{name} → {destination} · ohne Überschreiben", "{name} → {destination} · senza sovrascrittura", "{name} → {destination} · без перезаписи"),
("{count} 个字符", "{count} 個字元", "{count} characters", "{count} 文字", "{count} 자", "{count} caractères", "{count} Zeichen", "{count} caratteri", "{count} символов"),
("横向 {horizontal} · 纵向 {vertical}", "水平 {horizontal} · 垂直 {vertical}", "Horizontal {horizontal} · vertical {vertical}", "横 {horizontal} · 縦 {vertical}", "가로 {horizontal} · 세로 {vertical}", "Horizontal {horizontal} · vertical {vertical}", "Horizontal {horizontal} · vertikal {vertical}", "Orizzontale {horizontal} · verticale {vertical}", "Горизонтально {horizontal} · вертикально {vertical}"),
("清空", "清空", "Clear", "空にする", "비우기", "Vider", "Leeren", "Svuotare", "Очистить"),
("输入控件", "輸入控制項", "Input control", "入力コントロール", "입력 컨트롤", "Contrôle de saisie", "Eingabesteuerelement", "Controllo di input", "Поле ввода"),
("未命名控件", "未命名控制項", "Unnamed control", "名前のないコントロール", "이름 없는 컨트롤", "Contrôle sans nom", "Unbenanntes Steuerelement", "Controllo senza nome", "Безымянный элемент"),
("独立 Chromium", "獨立 Chromium", "Isolated Chromium", "分離 Chromium", "격리 Chromium", "Chromium isolé", "Isoliertes Chromium", "Chromium isolato", "Изолированный Chromium"),
("独立 Chromium（临时资料）", "獨立 Chromium（暫時資料）", "Isolated Chromium (temporary profile)", "分離 Chromium（一時プロファイル）", "격리 Chromium (임시 프로필)", "Chromium isolé (profil temporaire)", "Isoliertes Chromium (temporäres Profil)", "Chromium isolato (profilo temporaneo)", "Изолированный Chromium (временный профиль)"),
("独立 Chromium（保留此客户端的独立登录资料）", "獨立 Chromium（保留此用戶端的獨立登入資料）", "Isolated Chromium (retain this client’s separate login profile)", "分離 Chromium（このクライアントの独立ログインプロファイルを保持）", "격리 Chromium (이 클라이언트의 별도 로그인 프로필 유지)", "Chromium isolé (conserver le profil de connexion de ce client)", "Isoliertes Chromium (separates Anmeldeprofil dieses Clients behalten)", "Chromium isolato (conservare il profilo di accesso separato del client)", "Изолированный Chromium (сохранить отдельный профиль входа клиента)"),
("独立 Chromium（保留此工作流的独立登录资料：{name}）", "獨立 Chromium（保留此工作流程的獨立登入資料：{name}）", "Isolated Chromium (retain workflow’s separate login profile: {name})", "分離 Chromium（ワークフローの独立ログインプロファイルを保持：{name}）", "격리 Chromium (워크플로의 별도 로그인 프로필 유지: {name})", "Chromium isolé (conserver le profil de connexion du flux : {name})", "Isoliertes Chromium (separates Anmeldeprofil des Workflows behalten: {name})", "Chromium isolato (conservare il profilo di accesso del flusso: {name})", "Изолированный Chromium (сохранить отдельный профиль входа процесса: {name})"),
("无界面运行 · 允许域名 {hosts}", "無介面執行 · 允許網域 {hosts}", "Run headless · allowed domains {hosts}", "ヘッドレスで実行 · 許可ドメイン {hosts}", "헤드리스 실행 · 허용 도메인 {hosts}", "Exécuter sans interface · domaines autorisés {hosts}", "Ohne Oberfläche ausführen · erlaubte Domains {hosts}", "Eseguire senza interfaccia · domini consentiti {hosts}", "Запуск без интерфейса · разрешённые домены {hosts}"),
("显示隔离窗口 · 允许域名 {hosts}", "顯示隔離視窗 · 允許網域 {hosts}", "Show isolated window · allowed domains {hosts}", "分離ウィンドウを表示 · 許可ドメイン {hosts}", "격리 창 표시 · 허용 도메인 {hosts}", "Afficher la fenêtre isolée · domaines autorisés {hosts}", "Isoliertes Fenster anzeigen · erlaubte Domains {hosts}", "Mostrare finestra isolata · domini consentiti {hosts}", "Показать изолированное окно · разрешённые домены {hosts}"),
("{path} · 启动已核验的图形程序", "{path} · 啟動已驗證的圖形程式", "{path} · launch verified graphical application", "{path} · 検証済み GUI アプリを起動", "{path} · 검증된 GUI 앱 실행", "{path} · lancer l’application graphique vérifiée", "{path} · geprüfte grafische Anwendung starten", "{path} · avviare l’applicazione grafica verificata", "{path} · запустить проверенное графическое приложение"),
("左键", "左鍵", "Left button", "左ボタン", "왼쪽 버튼", "Bouton gauche", "Linke Taste", "Pulsante sinistro", "Левая кнопка"),
("中键", "中鍵", "Middle button", "中央ボタン", "가운데 버튼", "Bouton central", "Mittlere Taste", "Pulsante centrale", "Средняя кнопка"),
("右键", "右鍵", "Right button", "右ボタン", "오른쪽 버튼", "Bouton droit", "Rechte Taste", "Pulsante destro", "Правая кнопка"),
("{button} · {count} 次 · 屏幕像素 X={x}，Y={y}{suffix}", "{button} · {count} 次 · 螢幕像素 X={x}，Y={y}{suffix}", "{button} · {count} clicks · screen pixels X={x}, Y={y}{suffix}", "{button} · {count} 回 · 画面ピクセル X={x}, Y={y}{suffix}", "{button} · {count}회 · 화면 픽셀 X={x}, Y={y}{suffix}", "{button} · {count} clics · pixels écran X={x}, Y={y}{suffix}", "{button} · {count} Klicks · Bildschirmpixel X={x}, Y={y}{suffix}", "{button} · {count} clic · pixel schermo X={x}, Y={y}{suffix}", "{button} · {count} нажатий · пиксели экрана X={x}, Y={y}{suffix}"),
("{button} · {count} 次 · 图标锚点={anchor!r} · X={x}, Y={y}", "{button} · {count} 次 · 圖示錨點={anchor!r} · X={x}, Y={y}", "{button} · {count} clicks · icon anchor={anchor!r} · X={x}, Y={y}", "{button} · {count} 回 · アイコンアンカー={anchor!r} · X={x}, Y={y}", "{button} · {count}회 · 아이콘 앵커={anchor!r} · X={x}, Y={y}", "{button} · {count} clics · ancre d’icône={anchor!r} · X={x}, Y={y}", "{button} · {count} Klicks · Symbolanker={anchor!r} · X={x}, Y={y}", "{button} · {count} clic · ancora icona={anchor!r} · X={x}, Y={y}", "{button} · {count} нажатий · якорь значка={anchor!r} · X={x}, Y={y}"),
("{button} · {count} 次 · OCR文本={anchor!r} · X={x}, Y={y}", "{button} · {count} 次 · OCR文字={anchor!r} · X={x}, Y={y}", "{button} · {count} clicks · OCR text={anchor!r} · X={x}, Y={y}", "{button} · {count} 回 · OCR テキスト={anchor!r} · X={x}, Y={y}", "{button} · {count}회 · OCR 텍스트={anchor!r} · X={x}, Y={y}", "{button} · {count} clics · texte OCR={anchor!r} · X={x}, Y={y}", "{button} · {count} Klicks · OCR-Text={anchor!r} · X={x}, Y={y}", "{button} · {count} clic · testo OCR={anchor!r} · X={x}, Y={y}", "{button} · {count} нажатий · текст OCR={anchor!r} · X={x}, Y={y}"),
("左键 · ({x}, {y}) → ({end_x}, {end_y}) · {count} 个路径点", "左鍵 · ({x}, {y}) → ({end_x}, {end_y}) · {count} 個路徑點", "Left button · ({x}, {y}) → ({end_x}, {end_y}) · {count} path points", "左ボタン · ({x}, {y}) → ({end_x}, {end_y}) · {count} 経路点", "왼쪽 버튼 · ({x}, {y}) → ({end_x}, {end_y}) · 경로 점 {count}개", "Bouton gauche · ({x}, {y}) → ({end_x}, {end_y}) · {count} points du trajet", "Linke Taste · ({x}, {y}) → ({end_x}, {end_y}) · {count} Pfadpunkte", "Pulsante sinistro · ({x}, {y}) → ({end_x}, {end_y}) · {count} punti del percorso", "Левая кнопка · ({x}, {y}) → ({end_x}, {end_y}) · {count} точек пути"),
("授权范围", "授權範圍", "Approval scope", "承認範囲", "승인 범위", "Portée de l’autorisation", "Genehmigungsumfang", "Ambito dell’autorizzazione", "Область разрешения"),
("前台窗口", "前景視窗", "Foreground window", "前面ウィンドウ", "포그라운드 창", "Fenêtre au premier plan", "Vordergrundfenster", "Finestra in primo piano", "Окно переднего плана"),
("后台窗口", "背景視窗", "Background window", "バックグラウンドウィンドウ", "백그라운드 창", "Fenêtre en arrière-plan", "Hintergrundfenster", "Finestra in background", "Фоновое окно"),
("关闭已失效任务的隔离浏览器", "關閉已失效工作的隔離瀏覽器", "Close expired task’s isolated browser", "失効したタスクの分離ブラウザーを閉じる", "만료된 작업의 격리 브라우저 닫기", "Fermer le navigateur isolé de la tâche expirée", "Isolierten Browser der abgelaufenen Aufgabe schließen", "Chiudere il browser isolato dell’attività scaduta", "Закрыть изолированный браузер истёкшей задачи"),
("非隔离 Shell（确认风险）", "非隔離 Shell（確認風險）", "Non-isolated Shell (explicit risk consent)", "非分離 Shell（リスク確認）", "비격리 Shell(위험 확인)", "Shell non isolé (consentement explicite)", "Nicht isolierte Shell (Risikobestätigung)", "Shell non isolata (consenso esplicito)", "Неизолированная оболочка (подтверждение риска)"),
("EgoLite 合成测试探针", "EgoLite 合成測試探針", "EgoLite synthetic QA probe", "EgoLite 合成テストプローブ", "EgoLite 합성 테스트 프로브", "Sonde de test synthétique EgoLite", "Synthetische EgoLite-Testsonde", "Sonda di test sintetica EgoLite", "Синтетическая тестовая проба EgoLite"),
("浏览器", "瀏覽器", "Browser", "ブラウザー", "브라우저", "Navigateur", "Browser", "Browser", "Браузер"),
("读取固定离线合成测试数据；不访问网站", "讀取固定離線合成測試資料；不存取網站", "Read fixed offline synthetic fixture; no website access", "固定のオフライン合成テストデータを読み取る。ウェブサイトにはアクセスしない", "고정 오프라인 합성 테스트 데이터를 읽음. 웹사이트에 접근하지 않음", "Lire les données de test synthétiques hors ligne fixes ; aucun accès aux sites Web", "Feste synthetische Offline-Testdaten lesen; kein Website-Zugriff", "Leggere i dati sintetici di test offline fissi; nessun accesso ai siti Web", "Чтение фиксированных синтетических автономных тестовых данных; без доступа к сайтам"),
("非隔离 Shell 以 OCU 系统身份执行，可访问同用户数据及网络，可能继承管理员权限；data_roots 只约束文件工具。本命令只允许本次明确批准。", "非隔離 Shell 以 OCU 系統身分執行，可存取同使用者資料及網路，可能繼承管理員權限；data_roots 只限制檔案工具。本命令只允許本次明確批准。", "NON-ISOLATED SHELL: runs with the OCU process OS identity and may read/write other same-user files or use the network. data_roots limits only the filesystem tool, not shell. Elevated OCU may inherit administrator privileges. Approve this exact command once only.", "非分離 Shell：OCU プロセスの OS 権限で実行し、同一ユーザーの他のファイルの読み書きやネットワーク利用が可能です。data_roots はファイルツールだけを制限し、Shell は制限しません。昇格された OCU は管理者権限を継承する場合があります。このコマンドの今回一度だけを承認してください。", "비격리 Shell: OCU 프로세스의 OS 권한으로 실행되며 동일 사용자 파일을 읽거나 쓰고 네트워크를 사용할 수 있습니다. data_roots는 파일 도구만 제한하며 Shell은 제한하지 않습니다. 상승된 OCU는 관리자 권한을 상속할 수 있습니다. 이 정확한 명령의 이번 실행만 승인하세요.", "SHELL NON ISOLÉ : s’exécute avec l’identité système du processus OCU et peut lire ou écrire d’autres fichiers du même utilisateur ou utiliser le réseau. data_roots limite uniquement l’outil de fichiers, pas le shell. OCU en mode élevé peut hériter des privilèges administrateur. Approuvez cette commande exacte une seule fois.", "NICHT ISOLIERTE SHELL: läuft mit der Betriebssystemidentität des OCU-Prozesses und kann andere Dateien desselben Benutzers lesen oder schreiben oder das Netzwerk nutzen. data_roots begrenzt nur das Dateitool, nicht die Shell. Erhöhtes OCU kann Administratorrechte erben. Genehmigen Sie genau diesen Befehl nur einmal.", "SHELL NON ISOLATA: viene eseguita con l’identità di sistema del processo OCU e può leggere o scrivere altri file dello stesso utente oppure usare la rete. data_roots limita solo lo strumento dei file, non la shell. OCU con privilegi elevati può ereditare i privilegi di amministratore. Approva questo comando esatto una sola volta.", "НЕИЗОЛИРОВАННАЯ ОБОЛОЧКА: запускается с правами процесса OCU и может читать или записывать другие файлы того же пользователя и использовать сеть. data_roots ограничивает только файловый инструмент, но не оболочку. Повышенные права OCU могут включать права администратора. Разрешайте только однократное выполнение именно этой команды."),
("macOS：进程组清理不是沙箱；不保证约束主动脱离进程组的进程，也不具有 Windows Job 的内存及进程数限额。", "macOS：程序群組清理不是沙箱；不保證限制主動離開群組的程序，也沒有 Windows Job 的記憶體及程序數量限制。", "macOS: POSIX process group cleanup is not a sandbox; processes may leave the group. Windows Job memory/process limits do not apply.", "macOS：POSIX プロセスグループの終了処理はサンドボックスではなく、プロセスがグループを離れる場合があります。Windows Job のメモリ・プロセス数制限は適用されません。", "macOS: POSIX 프로세스 그룹 정리는 샌드박스가 아니며 프로세스가 그룹을 벗어날 수 있습니다. Windows Job의 메모리 및 프로세스 수 제한은 적용되지 않습니다.", "macOS : le nettoyage des groupes de processus POSIX n’est pas un bac à sable ; des processus peuvent quitter le groupe. Les limites de mémoire et de processus de Windows Job ne s’appliquent pas.", "macOS: Die Bereinigung von POSIX-Prozessgruppen ist keine Sandbox; Prozesse können die Gruppe verlassen. Speicher- und Prozesslimits von Windows Job gelten nicht.", "macOS: la pulizia dei gruppi di processi POSIX non è una sandbox; i processi possono lasciare il gruppo. I limiti di memoria e processi di Windows Job non si applicano.", "macOS: очистка групп процессов POSIX не является песочницей; процессы могут покинуть группу. Ограничения памяти и числа процессов Windows Job не применяются."),
]
_TRANSLATIONS = {row[0]: dict(zip(LOCALES, row, strict=True)) for row in _ROWS}


def fixed(text, locale):
    """Only call for producer-owned static text, not raw dynamic values."""
    return _TRANSLATIONS.get(text, {}).get(locale, text)


class PromptText(str):
    """Original text for legacy checks; localized rendering is display-only."""
    def __new__(cls, template, **values):
        obj = super().__new__(cls, template.format(**values))
        obj.template, obj.values = template, values
        return obj

    def __getnewargs_ex__(self):
        return (self.template,), self.values

    def render(self, locale):
        values = {key: render(value, locale) for key, value in self.values.items()}
        return fixed(self.template, locale).format(**values)


def render(value, locale):
    return value.render(locale) if isinstance(value, PromptText) else value


def boundary_display(boundary, locale):
    """Render only canonical internal window boundaries; preserve the raw key."""
    known = {"foreground": "前台窗口", "background": "后台窗口"}
    if not boundary:
        return fixed("当前应用", locale)
    if boundary in known:
        return f"{fixed(known[boundary], locale)} [{boundary}]"
    return boundary
