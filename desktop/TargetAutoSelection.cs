using System;
using System.Collections.Generic;
using System.Linq;
using System.Text;
using System.Text.RegularExpressions;

namespace OpenComputerUseDesktop
{
    // Pure local selection policy. It chooses an identity, never grants any
    // permission and never consumes an observation from an unapproved window.
    internal static class TargetAutoSelection
    {
        private static readonly HashSet<string> InternalProcesses=new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "cua-driver","codex-computer-use","consent","credentialuibroker","controlcenterdaemon",
            "shellexperiencehost","startmenuexperiencehost","searchhost","searchapp",
            "textinputhost","lockapp","dwm","winlogon","logonui","taskmgr"
        };
        private static readonly HashSet<string> SensitiveProcesses=new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "systemsettings","regedit","control","mmc","powershell","pwsh","windowsterminal","cmd","conhost","wscript",
            "cscript","wt","msiexec","runas","rundll32","lsass","keepass","keepassxc","1password","bitwarden",
            "chatgpt","codex","antigravity","deepseek harness","deepseek-harness","applicationframehost","wechat","weixin","outlook","thunderbird","teams","slack","telegram","discord"
        };
        // Match the backend trusted-private process list exactly. Win32
        // Process.ProcessName provides the executable stem rather than ".exe".
        private static readonly HashSet<string> TrustedPrivateProcesses=new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "1password","bitwarden","dingtalk","discord","feishu","hxoutlook","keepass","keepassxc","lark","mail","messenger","ms-teams","msteams","olk","outlook","qq","qqnt","signal","slack","teams","telegram","thunderbird","wechat","weixin","whatsapp"
        };
        private static readonly Regex TrustedPrivateContext=new Regex(
            @"\b(?:wechat|weixin|outlook|slack|teams|gmail|inbox|mail|email|messages?|messenger|whatsapp|telegram|discord|signal|chat|dingtalk|lark|feishu|preferences|settings|credit card|debit card|card number|cvv|cvc|banking|finance|billing|invoice|recipient|recipient address|routing number|iban|transaction|balance|amount|bitwarden|1password|keepass)\b|微信|钉钉|飛書|飞书|郵件|邮件|收件箱|私信|聊天|消息|設定|设置|偏好设置|银行卡|銀行卡|卡號|卡号|账单|帳單|金额|金額|转账|轉帳|收款人|信用卡|验证码|驗證碼|受信トレイ|メール|チャット|設定|カード番号|請求|送金|口座|받은편지함|메일|채팅|설정|카드 번호|결제|계좌|\b(?:courriel|messagerie|paramètres|facture|montant|destinataire|einstellungen|rechnung|betrag|empfänger|posta|impostazioni|fattura|importo|destinatario|почта|сообщения|настройки|сч[её]т|сумма|получатель)\b",
            RegexOptions.IgnoreCase|RegexOptions.CultureInvariant);
        private static readonly Regex SecretContext=new Regex(
            @"\b(?:password|passcode|credential|credentials|secret|security|account|administrator|admin|purchase|payment|checkout|transfer|withdraw|medical|patient|banking|brokerage|inbox|gmail|outlook|email|private chat|approve|approval|authorization|permission|install|uninstall|shutdown|bank|wallet|token|verification|mfa|otp|login|sign in|chatgpt|codex|antigravity|deepseek harness)\b|密码|口令|凭据|密钥|安全中心|管理员|账户|账号|支付|付款|转账|授权|批准|安装|卸载|关机|银行|钱包|验证码|登录|登入|邮件|郵件|私聊|微信|病历|医疗|密碼|憑據|帳戶|帳號|付款|轉帳|授權|驗證碼|パスワード|認証|決済|アカウント|비밀번호|결제|계정|mot de passe|paiement|passwort|zahlung|pagamento|пароль|платеж",
            RegexOptions.IgnoreCase|RegexOptions.CultureInvariant);
        // Match the semantic-button sensitive context and the risk classifiers
        // on original titles/goals/process labels. This is only an automatic
        // target-choice veto; backend authorization and observation gates remain
        // authoritative. Keep the verbatim policy patterns in sync with Python.
        private static readonly Regex SemanticSensitiveContext=new Regex(
            @"(?:" + @"\b(?:password|passcode|pin|otp|credential|credentials|secret|security|account|administrator|admin|purchase|buy|cart|payment|checkout|pay|order|transfer|withdraw|confirm|confirmation|approve|approval|allow|authorization|authorize|permission|permissions|install|uninstall|restart|shutdown|factory reset|renew|subscription|cancel subscription|bank|wallet|token|verification|mfa)\b|密码|口令|凭据|秘密|安全|账户|账号|支付|付款|购买|订单|转账|批准|授权|允许|确认|安装|卸载|重启|关机|订阅|验证|密碼|帳戶|帳號|憑據|安全|支付|付款|購買|訂單|轉帳|批准|授權|允許|確認|安裝|解除安裝|重新啟動|訂閱|驗證|パスワード|認証|アカウント|購入|支払い|承認|確認|許可|インストール|セキュリティ|비밀번호|암호|인증|계정|구매|결제|승인|확인|권한|설치|보안|\b(?:mot de passe|paiement|achat|autorisation|confirmer|compte|installer|sécurité|passwort|zahlung|kauf|genehmigung|bestätigen|konto|installieren|sicherheit|pagamento|acquisto|autorizzazione|conferma|conto|installare|sicurezza|пароль|плат[её]ж|покупка|подтвердить|подтверждение|разрешение|аккаунт|установка|безопасность)\b" + @")|" +
            @"(?:" + @"\b(delete|erase|destroy|discard|purge|shred|wipe)\b" + @")|" +
            @"(?:" + @"\bremove\s+(?:the\s+)?(?:file|files|folder|folders|source|project|record|records|document|documents|message|messages|email|emails|account|contact|photo|image|data|history|cache|conversation|chat|item|entry|row|version)\b|\bremove\s+from\s+(?:disk|computer|device|account)\b" + @")|" +
            @"(?:" + @"\b(clear|empty)\s+(?:the\s+)?(?:trash|recycle\s+bin|files?|folders?|data|history|records?|documents?)\b" + @")|" +
            @"(?:" + @"\b(move|send|put|drag)\s+(?:to|into)\s+(?:the\s+)?(?:recycle\s+bin|trash(?:\s+can)?)\b" + @")|" +
            @"(?:" + @"(移除|清除|清空).{0,12}(文件|文件夹|源文件|项目|记录|文档|邮件|消息|账户|账号|联系人|照片|图片|数据|历史|缓存|对话|聊天|版本|内容)" + @")|" +
            @"(?:" + @"\b(?:löschen|entfernen|supprimer|effacer|elimina|eliminare|cancella|удалить|стереть)\b|刪除|清空資源回收筒|削除|삭제|휴지통 비우기" + @")|" +
            @"(?:" + @"\b(?:checkout|check out|pay now|place order|confirm payment|change password|reset password|disable mfa|change mfa|disable two factor authentication|grant access|authorize app|allow access|upload files?|upload documents?|choose files?)\b|结账|立即支付|确认付款|提交订单|更改密码|重置密码|关闭双重验证|授权应用|授予访问权限|上传文件|选择文件" + @")|" +
            @"(?:" + @"^(?:send|post|publish|reply|submit)(?:\b|$)|\b(?:send|post)\s*(?:button|message|email|mail)\b|\b(?:send|publish|submit|share|forward|upload|execute|run command|system settings|apply changes)\b|发送|發送|傳送|传送|发布|發布|发表|發表|回复|回覆|寄出|送信|提交|アップロード|上传|上傳|转发|轉發|分享|系统设置|系統設定|修改设置|變更設定|应用更改|套用變更|执行命令|執行命令|\b(?:senden|veröffentlichen|hochladen|envoyer|publier|téléverser|invia|inviare|pubblica|pubblicare|carica|caricare|отправить|опубликовать|загрузить)\b|\b(?:ausführen|systemeinstellungen|änderungen übernehmen|exécuter|paramètres système|appliquer les modifications|esegui|impostazioni di sistema|applica modifiche|выполнить|системные настройки|применить изменения)\b|設定を変更|コマンドを実行|보내기|전송|게시|업로드|설정 변경|명령 실행" + @")|" +
            @"(?:" + @"删除|移除文件|移除项目|移除记录|移除文档|移到回收站|移至回收站|清空回收站|清空废纸篓|清空垃圾桶|清空文件|清空数据|清空历史|永久清除|永久删除|彻底清除|彻底删除|擦除|抹除|销毁|丢弃" + @")|" +
            @"(?:" + @"^(?:清空|清除|移除)$" + @")",
            RegexOptions.IgnoreCase|RegexOptions.CultureInvariant);
        private static bool IsSensitive(string value,bool trustedWindowContext=false)
        {
            try
            {
                string text=(value??"").Normalize(NormalizationForm.FormKC);
                text=Regex.Replace(text,@"(?<=[a-z0-9])(?=[A-Z])"," ");
                text=Regex.Replace(text,@"[_-]+"," ");
                text=Regex.Replace(text,@"\s+"," ").Trim().ToLowerInvariant();
                return SecretContext.IsMatch(text)||SemanticSensitiveContext.IsMatch(text)||
                    (trustedWindowContext&&TrustedPrivateContext.IsMatch(text));
            }
            catch { return true; }
        }
        private static readonly Regex CurrentWindow=new Regex(
            @"\b(?:this|current|active|foreground)\s+(?:window|app|application)\b|当前(?:的)?(?:窗口|应用|程式|程序)|这个(?:窗口|应用)|這個(?:視窗|應用)|目前(?:的)?(?:視窗|窗口|應用)|这个界面|今の(?:ウィンドウ|アプリ)|현재\s*(?:창|앱)|fenêtre actuelle|aktuelles fenster|finestra corrente|текущее окно",
            RegexOptions.IgnoreCase|RegexOptions.CultureInvariant);
        private static readonly Regex PreviousWindow=new Regex(
            @"\b(?:same|previous|last)\s+(?:window|app|application|target)\b|刚才(?:的)?(?:窗口|应用|目标)|上次(?:的)?(?:窗口|应用|目标)|同一(?:个)?(?:窗口|应用|目标)|上一個(?:視窗|應用)|前の(?:ウィンドウ|アプリ)|이전\s*(?:창|앱)|fenêtre précédente|vorheriges fenster|finestra precedente|предыдущее окно",
            RegexOptions.IgnoreCase|RegexOptions.CultureInvariant);
        // With no recognized name, these cues suggest a specific but unknown
        // target. Don't turn a request for another app into foreground consent.
        private static readonly Regex TargetCue=new Regex(
            @"\b(?:window|application|app|browser|website|program|document|spreadsheet|tab|page|open|launch|switch to|in|on|using)\b|窗口|視窗|应用|應用|程序|浏览器|瀏覽器|网页|網頁|文档|文件|标签页|標籤頁|打开|打開|启动|啟動|切换|切換|进入|進入|(?:在|到).{1,30}(?:里|中|内|內)|ウィンドウ|アプリ|ブラウザ|開く|프로그램|브라우저|앱|ouvrez|öffnen|apri|открой",
            RegexOptions.IgnoreCase|RegexOptions.CultureInvariant);
        private static readonly Regex ActionCue=new Regex(
            @"\b(?:click|press|read|scroll|show|hide|inspect|select|type|enter|copy|find|search|check)\b|点击|點擊|点(?=一下|查看|详情|下一页|返回|搜索|帮助|展开|收起)|按下|读取|讀取|查看|顯示|显示|滚动|捲動|输入|輸入|选择|選擇|查找|检查|檢查|クリック|押して|읽어|클릭|cliquez|klick|clicca|нажми",
            RegexOptions.IgnoreCase|RegexOptions.CultureInvariant);
        private static bool NegatedBefore(string goal,int at)
        {
            string before=goal.Substring(Math.Max(0,at-28),Math.Min(28,at));
            return Regex.IsMatch(before,@"(?:\b(?:not|never|without|avoid|do not|don.t)\b|不要|禁止|别|別|不用|不使用|不应|不應).{0,14}$");
        }
        // An alternative is not an instruction to choose whichever mention
        // happens to match an installed/running app. Conjunctions may continue
        // an ordinary action, but only when the whole following clause is an
        // action with no new target cue. Treat unknown alternatives/targets
        // exactly like known ambiguous identities; no chooser-free guessing.
        private static readonly Regex AlternativeCue=new Regex(
            @"\b(?:or|either|versus|ou|oder|oppure|или)\b|或者|或是|还是|還是|或|二选一|二選一|または|もしくは|あるいは|또는|혹은",
            RegexOptions.IgnoreCase|RegexOptions.CultureInvariant);
        private static readonly Regex ContinuationCue=new Regex(
            @"\b(?:and|then|afterwards|und|dann|et|puis|e|poi|и|затем)\b|然后|然後|接着|接著|之后|之後|随后|隨後|并且|並且|以及|和|与|與|再|并|並|そして|その後|그리고|다음에|[,，;；]",
            RegexOptions.IgnoreCase|RegexOptions.CultureInvariant);
        private static readonly Regex ContinuationAction=new Regex(
            @"^(?:(?:please|also|now|just|next)\s+)*(?:\b(?:click|press|read|scroll|show|hide|inspect|select|type|enter|copy|find|search|check|report|tell|summarize|return|count|verify)\b|(?:请|請|继续|繼續)?(?:点击|點擊|点(?=一下|查看|详情|下一页|返回|搜索|帮助|展开|收起)|按下|读取|讀取|查看|顯示|显示|滚动|捲動|输入|輸入|选择|選擇|查找|检查|檢查|报告|報告|告诉|告訴|返回|总结|總結|统计|統計|计数|計數)|クリック|押して|報告|읽어|클릭|보고|cliquez|rapportez|klick|berichte|clicca|riporta|нажми|сообщи)",
            RegexOptions.IgnoreCase|RegexOptions.CultureInvariant);
        private static readonly Regex ContinuationTargetCue=new Regex(
            @"\b(?:use|activate|target|switch)\b|里(?:面)?的|裡(?:面)?的|中的|内的|內的|使用|切换|切換|激活|啟用",
            RegexOptions.IgnoreCase|RegexOptions.CultureInvariant);
        // User constraints such as “don't use physical clicks” describe how to
        // execute, not another app/window. Remove only these exact phrases;
        // any following text naming a second target is still examined.
        private static readonly Regex MouseConstraint=new Regex(
            @"\b(?:(?:do not|don.t|never|cannot|can.t)\s+use|without\s+using)\s+physical\s+(?:mouse\s+)?clicks?\b|(?:不能|不要|禁止|不允许|不允許)(?:使用|用)(?:物理|实体|實體)(?:鼠标|滑鼠)?(?:点击|點擊)",
            RegexOptions.IgnoreCase|RegexOptions.CultureInvariant);
        private static bool IsClausePunctuation(string value){return value.Length==1&&",，;；".Contains(value);}
        // Only unmistakable URL/absolute/explicit-relative paths are removed
        // from target syntax analysis. A bare "notepad/calculator" is not
        // presumed a file path; it may be an alternative app instruction.
        private static readonly Regex LiteralPath=new Regex(
            @"(?<![\p{L}\p{N}_])(?:[a-z][a-z0-9+.-]*://|[a-z]:[\\/]|\\\\|(?:\.{1,2}|~)?/)[^\s""<>]+",
            RegexOptions.IgnoreCase|RegexOptions.CultureInvariant);
        // Keep proof that a literal path was actually consumed when checking a
        // comma-separated "open <file>" action. User input cannot mint this
        // marker because Choose rejects it before replacing a path.
        private const char LiteralPathMarker='\u0001';
        private static readonly Regex LiteralOpenContinuation=new Regex(
            @"^(?:open|打开|打開)\s+\x01$",RegexOptions.IgnoreCase|RegexOptions.CultureInvariant);
        private static bool SlashLabel(string text,string left,string right,string label,bool process)
        {
            if(label.Length<2||!NamedMatch(text,label,process))return false;
            if(left.EndsWith(label,StringComparison.Ordinal))
            {
                int start=left.Length-label.Length;
                if(start==0||(!IsAsciiWord(left[start-1])&&"/\\:.".IndexOf(left[start-1])<0)||(!IsAsciiWord(label[0])&&"/\\:.".IndexOf(left[start-1])<0))
                    return NamedMatch(left,label,process);
            }
            if(right.StartsWith(label,StringComparison.Ordinal))
                return right.Length==label.Length||!IsAsciiWord(label[label.Length-1])||!IsAsciiWord(right[label.Length]);
            return false;
        }
        private static bool HasSingleSegmentAppSlash(string original,IList<TargetWindowChoice> windows)
        {
            // "/name" immediately following a named app could be an
            // alternative even if that second app is not running. A file
            // action scoped like "in notepad open /tmp" has an intervening
            // action verb and is not this app-adjacent syntax.
            foreach(Match slash in Regex.Matches(original,@"\s+/[\p{L}\p{N}_-]+(?=\s|$)"))
            {
                string left=original.Substring(0,slash.Index).TrimEnd();
                foreach(var item in windows)
                {
                    if(item==null)continue;
                    var title=Normal(item.Title);var process=Normal(item.ProcessName);
                    if((title.Length>1&&left.EndsWith(title,StringComparison.Ordinal)&&NamedMatch(left,title,false))||
                       (process.Length>1&&left.EndsWith(process,StringComparison.Ordinal)&&NamedMatch(left,process,true)))return true;
                }
            }
            return false;
        }
        private static bool HasSlashAlternative(string text,IList<TargetWindowChoice> windows)
        {
            if(Regex.IsMatch(text,@"\s+/\s+"))return true;
            for(int at=text.IndexOf('/');at>=0;at=text.IndexOf('/',at+1))
            {
                string left=text.Substring(0,at).TrimEnd(),right=text.Substring(at+1).TrimStart();
                if(left.Length==0||right.Length==0||!Char.IsLetterOrDigit(left[left.Length-1])||!Char.IsLetterOrDigit(right[0]))continue;
                foreach(var item in windows)
                    if(item!=null&&(SlashLabel(text,left,right,Normal(item.Title),false)||SlashLabel(text,left,right,Normal(item.ProcessName),true)))return true;
            }
            return false;
        }
        private static readonly Regex DistinctLocationCue=new Regex(
            @"\bin\s+(?=[\p{L}\p{N}])|\b(?:open|launch|switch to)\s+(?!(?:file|menu|dialog)\b|\S*[/\\])(?=[\p{L}\p{N}])|在(?=[\p{L}\p{N}])|(?:打开|打開|启动|啟動|切换到|切換到|进入|進入)(?!(?:文件|菜单|選單|对话框|對話框)|\S*[/\\])(?=[\p{L}\p{N}])",
            RegexOptions.IgnoreCase|RegexOptions.CultureInvariant);
        private static bool HasAmbiguousClause(string text)
        {
            if(AlternativeCue.IsMatch(text)||DistinctLocationCue.Matches(MouseConstraint.Replace(text,"")).Count>1)return true;
            var separators=ContinuationCue.Matches(text);
            for(int i=0;i<separators.Count;i++)
            {
                int start=separators[i].Index+separators[i].Length;
                int end=i+1<separators.Count?separators[i+1].Index:text.Length;
                string clause=MouseConstraint.Replace(text.Substring(start,end-start),"").Trim(' ',',','，','、',':','：',';','；','.','。','!','！');
                if(clause.Length==0)
                {
                    // Only a real recognized non-target constraint can make
                    // a continuation empty; bare unfinished conjunctions fail.
                    string raw=text.Substring(start,end-start);
                    if(MouseConstraint.IsMatch(raw))continue;
                    // "..., then ..." is one continuation, not an empty
                    // command. A trailing or repeated punctuation still fails.
                    if(i+1<separators.Count&&String.IsNullOrWhiteSpace(raw)&&
                       IsClausePunctuation(separators[i].Value)&&!IsClausePunctuation(separators[i+1].Value))continue;
                    return true;
                }
                if(LiteralOpenContinuation.IsMatch(clause))continue;
                if(!ContinuationAction.IsMatch(clause)||TargetCue.IsMatch(clause)||ContinuationTargetCue.IsMatch(clause))return true;
            }
            return false;
        }
        private static string Normal(string value)
        {
            try{return Regex.Replace((value??"").Normalize(NormalizationForm.FormKC).Trim(),@"\s+"," ").ToLowerInvariant();}
            catch{return "";}
        }
        private static bool IsAsciiWord(char value)
        {
            return (value>='a'&&value<='z')||(value>='0'&&value<='9')||value=='_';
        }
        // Model-proposed target guard: a window named under an explicit negation
        // ("do not use X", "不要用X") must never be auto-selected by a model either.
        internal static bool IsNegatedTarget(string goal, TargetWindowChoice item)
        {
            if (item == null) return true;
            try
            {
                string text = Normal(goal);
                string title = Normal(item.Title);
                string process = Normal(item.ProcessName);
                foreach (string label in new string[] { title, process })
                {
                    if (label.Length < 2) continue;
                    int at = text.IndexOf(label, StringComparison.Ordinal);
                    while (at >= 0)
                    {
                        if (NegatedBefore(text, at)) return true;
                        at = text.IndexOf(label, at + 1, StringComparison.Ordinal);
                    }
                }
                return false;
            }
            catch { return true; }
        }
        internal static bool IsSelectable(TargetWindowChoice item)
        {
            if(item==null||item.Hwnd==IntPtr.Zero||item.Pid==0||item.Started<=0)return false;
            string title=Normal(item.Title),process=Normal(item.ProcessName),cls=Normal(item.ClassName);
            if(title.Length==0||process.Length==0||cls.Length==0||InternalProcesses.Contains(process))return false;
            // WS_EX_TOOLWINDOW and WS_EX_NOACTIVATE include the unrelated cursor,
            // assistant and shell overlays that otherwise pollute EnumWindows.
            if((item.ExtendedStyle&0x08000080)!=0)return false;
            if(title.StartsWith("cua.agentcursoroverlay",StringComparison.Ordinal)||
               title=="program manager"||title=="task switching"||title=="windows default lock screen"||
               cls=="progman"||cls=="workerw"||cls=="shell_traywnd"||cls=="shell_secondarytraywnd"||
               cls=="tooltips_class32"||cls=="multitaskingviewframe")return false;
            if((process=="cmd"||process=="powershell"||process=="pwsh")&&
               (title.Contains("administrator")||title.Contains("管理员")||title.Contains("管理員")))return false;
            return true;
        }
        internal static bool IsAutomatic(TargetWindowChoice item)
        {
            if(!IsSelectable(item))return false;
            string process=Normal(item.ProcessName);
            if(process.EndsWith(".exe",StringComparison.OrdinalIgnoreCase))process=process.Substring(0,process.Length-4);
            if(SensitiveProcesses.Contains(process)||TrustedPrivateProcesses.Contains(process)||
               IsSensitive(item.Title,true)||IsSensitive(item.ProcessName,true))return false;
            // Redacted/bidi/suspicious labels cannot silently identify a target.
            if(item.Title.Length>=256||item.Title.Any(c=>Char.IsControl(c)||Char.GetUnicodeCategory(c)==System.Globalization.UnicodeCategory.Format))return false;
            if(!String.Equals(CapsuleText.Safe(item.Title,257),item.Title,StringComparison.Ordinal))return false;
            return true;
        }
        private static bool NamedMatch(string goal,string label,bool process)
        {
            if(label.Length<3 && (label.Length<2||label.Any(IsAsciiWord)))return false;
            int at=0;
            while((at=goal.IndexOf(label,at,StringComparison.Ordinal))>=0)
            {
                int end=at+label.Length;
                bool boundary=(!IsAsciiWord(label[0])||at==0||!IsAsciiWord(goal[at-1]))&&
                    (!IsAsciiWord(label[label.Length-1])||end==goal.Length||!IsAsciiWord(goal[end]));
                if(boundary)
                {
                    string before=goal.Substring(Math.Max(0,at-28),Math.Min(28,at)).TrimEnd();
                    string after=goal.Substring(end,Math.Min(20,goal.Length-end));
                    // Process aliases such as "code" are words in commands too;
                    // require scope syntax unless a full window title is named.
                    bool explicitScope=Regex.IsMatch(before,@"(?:\b(?:in|on|using|use|open|launch|switch to|activate|target)\s*|在|用|使用|打开|打開|启动|啟動|选择|選擇|切换到|切換到|进入|進入|[“""「『])$")
                        ||Regex.IsMatch(after,@"^(?:\s*(?:window\b|app\b|application\b|\.exe|窗口|視窗|应用|應用|程序|中|里|内|內|[”""」』]))")
                        ||goal==label;
                    bool targetLike=!process&&label.Length>=12&&
                        !Regex.IsMatch(before,@"(?:\b(?:click|press|read|select|type|inspect)\s*|点击|點擊|按下|选择|選擇|读取|讀取)$");
                    if(explicitScope||targetLike)return true;
                }
                at++;
            }
            return false;
        }
        // An explicit leading label must resolve uniquely, even if there is
        // already an eligible foreground window. Never search inside typed text.
        private static readonly Regex LeadingAppAction=new Regex(
            @"^(?<name>[a-z][a-z0-9._-]{2,63}|记事本|画图|计算器|资源管理器)\s*(?=输入|点击|点一下|点查看|查看|滚动|查找|选择)",
            RegexOptions.CultureInvariant);
        private static readonly Regex LocalAppAlias=new Regex(
            @"^(?:请|帮我|请帮我)?(?:打开|启动|切换到|在)\s*[“""「『]?(?<name>记事本|画图|计算器|资源管理器)(?=$|[”""」』]|窗口|里|中|然后|并|输入|点击|查看|[，,。！!])",
            RegexOptions.CultureInvariant);
        private static bool MatchesAppLabel(TargetWindowChoice item,string label)
        {
            if(label.Length==0)return false;
            string process=Normal(item.ProcessName);
            switch(label)
            {
                case "记事本": return process=="notepad";
                case "画图": return process=="mspaint";
                case "计算器": return process=="calc"||process=="calculatorapp"||process=="calculator";
                case "资源管理器": return process=="explorer";
                default: return process==label;
            }
        }
        // Parse only an explicit local app command. Never interpret a planner
        // suggestion, path, text being typed, or a choice between apps as a launch.
        internal static string OpenRequest(string goal,out bool only)
        {
            only = false;
            string text = Normal(goal).TrimEnd('。','!','！');
            if (text.Length > 1200 || AlternativeCue.IsMatch(text)) return null;
            var m=Regex.Match(text,@"^(?:请帮我|帮我|请|直接|给我)?\s*(?:打开|打開|启动|啟動|open\s+|launch\s+)\s*(.+)$");
            if(!m.Success)return null;
            string body=m.Groups[1].Value;
            var split=Regex.Match(body,@"(?:然后|然後|并且|并|[，,;；]|\s+and\s+)");
            string name=(split.Success ? body.Substring(0,split.Index) : body).Trim();
            if(split.Success)
            {
                string rest=body.Substring(split.Index+split.Length).Trim();
                if(!ContinuationAction.IsMatch(rest)||TargetCue.IsMatch(rest)||ContinuationTargetCue.IsMatch(rest))return null;
            }
            if(name.Length>=2 && ("“”|「」|『』|\"\"|''").Contains(""+name[0]+name[name.Length-1]))
                name=name.Substring(1,name.Length-2).Trim();
            if(!Regex.IsMatch(name,@"^[\p{L}\p{N}][\p{L}\p{N} ._()-]{0,79}$") ||
                Regex.IsMatch(name,@"(?:输入|点击|查看|然后|发送|删除|支付|转账|卸载|关机|提交|密码|口令|授权|执行|切换|以及|和|\band\b|\.((?!exe$)[a-z0-9]{1,6})$)"))return null;
            only=!split.Success;
            return name;
        }

        internal static bool AppProcess(string label,string process)
        {
            string name=Normal(label), stem=Normal(process);
            if(name.EndsWith(".exe",StringComparison.Ordinal))name=name.Substring(0,name.Length-4);
            if(stem.EndsWith(".exe",StringComparison.Ordinal))stem=stem.Substring(0,stem.Length-4);
            if(Regex.IsMatch(name,@"^(微信|wechat|weixin)$"))return stem=="weixin"||stem=="wechat";
            if(Regex.IsMatch(name,@"^(腾讯qq|qq|qqnt)$"))return stem=="qq"||stem=="qqnt";
            if(Regex.IsMatch(name,@"^(edge|微软浏览器|microsoft edge)$"))return stem=="msedge";
            if(Regex.IsMatch(name,@"^(谷歌浏览器|google chrome)$"))return stem=="chrome";
            if(name=="記事本")return stem=="notepad";
            if(name=="visual studio code"||name=="vscode")return stem=="code";
            if(name=="paint")return stem=="mspaint";
            if(name=="wps office")return stem=="wps";
            if(name=="计算器"||name=="calculator"||name=="calc")return stem=="calculatorapp"||stem=="calc"||stem=="calculator";
            return stem==name || (name=="记事本"&&stem=="notepad") || (name=="画图"&&stem=="mspaint") ||
                ((name=="资源管理器"||name=="文件管理器")&&stem=="explorer");
        }

        internal static TargetWindowChoice Choose(string goal,IList<TargetWindowChoice> windows,
                                                     TargetWindowChoice foreground,TargetWindowChoice recent)
        {
            var original=Normal(goal);
            if(original.Length==0||windows==null||original.IndexOf(LiteralPathMarker)>=0||IsSensitive(goal)||HasSingleSegmentAppSlash(original,windows))return null;
            var text=LiteralPath.Replace(original," "+LiteralPathMarker+" ").Trim();
            if(text.Length==0||HasSlashAlternative(text,windows)||HasAmbiguousClause(text))return null;
            // Named and deictic references must agree; a named match cannot
            // override a simultaneous current/previous-window instruction.
            var currentMatch=CurrentWindow.Match(text);var previousMatch=PreviousWindow.Match(text);
            bool current=currentMatch.Success,previous=previousMatch.Success;
            if((current&&previous)||(current&&NegatedBefore(text,currentMatch.Index))||(previous&&NegatedBefore(text,previousMatch.Index)))return null;
            // Consider even inaccessible/internal matching identities before
            // rejecting them. Never ignore a named blocked target and fall back.
            var prefix=LeadingAppAction.Match(text);
            if(!prefix.Success)prefix=LocalAppAlias.Match(text);
            string app=prefix.Groups["name"].Value;
            var matches=windows.Where(w=>w!=null&&
                (MatchesAppLabel(w,app)||NamedMatch(text,Normal(w.Title),false)||NamedMatch(text,Normal(w.ProcessName),true))).ToList();
            if(prefix.Success&&(matches.Count!=1||!MatchesAppLabel(matches[0],app)))return null;
            if(matches.Count>0)
            {
                if(matches.Count!=1||!IsAutomatic(matches[0]))return null;
                if((current&&!matches[0].Same(foreground,true))||(previous&&!matches[0].Same(recent,true)))return null;
                var title=Normal(matches[0].Title);var process=Normal(matches[0].ProcessName);
                // A negated mention is never a positive target.
                int t=text.IndexOf(title,StringComparison.Ordinal),p=text.IndexOf(process,StringComparison.Ordinal);
                if((t>=0&&NegatedBefore(text,t))||(p>=0&&NegatedBefore(text,p)))return null;
                return matches[0];
            }
            // Recorded targets are only reused on an explicit same/previous
            // reference, and revalidated from this complete local enumeration.
            var expected=previous?recent:foreground;
            if(expected==null)return null;
            if(!current&&!previous)
            {
                if(TargetCue.IsMatch(MouseConstraint.Replace(text,""))||!ActionCue.IsMatch(text))return null;
                // An assistant console is not a safe default for an unscoped action.
                if(Normal(expected.ProcessName)=="orca")return null;
                // A generic action while a browser is in front must be explicit
                // about that current window or a title, because its tab may
                // contain account or private web content not in the title.
                string process=Normal(expected.ProcessName);
                if(process=="chrome"||process=="msedge"||process=="firefox"||process=="brave"||process=="opera")return null;
            }
            var matching=windows.Where(w=>expected.Same(w,true)).ToList();
            return matching.Count==1&&IsAutomatic(matching[0])?matching[0]:null;
        }
    }
}
