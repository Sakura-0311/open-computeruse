"""Fixed, localized OAuth approval text. No request-provided markup or policy labels."""
from __future__ import annotations

from hashlib import sha256
import html
from pathlib import Path
import re
import unicodedata
from urllib.parse import urlsplit

from starlette.responses import HTMLResponse


TEXT = {'en-US': {'title': 'opencomputeruse authorization',
           'failure': 'OAuth authorization failed',
           'safe': 'Safe Daily',
           'full': 'Full Access',
           'client': 'Client name (reported by client)',
           'unverified': 'The client name is self-reported and does not prove its identity. Check the origins and your own '
                         'requested connection.',
           'client_id': 'Client identifier',
           'issuer': 'Authorization server origin',
           'resource': 'MCP resource origin',
           'callback': 'Callback origin',
           'scope': 'Requested scope',
           'mcp_tools': 'MCP tools',
           'risk_common': 'An authorized client can request desktop and browser observations or actions permitted by the '
                          "selected local mode. This does not waive the application's other authorization gates. If you did not "
                          'initiate this connection, deny it.',
           'risk_safe': 'Safe Daily limits actions according to local access policy.',
           'risk_full': 'Full Access is high risk: the client can request broader computer control, including non-isolated shell commands (not an OS sandbox). Approve only a connection you initiated and trust. By default each command requires local approval; only a matching, unexpired L3 preauthorization explicitly saved in the console avoids repeat prompts.',
           'code_label': '6-digit code from the local console',
           'code_help': 'First confirm this exact request in the opencomputeruse console on your computer, then enter its '
                        'one-time code here. Never share the code with an agent or another person.',
           'deny': 'Deny',
           'approve': 'Approve authorization',
           'error_generic': 'Unable to complete authorization. Start again from your client if you intended to connect.',
           'invalid_client': 'The client is not recognized. (invalid_client)',
           'invalid_redirect_uri': 'The callback does not match the registered client. (invalid_redirect_uri)',
           'invalid_form': 'Invalid authorization form. Start again from your client.',
           'expired': 'This request is missing or expired. Start again from your client.',
           'invalid_action': 'Invalid authorization decision.',
           'too_many_attempts': 'Too many incorrect code attempts. This request is invalidated.',
           'rate_limited': 'Too many requests. Wait, then start a new connection.',
           'pending_authorization_exists': 'Another authorization request is already waiting for approval. First deny or clear the pending request in the opencomputeruse console on your computer, then start a new connection.',
           'local_approval_required': 'This request has not been explicitly approved in the local console.',
           'code_mismatch': 'The code does not match. Attempts remaining: {remaining}.',
           'access_denied': 'Authorization denied. No authorization was granted.',
           'request_changed': 'The request or its connection changed. Start a new connection.',
           'not_available': 'Authorization is unavailable. No authorization was granted.'},
 'zh-CN': {'title': 'opencomputeruse 授权确认',
           'failure': 'OAuth 授权失败',
           'safe': '安全日常',
           'full': '完全访问',
           'client': '客户端名称（由客户端自报）',
           'unverified': '客户端名称是自报信息，不代表身份已经验证。请核对来源以及自己发起的连接。',
           'client_id': '客户端标识',
           'issuer': '授权服务器来源',
           'resource': 'MCP 资源来源',
           'callback': '回调来源',
           'scope': '请求的授权范围',
           'mcp_tools': 'MCP 工具',
           'risk_common': '获得授权的客户端可依据本机选择的模式请求桌面及浏览器观察或操作。本次授权不会跳过应用的其他授权门禁。如果并非你发起连接，请拒绝。',
           'risk_safe': '安全日常按本机访问策略限制操作。',
           'risk_full': '完全访问属于高风险模式。客户端可请求更广泛的计算机控制，包括非隔离 Shell 命令（非操作系统沙箱）。仅批准自己发起并信任的连接。 默认逐条本机确认；仅明确保存且匹配、未过期的控制台 L3 预授权免重复弹窗。',
           'code_label': '本机控制台的 6 位验证码',
           'code_help': '先在本机 opencomputeruse 控制台确认这一具体请求，再在此输入一次性验证码。不要将验证码分享给 Agent 或他人。',
           'deny': '拒绝',
           'approve': '批准授权',
           'error_generic': '无法完成授权。如果确实要连接，请从客户端重新发起。',
           'invalid_client': '无效的客户端 (invalid_client)。',
           'invalid_redirect_uri': '回调地址与已注册客户端不匹配 (invalid_redirect_uri)。',
           'invalid_form': '无效的授权表单，请从客户端重新发起。',
           'expired': '授权请求不存在或已过期，请从客户端重新发起。',
           'invalid_action': '无效的授权操作。',
           'too_many_attempts': '验证码错误次数过多，本次请求已作废。',
           'rate_limited': '请求过于频繁，请稍后重新连接。',
           'pending_authorization_exists': '已有待确认的授权请求。请先在 opencomputeruse 控制台拒绝或清除当前待审请求，再重新发起连接。',
           'local_approval_required': '该请求尚未在本机控制台明确批准。',
           'code_mismatch': '验证码不匹配，剩余 {remaining} 次机会。',
           'access_denied': '已拒绝，未授予授权。',
           'request_changed': '请求或连接已发生变化，请重新发起连接。',
           'not_available': '当前无法授权，未授予授权。'},
 'zh-TW': {'title': 'opencomputeruse 授權確認',
           'failure': 'OAuth 授權失敗',
           'safe': '安全日常',
           'full': '完全存取',
           'client': '用戶端名稱（由用戶端自報）',
           'unverified': '用戶端名稱為自報資訊，不代表身分已驗證。請核對來源及自己發起的連線。',
           'client_id': '用戶端識別碼',
           'issuer': '授權伺服器來源',
           'resource': 'MCP 資源來源',
           'callback': '回呼來源',
           'scope': '要求的授權範圍',
           'mcp_tools': 'MCP 工具',
           'risk_common': '獲授權的用戶端可依本機所選模式要求桌面和瀏覽器觀察或操作。本次授權不會略過應用程式的其他授權關卡。若非你發起連線，請拒絕。',
           'risk_safe': '安全日常依本機存取原則限制操作。',
           'risk_full': '完全存取為高風險模式。用戶端可要求更廣泛的電腦控制，包括非隔離 Shell 指令（非作業系統沙箱）。僅批准自己發起並信任的連線。 預設逐條在本機確認；僅明確儲存且相符、未過期的控制台 L3 預先授權免重複彈窗。',
           'code_label': '本機控制台的 6 位數驗證碼',
           'code_help': '先在本機 opencomputeruse 控制台確認這一具體要求，再於此輸入一次性驗證碼。請勿將驗證碼分享給 Agent 或他人。',
           'deny': '拒絕',
           'approve': '批准授權',
           'error_generic': '無法完成授權。若你確實要連線，請從用戶端重新發起。',
           'invalid_client': '無效的用戶端 (invalid_client)。',
           'invalid_redirect_uri': '回呼位址與已註冊的用戶端不符 (invalid_redirect_uri)。',
           'invalid_form': '無效的授權表單，請從用戶端重新發起。',
           'expired': '授權要求不存在或已過期，請從用戶端重新發起。',
           'invalid_action': '無效的授權操作。',
           'too_many_attempts': '驗證碼錯誤次數過多，本次要求已作廢。',
           'rate_limited': '要求過於頻繁，請稍後重新連線。',
           'pending_authorization_exists': '已有待確認的授權要求。請先在 opencomputeruse 控制台拒絕或清除目前的待審要求，再重新發起連線。',
           'local_approval_required': '這項要求尚未在本機控制台明確批准。',
           'code_mismatch': '驗證碼不符，剩餘 {remaining} 次機會。',
           'access_denied': '授權已拒絕，未授予權限。',
           'request_changed': '要求或連線已變更，請重新發起連線。',
           'not_available': '目前無法授權，未授予權限。'},
 'ja-JP': {'title': 'opencomputeruse の認可確認',
           'failure': 'OAuth 認可に失敗しました',
           'safe': 'セーフモード',
           'full': 'フルアクセス',
           'client': 'クライアント名（自己申告）',
           'unverified': 'クライアント名は自己申告であり、身元を証明するものではありません。オリジンと自分が開始した接続を確認してください。',
           'client_id': 'クライアント識別子',
           'issuer': '認可サーバーのオリジン',
           'resource': 'MCP リソースのオリジン',
           'callback': 'コールバックのオリジン',
           'scope': '要求された認可範囲',
           'mcp_tools': 'MCP ツール',
           'risk_common': '認可されたクライアントは、選択したローカルモードで許可されるデスクトップやブラウザーの情報取得や操作を要求できます。他の認可手順は省略されません。自分で開始していない接続は拒否してください。',
           'risk_safe': 'セーフモードではローカルのアクセス方針に従って操作を制限します。',
           'risk_full': 'フルアクセスは高リスクです。OS サンドボックスではない非隔離 Shell コマンドを含め、より広範なコンピューター操作を要求できます。自分で開始し信頼できる接続だけを認可してください。 既定ではコマンドごとにローカル確認が必要です。コンソールで明示的に保存し、条件に一致し有効期限内の L3 事前承認のみ、再確認を省略できます。',
           'code_label': 'ローカルコンソールに表示された6桁のコード',
           'code_help': 'まず自分のコンピューターの opencomputeruse コンソールでこの要求を確認し、次にここにワンタイムコードを入力してください。コードをエージェントや他人に共有しないでください。',
           'deny': '拒否',
           'approve': '認可を承認',
           'error_generic': '認可を完了できませんでした。接続する場合はクライアントから再度開始してください。',
           'invalid_client': '認識できないクライアントです (invalid_client)。',
           'invalid_redirect_uri': 'コールバックが登録済みクライアントと一致しません (invalid_redirect_uri)。',
           'invalid_form': '無効な認可フォームです。クライアントから再度開始してください。',
           'expired': '要求が存在しないか期限切れです。クライアントから再度開始してください。',
           'invalid_action': '無効な認可操作です。',
           'too_many_attempts': 'コードの誤入力が上限に達したため要求を無効にしました。',
           'rate_limited': '要求が多すぎます。時間をおいて再接続してください。',
           'pending_authorization_exists': '承認待ちの認可要求があります。先に opencomputeruse コンソールで保留中の要求を拒否または解除してから、もう一度接続してください。',
           'local_approval_required': 'この要求はまだローカルコンソールで明示的に承認されていません。',
           'code_mismatch': 'コードが一致しません。残り {remaining} 回です。',
           'access_denied': '認可を拒否しました。権限は付与されていません。',
           'request_changed': '要求または接続が変わりました。新たに接続してください。',
           'not_available': '認可できません。権限は付与されていません。'},
 'ko-KR': {'title': 'opencomputeruse 권한 부여 확인',
           'failure': 'OAuth 권한 부여 실패',
           'safe': '안전 모드',
           'full': '전체 액세스',
           'client': '클라이언트 이름(자체 신고)',
           'unverified': '클라이언트 이름은 자체 신고 정보이며 신원을 입증하지 않습니다. 출처와 본인이 시작한 연결을 확인하세요.',
           'client_id': '클라이언트 식별자',
           'issuer': '권한 부여 서버 출처',
           'resource': 'MCP 리소스 출처',
           'callback': '콜백 출처',
           'scope': '요청된 권한 범위',
           'mcp_tools': 'MCP 도구',
           'risk_common': '권한을 받은 클라이언트는 선택한 로컬 모드에서 허용하는 데스크톱 및 브라우저 관찰이나 작업을 요청할 수 있습니다. 다른 권한 확인 절차는 생략되지 않습니다. 본인이 시작하지 않은 '
                          '연결은 거부하세요.',
           'risk_safe': '안전 모드는 로컬 액세스 정책에 따라 작업을 제한합니다.',
           'risk_full': '전체 액세스는 고위험 모드입니다. OS 샌드박스가 아닌 비격리 Shell 명령을 포함한 더 광범위한 컴퓨터 제어를 요청할 수 있습니다. 본인이 시작하고 신뢰하는 연결만 승인하세요. 기본적으로 각 명령을 로컬에서 확인해야 하며, 콘솔에 명시적으로 저장한 일치하고 만료되지 않은 L3 사전 승인만 반복 확인을 생략합니다.',
           'code_label': '로컬 콘솔의 6자리 코드',
           'code_help': '먼저 컴퓨터의 opencomputeruse 콘솔에서 이 요청을 확인한 다음 여기에 일회용 코드를 입력하세요. 코드를 에이전트나 다른 사람과 공유하지 마세요.',
           'deny': '거부',
           'approve': '권한 부여 승인',
           'error_generic': '권한 부여를 완료할 수 없습니다. 연결하려면 클라이언트에서 다시 시작하세요.',
           'invalid_client': '인식할 수 없는 클라이언트입니다 (invalid_client).',
           'invalid_redirect_uri': '콜백이 등록된 클라이언트와 일치하지 않습니다 (invalid_redirect_uri).',
           'invalid_form': '유효하지 않은 양식입니다. 클라이언트에서 다시 시작하세요.',
           'expired': '요청이 없거나 만료되었습니다. 클라이언트에서 다시 시작하세요.',
           'invalid_action': '유효하지 않은 권한 부여 작업입니다.',
           'too_many_attempts': '코드 오류 횟수가 초과되어 요청이 무효화되었습니다.',
           'rate_limited': '요청이 너무 많습니다. 잠시 후 다시 연결하세요.',
           'pending_authorization_exists': '승인 대기 중인 권한 요청이 이미 있습니다. 먼저 opencomputeruse 콘솔에서 대기 중인 요청을 거부하거나 해제한 뒤 다시 연결하세요.',
           'local_approval_required': '이 요청은 아직 로컬 콘솔에서 명시적으로 승인되지 않았습니다.',
           'code_mismatch': '코드가 일치하지 않습니다. 남은 기회: {remaining}회.',
           'access_denied': '권한 부여를 거부했습니다. 권한이 부여되지 않았습니다.',
           'request_changed': '요청 또는 연결이 변경되었습니다. 새로 연결하세요.',
           'not_available': '권한 부여를 사용할 수 없습니다. 권한이 부여되지 않았습니다.'},
 'fr-FR': {'title': 'Autorisation opencomputeruse',
           'failure': 'Échec de l’autorisation OAuth',
           'safe': 'Mode sûr',
           'full': 'Accès complet',
           'client': 'Nom du client (autodéclaré)',
           'unverified': 'Le nom est déclaré par le client et ne prouve pas son identité. Vérifiez les origines et la connexion '
                         'que vous avez initiée.',
           'client_id': 'Identifiant du client',
           'issuer': 'Origine du serveur d’autorisation',
           'resource': 'Origine de la ressource MCP',
           'callback': 'Origine du retour',
           'scope': 'Portée demandée',
           'mcp_tools': 'Outils MCP',
           'risk_common': 'Un client autorisé peut demander des observations ou des actions sur le bureau et le navigateur '
                          'permises par le mode local choisi. Les autres contrôles d’autorisation restent en vigueur. Refusez si '
                          'vous n’avez pas initié cette connexion.',
           'risk_safe': 'Le mode sûr limite les actions selon la politique d’accès locale.',
           'risk_full': 'L’accès complet présente un risque élevé : le client peut demander un contrôle plus étendu, notamment des commandes Shell non isolées sans bac à sable système. N’approuvez qu’une connexion que vous avez initiée et à laquelle vous faites confiance. Par défaut, chaque commande exige une confirmation locale ; seule une préautorisation L3 explicite, correspondante et non expirée enregistrée dans la console évite une nouvelle confirmation.',
           'code_label': 'Code à 6 chiffres de la console locale',
           'code_help': 'Confirmez d’abord cette demande précise dans la console opencomputeruse de votre ordinateur, puis '
                        'saisissez ici son code à usage unique. Ne partagez jamais ce code avec un agent ou une autre personne.',
           'deny': 'Refuser',
           'approve': 'Approuver l’autorisation',
           'error_generic': 'Impossible de terminer l’autorisation. Si vous souhaitiez vous connecter, recommencez depuis votre '
                            'client.',
           'invalid_client': 'Client inconnu (invalid_client).',
           'invalid_redirect_uri': 'Le retour ne correspond pas au client enregistré (invalid_redirect_uri).',
           'invalid_form': 'Formulaire invalide. Recommencez depuis votre client.',
           'expired': 'Demande introuvable ou expirée. Recommencez depuis votre client.',
           'invalid_action': 'Décision d’autorisation invalide.',
           'too_many_attempts': 'Trop d’erreurs de code. Cette demande a été invalidée.',
           'rate_limited': 'Trop de demandes. Patientez puis réessayez la connexion.',
           'pending_authorization_exists': 'Une autre demande d’autorisation est déjà en attente. Refusez ou effacez d’abord la demande en attente dans la console opencomputeruse, puis recommencez.',
           'local_approval_required': 'Cette demande n’a pas encore été explicitement approuvée dans la console locale.',
           'code_mismatch': 'Le code ne correspond pas. Essais restants : {remaining}.',
           'access_denied': 'Autorisation refusée. Aucun droit accordé.',
           'request_changed': 'La demande ou la connexion a changé. Démarrez une nouvelle connexion.',
           'not_available': 'Autorisation indisponible. Aucun droit accordé.'},
 'de-DE': {'title': 'opencomputeruse – Autorisierung',
           'failure': 'OAuth-Autorisierung fehlgeschlagen',
           'safe': 'Sicherer Modus',
           'full': 'Vollzugriff',
           'client': 'Clientname (Selbstauskunft)',
           'unverified': 'Der Client gibt seinen Namen selbst an; dies ist kein Identitätsnachweis. Prüfen Sie die Ursprünge und '
                         'die von Ihnen gestartete Verbindung.',
           'client_id': 'Clientkennung',
           'issuer': 'Ursprung des Autorisierungsservers',
           'resource': 'Ursprung der MCP-Ressource',
           'callback': 'Callback-Ursprung',
           'scope': 'Angeforderter Berechtigungsumfang',
           'mcp_tools': 'MCP-Werkzeuge',
           'risk_common': 'Ein autorisierter Client kann Desktop- und Browserbeobachtungen oder Aktionen anfordern, die der '
                          'gewählte lokale Modus erlaubt. Andere Autorisierungskontrollen bleiben bestehen. Lehnen Sie ab, wenn '
                          'Sie diese Verbindung nicht selbst gestartet haben.',
           'risk_safe': 'Der sichere Modus begrenzt Aktionen gemäß der lokalen Zugriffsrichtlinie.',
           'risk_full': 'Vollzugriff ist riskant: Der Client kann umfangreichere Rechnersteuerung anfordern, auch nicht isolierte Shell-Befehle, ohne Betriebssystem-Sandbox. Genehmigen Sie nur selbst gestartete, vertrauenswürdige Verbindungen. Standardmäßig ist jeder Befehl lokal zu bestätigen; nur eine ausdrücklich in der Konsole gespeicherte, passende und gültige L3-Vorabgenehmigung erspart erneute Rückfragen.',
           'code_label': '6-stelliger Code aus der lokalen Konsole',
           'code_help': 'Bestätigen Sie zuerst diese konkrete Anfrage in der opencomputeruse-Konsole Ihres Computers. Geben '
                        'Sie danach hier den Einmalcode ein. Teilen Sie den Code niemals mit einem Agenten oder einer anderen '
                        'Person.',
           'deny': 'Ablehnen',
           'approve': 'Autorisierung genehmigen',
           'error_generic': 'Die Autorisierung konnte nicht abgeschlossen werden. Starten Sie die Verbindung bei Bedarf erneut '
                            'über Ihren Client.',
           'invalid_client': 'Unbekannter Client (invalid_client).',
           'invalid_redirect_uri': 'Der Callback stimmt nicht mit dem registrierten Client überein (invalid_redirect_uri).',
           'invalid_form': 'Ungültiges Autorisierungsformular. Starten Sie erneut über Ihren Client.',
           'expired': 'Anfrage fehlt oder ist abgelaufen. Starten Sie erneut über Ihren Client.',
           'invalid_action': 'Ungültige Autorisierungsentscheidung.',
           'too_many_attempts': 'Zu viele falsche Codeversuche. Diese Anfrage wurde ungültig gemacht.',
           'rate_limited': 'Zu viele Anfragen. Warten Sie und verbinden Sie sich erneut.',
           'pending_authorization_exists': 'Eine andere Autorisierungsanfrage wartet bereits. Lehnen Sie die ausstehende Anfrage zuerst in der opencomputeruse-Konsole ab oder löschen Sie sie, und starten Sie dann neu.',
           'local_approval_required': 'Diese Anfrage wurde noch nicht ausdrücklich in der lokalen Konsole genehmigt.',
           'code_mismatch': 'Der Code stimmt nicht überein. Verbleibende Versuche: {remaining}.',
           'access_denied': 'Autorisierung abgelehnt. Keine Berechtigung erteilt.',
           'request_changed': 'Anfrage oder Verbindung hat sich geändert. Starten Sie eine neue Verbindung.',
           'not_available': 'Autorisierung nicht verfügbar. Keine Berechtigung erteilt.'},
 'it-IT': {'title': 'Autorizzazione opencomputeruse',
           'failure': 'Autorizzazione OAuth non riuscita',
           'safe': 'Modalità sicura',
           'full': 'Accesso completo',
           'client': 'Nome del client (autodichiarato)',
           'unverified': 'Il client dichiara direttamente il proprio nome, che non ne dimostra l’identità. Verifica le origini e '
                         'la connessione che hai avviato.',
           'client_id': 'Identificatore del client',
           'issuer': 'Origine del server di autorizzazione',
           'resource': 'Origine della risorsa MCP',
           'callback': 'Origine del callback',
           'scope': 'Ambito richiesto',
           'mcp_tools': 'Strumenti MCP',
           'risk_common': 'Un client autorizzato può richiedere osservazioni o azioni sul desktop e nel browser consentite dalla '
                          'modalità locale selezionata. Gli altri controlli di autorizzazione restano validi. Nega l’accesso se '
                          'non hai avviato questa connessione.',
           'risk_safe': 'La modalità sicura limita le azioni secondo i criteri di accesso locali.',
           'risk_full': 'L’accesso completo comporta rischi elevati: il client può richiedere un controllo più ampio del computer, compresi comandi Shell non isolati senza sandbox del sistema operativo. Approva solo connessioni che hai avviato e di cui ti fidi. Per impostazione predefinita ogni comando richiede conferma locale; solo una preautorizzazione L3 esplicita, corrispondente e non scaduta salvata nella console evita una nuova richiesta.',
           'code_label': 'Codice a 6 cifre dalla console locale',
           'code_help': 'Conferma prima questa precisa richiesta nella console opencomputeruse del tuo computer, poi inserisci '
                        'qui il codice monouso. Non condividere mai il codice con un agente o un’altra persona.',
           'deny': 'Nega',
           'approve': 'Approva l’autorizzazione',
           'error_generic': 'Impossibile completare l’autorizzazione. Se vuoi connetterti, riparti dal client.',
           'invalid_client': 'Client sconosciuto (invalid_client).',
           'invalid_redirect_uri': 'Il callback non corrisponde al client registrato (invalid_redirect_uri).',
           'invalid_form': 'Modulo non valido. Riparti dal client.',
           'expired': 'Richiesta assente o scaduta. Riparti dal client.',
           'invalid_action': 'Decisione di autorizzazione non valida.',
           'too_many_attempts': 'Troppi tentativi con un codice errato. La richiesta è stata invalidata.',
           'rate_limited': 'Troppe richieste. Attendi e riprova la connessione.',
           'pending_authorization_exists': 'È già presente una richiesta di autorizzazione in sospeso. Rifiuta o cancella prima la richiesta nella console opencomputeruse, poi riprova.',
           'local_approval_required': 'La richiesta non è ancora stata approvata esplicitamente nella console locale.',
           'code_mismatch': 'Il codice non corrisponde. Tentativi rimanenti: {remaining}.',
           'access_denied': 'Autorizzazione negata. Nessun diritto concesso.',
           'request_changed': 'La richiesta o la connessione è cambiata. Avvia una nuova connessione.',
           'not_available': 'Autorizzazione non disponibile. Nessun diritto concesso.'},
 'ru-RU': {'title': 'Авторизация opencomputeruse',
           'failure': 'Не удалось выполнить авторизацию OAuth',
           'safe': 'Безопасный режим',
           'full': 'Полный доступ',
           'client': 'Имя клиента (указано самим клиентом)',
           'unverified': 'Имя указано самим клиентом и не подтверждает его личность. Проверьте источники и начатое вами '
                         'подключение.',
           'client_id': 'Идентификатор клиента',
           'issuer': 'Источник сервера авторизации',
           'resource': 'Источник ресурса MCP',
           'callback': 'Источник обратного вызова',
           'scope': 'Запрошенная область доступа',
           'mcp_tools': 'Инструменты MCP',
           'risk_common': 'Авторизованный клиент может запрашивать наблюдения или действия на рабочем столе и в браузере, '
                          'разрешённые выбранным локальным режимом. Другие проверки авторизации сохраняются. Если вы не начинали '
                          'подключение, отклоните запрос.',
           'risk_safe': 'Безопасный режим ограничивает действия в соответствии с локальной политикой доступа.',
           'risk_full': 'Полный доступ связан с высоким риском: клиент может запрашивать расширенное управление компьютером, включая неизолированные команды Shell, без песочницы ОС. Одобряйте только начатые вами подключения, которым доверяете. По умолчанию каждая команда требует локального подтверждения; только явно сохранённое в консоли подходящее и действующее предварительное разрешение L3 исключает повторный запрос.',
           'code_label': '6-значный код из локальной консоли',
           'code_help': 'Сначала подтвердите именно этот запрос в консоли opencomputeruse на своём компьютере, затем введите '
                        'здесь одноразовый код. Никогда не передавайте код агенту или другому человеку.',
           'deny': 'Отклонить',
           'approve': 'Одобрить авторизацию',
           'error_generic': 'Не удалось завершить авторизацию. Если вы хотите подключиться, начните заново из клиента.',
           'invalid_client': 'Неизвестный клиент (invalid_client).',
           'invalid_redirect_uri': 'Обратный вызов не соответствует зарегистрированному клиенту (invalid_redirect_uri).',
           'invalid_form': 'Недопустимая форма авторизации. Начните заново из клиента.',
           'expired': 'Запрос отсутствует или просрочен. Начните заново из клиента.',
           'invalid_action': 'Недопустимое решение об авторизации.',
           'too_many_attempts': 'Слишком много неверных попыток ввода кода. Запрос аннулирован.',
           'rate_limited': 'Слишком много запросов. Подождите и подключитесь снова.',
           'pending_authorization_exists': 'Другой запрос на авторизацию уже ожидает подтверждения. Сначала отклоните или очистите ожидающий запрос в консоли opencomputeruse, затем повторите подключение.',
           'local_approval_required': 'Этот запрос ещё не был явно одобрен в локальной консоли.',
           'code_mismatch': 'Код не совпадает. Осталось попыток: {remaining}.',
           'access_denied': 'Авторизация отклонена. Права не предоставлены.',
           'request_changed': 'Запрос или подключение изменились. Начните новое подключение.',
           'not_available': 'Авторизация недоступна. Права не предоставлены.'}}

FALLBACK_LOCALE = "en-US"
# A narrow language-range parser, not a browser/user supplied locale preference.
_LANGUAGE_RANGE = re.compile(r"([A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8}){0,2})(?:\s*;\s*q=(0(?:\.\d{1,3})?|1(?:\.0{1,3})?))?\Z")


def select_locale(data_dir: Path, install_dir: Path, accept_language: str = "") -> str:
    """The local console preference, package marker and OS outrank remote input."""
    # The updater imports oauth; do not import its locale helpers at module load.
    from .updater import _read_locale_marker, _detect_os_locale, normalize_supported_locale
    for path in (data_dir / "ui-preferences.json", install_dir / "package-locale.json"):
        if (locale := _read_locale_marker(path)) in TEXT:
            return locale
    if (locale := _detect_os_locale()) in TEXT:
        return locale
    # If the owner has no local locale, accept only finite, recognized text tags.
    # There is no effect on authorization or the pending request.
    if not isinstance(accept_language, str) or len(accept_language) > 512:
        return FALLBACK_LOCALE
    choices = []
    for index, part in enumerate(accept_language.split(",")[:16]):
        match = _LANGUAGE_RANGE.fullmatch(part.strip())
        if not match:
            continue
        tag, quality = match.groups()
        locale = normalize_supported_locale(tag)
        q = float(quality) if quality is not None else 1.0
        if locale in TEXT and q > 0:
            choices.append((q, -index, locale))
    return max(choices)[2] if choices else FALLBACK_LOCALE


def validated_locale(locale: str) -> str:
    return locale if isinstance(locale, str) and locale in TEXT else FALLBACK_LOCALE


def escape(value: str) -> str:
    return html.escape(value, quote=True)


def display_name(value: str) -> str:
    # Untrusted presentation label, never an authority. Remove control/Bidi
    # formatting characters; normalize whitespace and cap its visual size.
    if not isinstance(value, str):
        return "MCP Client"
    return " ".join("".join(ch if not unicodedata.category(ch).startswith("C") else " "
                            for ch in value[:120]).split()) or "MCP Client"


def display_origin(value: str) -> str:
    """Only the HTTP(S) source origin; no path/query/fragment or credentials."""
    if not isinstance(value, str) or len(value) > 4096:
        return "—"
    try:
        parsed = urlsplit(value)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username is not None or parsed.password is not None:
            return "—"
        host = parsed.hostname.encode("idna").decode("ascii").lower()
        if not re.fullmatch(r"[a-z0-9.:-]+", host):
            return "—"
        port = parsed.port
        if ":" in host:
            host = "[" + host + "]"
        return f"{parsed.scheme}://{host}" + (f":{port}" if port is not None else "")
    except (ValueError, UnicodeError):
        return "—"


def display_client_id(value: str) -> str:
    # Standard DCR IDs are public identifiers. For other arbitrary identifiers
    # show only their stable fingerprint (and origin if a metadata-document URL).
    if not isinstance(value, str):
        return "—"
    if re.fullmatch(r"gcu-client-[A-Za-z0-9_-]{1,96}", value):
        return value
    origin = display_origin(value)
    marker = sha256(value.encode("utf-8", "replace")).hexdigest()[:16]
    return (origin + " · " if origin != "—" else "") + "SHA-256 " + marker


_PAGE_HEADERS = {
    "Cache-Control": "no-store",
    "Pragma": "no-cache",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'unsafe-inline'; "
        "form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
    ),
}


def page_response(body: str, status_code: int, locale: str) -> HTMLResponse:
    return HTMLResponse(body, status_code=status_code,
                        headers={**_PAGE_HEADERS, "Content-Language": locale})


# Compatibility with the previous internal stable error messages. Other text is
# never rendered verbatim: validation errors may originate from external input.
_LEGACY_ERRORS = {
    "无效的客户端 (invalid_client)": "invalid_client",
    "无效的回调地址 (invalid_redirect_uri)": "invalid_redirect_uri",
    "无效的表单请求。": "invalid_form",
    "授权请求不存在或已过期，请重新发起连接。": "expired",
    "未知操作。": "invalid_action",
    "本机验证码错误次数过多，本次授权请求已作废。": "too_many_attempts",
}
ERROR_KEYS = frozenset({
    "error_generic", "invalid_client", "invalid_redirect_uri", "invalid_form",
    "expired", "invalid_action", "too_many_attempts", "rate_limited",
    "pending_authorization_exists",
    "local_approval_required", "code_mismatch", "access_denied", "request_changed",
    "not_available"
})


def error_text(locale: str, key: str, *, remaining_attempts: int | None = None) -> str:
    if not isinstance(key, str):
        key = "error_generic"
    key = _LEGACY_ERRORS.get(key, key)
    if key.startswith("本机 6 位验证码不匹配"):
        key = "code_mismatch"
    if key not in ERROR_KEYS:
        key = "error_generic"
    if key == "code_mismatch":
        # Count is derived from server state, never interpolated from text.
        remaining = remaining_attempts if type(remaining_attempts) is int and 0 <= remaining_attempts <= 100 else None
        if remaining is None:
            return TEXT[locale]["invalid_form"]
        return TEXT[locale][key].format(remaining=remaining)
    return TEXT[locale][key]


_STYLE = """
  * {box-sizing:border-box}
  body {font-family:system-ui,sans-serif;background:#0f172a;color:#e2e8f0;margin:0;padding:20px;display:flex;justify-content:center;align-items:center;min-height:100vh}
  main {background:#1e293b;border:1px solid #334155;border-radius:14px;max-width:580px;width:100%;padding:24px}
  h1 {font-size:20px;margin:0 0 14px;color:#f8fafc}
  .badge {display:inline-block;font-size:13px;padding:4px 9px;border-radius:8px;background:#334155;color:#e2e8f0}
  .warning,.err {border-left:4px solid #fbbf24;background:#302415;padding:12px;margin:14px 0;line-height:1.55}
  .err {border-color:#f87171;background:#491e28}
  dl {background:#0f172a;padding:12px;border-radius:8px;line-height:1.5}
  dt {font-weight:600;color:#cbd5e1;margin:6px 0 2px}
  dd {margin:0 0 6px;overflow-wrap:anywhere;unicode-bidi:isolate}
  p {line-height:1.55;overflow-wrap:anywhere}
  label {display:block;margin:12px 0 6px}
  input[type=text] {width:100%;padding:10px 12px;border:1px solid #94a3b8;border-radius:8px;background:#0f172a;color:#fff;font-size:18px;letter-spacing:4px;text-align:center}
  .actions {display:flex;flex-wrap:wrap;gap:10px;margin-top:16px}
  button {flex:1;min-width:140px;padding:12px;border:1px solid #94a3b8;border-radius:8px;font-size:14px;font-weight:600;background:#334155;color:#f8fafc;cursor:pointer}
  .deny {border-color:#e2e8f0}
  button:focus-visible,input:focus-visible {outline:3px solid #fbbf24;outline-offset:3px}
"""


def _document(locale, title, content):
    return f"""<!doctype html>
<html lang="{escape(locale)}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{escape(title)}</title><style>{_STYLE}</style></head>
<body><main>{content}</main></body></html>"""


def consent_page(pending, *, locale: str, access_mode: str, issuer: str,
                 authorization_endpoint: str, error_message=None,
                 remaining_attempts=None, status_code=200) -> HTMLResponse:
    loc = validated_locale(locale)
    words = TEXT[loc]
    e = lambda key: escape(words[key])
    path = urlsplit(authorization_endpoint).path
    # Only submit back to the exact configured route on the same origin.
    # No arbitrary redirect target or absolute URL is included.
    if not path.startswith("/") or path.startswith("//") or "\\" in path or any(ch.isspace() for ch in path):
        return failure_page("not_available", locale=loc, status_code=400)
    risk = "risk_full" if access_mode == "full" else "risk_safe"
    mode = "full" if access_mode == "full" else "safe"
    entries = [
        ("client", display_name(pending.client.client_name)),
        ("client_id", display_client_id(pending.client.client_id)),
        ("issuer", display_origin(issuer)),
        ("resource", display_origin(pending.resource)),
        ("callback", display_origin(pending.redirect_uri)),
        ("scope", words["mcp_tools"] + " (mcp:tools)"),
    ]
    rows = "".join(f"<dt>{e(k)}</dt><dd><bdi>{escape(v)}</bdi></dd>" for k, v in entries)
    err = (f'<div class="err" role="alert">{escape(error_text(loc, error_message, remaining_attempts=remaining_attempts))}</div>'
           if error_message else "")
    # The request identifier is the sole opaque field necessary for the POST.
    # Never render the local code, proof nonce, PKCE challenge, token, client
    # secret, state, arbitrary error text, or redirect URL queries/paths.
    content = f"""<h1>{e("title")}</h1>
<div class="badge">{e(mode)}</div>
<div class="warning"><p>{e("risk_common")}</p><p>{e(risk)}</p></div>
{err}<p>{e("unverified")}</p><dl>{rows}</dl>
<form method="post" action="{escape(path)}">
<input type="hidden" name="req_id" value="{escape(pending.req_id)}">
<p>{e("code_help")}</p>
<label for="local_code">{e("code_label")}</label>
<input id="local_code" name="local_code" type="text" inputmode="numeric" pattern="[0-9]{{6}}" maxlength="6" autocomplete="off">
<div class="actions"><button class="deny" type="submit" name="action" value="deny">{e("deny")}</button>
<button class="approve" type="submit" name="action" value="approve">{e("approve")}</button></div>
</form>"""
    return page_response(_document(loc, words["title"], content), status_code, loc)


def failure_page(key: str, *, locale: str, status_code: int = 400) -> HTMLResponse:
    loc = validated_locale(locale)
    title = TEXT[loc]["failure"]
    content = f'<h1>{escape(title)}</h1><p role="alert">{escape(error_text(loc, key))}</p>'
    return page_response(_document(loc, title, content), status_code, loc)
