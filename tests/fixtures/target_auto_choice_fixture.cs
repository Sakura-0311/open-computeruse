using System;
using System.Collections.Generic;

namespace OpenComputerUseDesktop
{
    // No live UI, Win32, model, credentials or state used by this fixture.
    internal static class I18n {internal static string T(string key){return key;}}
    internal static class CapsuleText
    {
        internal static string Safe(string value,int max=2000,bool trustedApproval=false)
        {return value.Contains("@")?"redacted":value;}
    }
    internal static class TargetAutoChoiceFixture
    {
        private static TargetWindowChoice Window(int id,string title,string process,string cls="Fixture",int style=0)
        {
            return new TargetWindowChoice{Hwnd=new IntPtr(id),Pid=(uint)id,ThreadId=1,Started=1000+id,
                Title=title,ClassName=cls,ProcessName=process,ExtendedStyle=style};
        }
        private static void Expect(string name,TargetWindowChoice actual,TargetWindowChoice expected)
        {
            if(!Object.ReferenceEquals(actual,expected))throw new Exception(name);
        }
        internal static void Main()
        {
            bool only;
            if(TargetAutoSelection.OpenRequest("打开微信",out only)!="微信" || !only ||
               !TargetAutoSelection.AppProcess("微信","Weixin.exe") ||
               !TargetAutoSelection.AppProcess("腾讯QQ","QQNT") ||
               !TargetAutoSelection.AppProcess("记事本","Notepad") ||
               TargetAutoSelection.OpenRequest("打开记事本然后输入7316",out only)!="记事本" || only)
                throw new Exception("Local app intent");
            foreach(var text in new[]{"不要打开微信","输入打开微信","打开微信或者QQ","打开微信和QQ","打开 D:\\Foo.exe","open app and switch to QQ"})
                if(TargetAutoSelection.OpenRequest(text,out only)!=null)throw new Exception("Unexpected launch: "+text);
            var fixture=Window(1,"OCU QA Synthetic Button","SidekickFixture");
            var note=Window(2,"Notes - Notepad","notepad");
            var chrome=Window(3,"Public article - Google Chrome","chrome");
            var sensitive=Window(4,"Bank payment","chrome");
            var shell=Window(5,"Administrator CMD","cmd");
            var overlay=Window(6,"Cua.AgentCursorOverlay.default","cua-driver");
            var desktop=Window(7,"Program Manager","explorer","Progman");
            var utility=Window(8,"Floating utility","utility",style:0x08000080);
            var chat=Window(9,"OCU-380-UI Final Preview","Antigravity");
            var list=new List<TargetWindowChoice>{fixture,note,chrome,sensitive,shell,overlay,desktop,utility,chat};
            Expect("generic exact foreground",TargetAutoSelection.Choose("点击 Test button 一次，报告计数。",list,fixture,null),fixture);
            Expect("named title over different foreground",TargetAutoSelection.Choose("在 OCU QA Synthetic Button 窗口点击 Test button",list,note,null),fixture);
            Expect("named process alias",TargetAutoSelection.Choose("use SidekickFixture to click once",list,note,null),fixture);
            Expect("unknown explicit target",TargetAutoSelection.Choose("in Unknown Excel window click Test button",list,fixture,null),null);
            Expect("unknown Chinese target",TargetAutoSelection.Choose("在不存在的应用中点击按钮",list,fixture,null),null);
            Expect("prior target requires explicit previous",TargetAutoSelection.Choose("click Test button",list,note,fixture),note);
            Expect("previous target explicitly",TargetAutoSelection.Choose("click Test button in same window",list,note,fixture),fixture);
            Expect("current explicit in browser",TargetAutoSelection.Choose("read current window",list,chrome,null),chrome);
            Expect("generic browser not automatic",TargetAutoSelection.Choose("click Test button",list,chrome,null),null);
            Expect("sensitive foreground",TargetAutoSelection.Choose("click Test button",list,sensitive,null),null);
            // Semantic-sensitive contexts in all nine supported UI languages
            // must not be silently admitted just because a title lacks the old
            // password/payment word. No actual user app or data is involved.
            string[] sensitiveTitles={
                "Pay Invoice","Buy Credits","Shopping Cart","Confirm Order","PIN Settings",
                "购买会员","订单确认","購買會員","訂單確認","クレジット購入",
                "크레딧 구매","Achat de crédits","Kauf von Guthaben","Acquisto crediti","Покупка кредитов",
                "PayInvoice","BUY_CREDITS","Ｐａｙ Ｉｎｖｏｉｃｅ","Delete files","上传文件",
                "Send Message","Antwort - Änderungen übernehmen","返信 - 設定を変更"
            };
            for(int i=0;i<sensitiveTitles.Length;i++)
            {
                var guarded=Window(120+i,sensitiveTitles[i],"ordinary-fixture");
                var context=new List<TargetWindowChoice>{guarded,note};
                if(TargetAutoSelection.IsAutomatic(guarded))throw new Exception("semantic title admitted: "+sensitiveTitles[i]);
                Expect("explicit sensitive current "+i,TargetAutoSelection.Choose("read current window",context,guarded,null),null);
                Expect("generic sensitive current "+i,TargetAutoSelection.Choose("click Test button",context,guarded,null),null);
            }
            Expect("sensitive shopping goal in ordinary app",TargetAutoSelection.Choose("in Notepad Buy Credits",list,note,null),null);
            Expect("sensitive normalized shopping goal",TargetAutoSelection.Choose("in Notepad PayInvoice",list,note,null),null);
            Expect("sensitive Chinese shopping goal",TargetAutoSelection.Choose("在notepad购买会员",list,note,null),null);
            Expect("ordinary explicit still automatic",TargetAutoSelection.Choose("in Notepad click Test button",list,fixture,null),note);
            // Trusted-window privacy classification is also an automatic target
            // veto, even if the title/action appears informational.
            string[] privateTitles={"Billing","Invoice","Settings","Preferences","CreditCardDetails","Banking Overview","收件箱","账单","設定","받은편지함","Facture","Rechnung","Fattura","Счёт","Recipient Address","Routing-Number"};
            for(int i=0;i<privateTitles.Length;i++)
            {
                var guarded=Window(240+i,privateTitles[i],"ordinary-fixture");
                var context=new List<TargetWindowChoice>{guarded,note};
                if(TargetAutoSelection.IsAutomatic(guarded))throw new Exception("trusted private title admitted: "+privateTitles[i]);
                Expect("trusted private explicit current "+i,TargetAutoSelection.Choose("read current window",context,guarded,null),null);
                Expect("trusted private generic current "+i,TargetAutoSelection.Choose("click Test button",context,guarded,null),null);
            }
            string[] privateProcesses={"1password","bitwarden","dingtalk","discord","feishu","hxoutlook","keepass","keepassxc","lark","mail","messenger","ms-teams","msteams","olk","outlook","qq","qqnt","signal","slack","teams","telegram","thunderbird","wechat","weixin","whatsapp"};
            for(int i=0;i<privateProcesses.Length;i++)
            {
                var guarded=Window(280+i,"Information",privateProcesses[i]);
                var context=new List<TargetWindowChoice>{guarded,note};
                if(TargetAutoSelection.IsAutomatic(guarded))throw new Exception("trusted private process admitted: "+privateProcesses[i]);
                Expect("trusted private process current "+i,TargetAutoSelection.Choose("read current window",context,guarded,null),null);
            }
            var privateExe=Window(320,"Information","QQ.exe");
            if(TargetAutoSelection.IsAutomatic(privateExe))throw new Exception("trusted private process extension/case bypass");
            Expect("ordinary current remains automatic",TargetAutoSelection.Choose("read current window",list,note,null),note);
            Expect("agent foreground",TargetAutoSelection.Choose("click Test button",list,chat,null),null);
            Expect("sensitive title explicit",TargetAutoSelection.Choose("in Bank payment click button",list,note,null),null);
            Expect("negated named",TargetAutoSelection.Choose("do not use SidekickFixture window, click Test button",list,note,null),null);
            Expect("negated current",TargetAutoSelection.Choose("not this window, click Test button",list,note,null),null);
            Expect("two distinct named targets",TargetAutoSelection.Choose("in OCU QA Synthetic Button window and Notes - Notepad window click",list,note,null),null);
            Expect("blocked explicit overlay",TargetAutoSelection.Choose("in Cua.AgentCursorOverlay.default window click",list,note,null),null);
            var calc=Window(11,"Calculator","calculator");
            var withCalc=new List<TargetWindowChoice>(list){calc};
            Expect("alternative two apps",TargetAutoSelection.Choose("open notepad or calculator",withCalc,note,null),null);
            Expect("alternative named app and explicit current",TargetAutoSelection.Choose("in Notepad or this window click Test button",list,fixture,null),null);
            Expect("alternative app aliases",TargetAutoSelection.Choose("in Notepad or SidekickFixture click Test button",list,fixture,null),null);
            Expect("unrecognized second named target",TargetAutoSelection.Choose("in notepad, then click in calculator",list,note,null),null);
            Expect("list second app missing explicit scope",TargetAutoSelection.Choose("open notepad and calculator",withCalc,note,null),null);
            Expect("chinese alternative single char",TargetAutoSelection.Choose("打开notepad或calculator",withCalc,note,null),null);
            Expect("chinese alternative question",TargetAutoSelection.Choose("在notepad还是SidekickFixture中点击按钮",list,note,null),null);
            Expect("chinese alternate current",TargetAutoSelection.Choose("在notepad或当前窗口点击按钮",list,fixture,null),null);
            Expect("chinese sequential second unknown location",TargetAutoSelection.Choose("在notepad窗口点击按钮，然后点击在calculator中的按钮",list,note,null),null);
            Expect("chinese sequential second unknown app possession",TargetAutoSelection.Choose("在notepad窗口点击按钮，然后点击计算器里的按钮",list,note,null),null);
            Expect("chinese target list",TargetAutoSelection.Choose("打开notepad和calculator",withCalc,note,null),null);
            Expect("ordinary action report",TargetAutoSelection.Choose("click Test button and report count",list,fixture,null),fixture);
            Expect("ordinary named action report",TargetAutoSelection.Choose("in notepad, then click Test button and report count",list,note,null),note);
            Expect("ordinary chinese action report",TargetAutoSelection.Choose("点击 Test button，然后报告计数",list,fixture,null),fixture);
            Expect("real chinese prompt with physical restriction",TargetAutoSelection.Choose("只用语义触发方式（不移动实体鼠标）点击 Test button 一次，然后报告计数。不能使用物理点击。",list,fixture,null),fixture);
            Expect("mouse constraint is not location",TargetAutoSelection.Choose("click Test button and report count without using physical clicks",list,fixture,null),fixture);
            Expect("constraint cannot hide another target",TargetAutoSelection.Choose("in Notepad click Test button and report count without using physical clicks in calculator",list,note,null),null);
            Expect("spaced slash alternatives",TargetAutoSelection.Choose("open notepad / calculator",withCalc,note,null),null);
            Expect("fullwidth slash alternatives",TargetAutoSelection.Choose("打开notepad／calculator",withCalc,note,null),null);
            Expect("slash absent second app",TargetAutoSelection.Choose("open notepad/calculator",list,note,null),null);
            Expect("named comma current conflict",TargetAutoSelection.Choose("in Notepad, click in current window",list,fixture,null),null);
            Expect("named current conflict without punctuation",TargetAutoSelection.Choose("in Notepad click in current window",list,fixture,null),null);
            Expect("named previous conflict without punctuation",TargetAutoSelection.Choose("in Notepad click in previous window",list,note,fixture),null);
            Expect("named consistent current",TargetAutoSelection.Choose("in Notepad current window click button",list,note,null),note);
            Expect("comma second absent target",TargetAutoSelection.Choose("in Notepad, click in calculator",list,note,null),null);
            Expect("comma target list",TargetAutoSelection.Choose("open notepad, calculator",withCalc,note,null),null);
            Expect("comma ordinary named action report",TargetAutoSelection.Choose("in Notepad, click Test button, report count",list,note,null),note);
            Expect("comma ordinary generic action report",TargetAutoSelection.Choose("click Test button, report count",list,fixture,null),fixture);
            Expect("literal Windows path is not alternative",TargetAutoSelection.Choose("in notepad open C:/tmp/notepad/calculator.txt",withCalc,note,null),note);
            Expect("literal POSIX path is not alternative",TargetAutoSelection.Choose("in notepad open /tmp/notepad/calculator",withCalc,note,null),note);
            Expect("literal relative path is not alternative",TargetAutoSelection.Choose("in notepad open ./notes/calculator.txt",withCalc,note,null),note);
            Expect("bare relative file path not app alias",TargetAutoSelection.Choose("in notepad open docs/notes.txt",withCalc,note,null),note);
            Expect("URL path and/or is not alternative",TargetAutoSelection.Choose("in Public article - Google Chrome open https://example.invalid/notepad/and/or/calculator",withCalc,note,null),chrome);
            Expect("one-sided slash known app still ambiguous",TargetAutoSelection.Choose("open notepad /calculator",withCalc,note,null),null);
            Expect("one-sided slash absent app still ambiguous",TargetAutoSelection.Choose("open notepad /calculator",list,note,null),null);
            Expect("scoped literal file open after comma",TargetAutoSelection.Choose("in notepad, open C:/tmp/file.txt",list,note,null),note);
            Expect("scoped literal directory open after comma",TargetAutoSelection.Choose("in notepad, open /tmp",list,note,null),note);
            Expect("bare absent app open after comma",TargetAutoSelection.Choose("in notepad, open calculator",list,note,null),null);
            Expect("literal file cannot hide another open target",TargetAutoSelection.Choose("in notepad, open C:/tmp/file.txt and open calculator",list,note,null),null);
            Expect("literal marker cannot be forged",TargetAutoSelection.Choose("in notepad, open \u0001",list,note,null),null);
            Expect("literal single-segment directory",TargetAutoSelection.Choose("in notepad open /tmp",withCalc,note,null),note);
            Expect("unknown second location without delimiter",TargetAutoSelection.Choose("in Notepad click in calculator",list,note,null),null);
            Expect("unknown second location after period",TargetAutoSelection.Choose("in Notepad. click in calculator",list,note,null),null);
            Expect("unknown second location after colon",TargetAutoSelection.Choose("in Notepad: click in calculator",list,note,null),null);
            Expect("ordinary click on control not second target",TargetAutoSelection.Choose("in Notepad click on Test button",list,note,null),note);
            if(TargetAutoSelection.IsSelectable(overlay)||TargetAutoSelection.IsSelectable(desktop)
                ||TargetAutoSelection.IsSelectable(utility)||TargetAutoSelection.IsSelectable(shell))throw new Exception("unusable picker row");
            var duplicate=Window(10,fixture.Title,fixture.ProcessName);
            list.Add(duplicate);
            Expect("duplicate title",TargetAutoSelection.Choose("in OCU QA Synthetic Button window click",list,fixture,null),null);
            Expect("generic exact foreground can disambiguate",TargetAutoSelection.Choose("click Test button",list,fixture,null),fixture);
            var changed=Window(1,"Changed - Fixture","SidekickFixture");
            list.Remove(fixture);list.Add(changed);
            Expect("stale title",TargetAutoSelection.Choose("click Test button",list,fixture,null),null);
            var reused=Window(1,fixture.Title,fixture.ProcessName);
            reused.Started++;list.Remove(changed);list.Add(reused);
            Expect("recycled hwnd",TargetAutoSelection.Choose("click Test button",list,fixture,null),null);
            var pad=Window(71,"OrchidPad 7316","OrchidPad");
            var assistant=Window(72,"Orca","Orca");
            var weixin=Window(73,"微信","Weixin");
            var local=new List<TargetWindowChoice>{assistant,pad,note,weixin,chrome};
            Expect("short click continuation",TargetAutoSelection.Choose("输入7316然后点查看详情",local,pad,null),pad);
            Expect("space after open",TargetAutoSelection.Choose("打开 OrchidPad",local,assistant,null),pad);
            Expect("bare leading process",TargetAutoSelection.Choose("OrchidPad 输入7316",local,assistant,null),pad);
            Expect("localized process",TargetAutoSelection.Choose("打开记事本",local,assistant,null),note);
            Expect("unknown prefix",TargetAutoSelection.Choose("UnknownApp 输入7316",local,pad,null),null);
            Expect("assistant foreground",TargetAutoSelection.Choose("输入7316然后点查看详情",local,assistant,pad),null);
            Expect("no foreground",TargetAutoSelection.Choose("输入7316然后点查看详情",local,null,pad),null);
            Expect("ambiguous Chinese",TargetAutoSelection.Choose("打开OrchidPad或记事本",local,pad,null),null);
            Expect("private target",TargetAutoSelection.Choose("打开微信",local,pad,null),null);
            Expect("no silent browser",TargetAutoSelection.Choose("输入7316然后点查看详情",local,chrome,pad),null);
            Expect("negative",TargetAutoSelection.Choose("不要打开 OrchidPad",local,assistant,null),null);
            Expect("other location",TargetAutoSelection.Choose("输入7316然后点计算器里的按钮",local,pad,null),null);
            Expect("sensitive",TargetAutoSelection.Choose("输入7316然后点支付",local,pad,null),null);
            local.Add(Window(74,"OrchidPad 8210","OrchidPad"));
            Expect("ambiguous process",TargetAutoSelection.Choose("OrchidPad 输入7316",local,pad,null),null);
            local.Add(Window(75,"画图","unrelated"));
            Expect("different process",TargetAutoSelection.Choose("打开画图",local,pad,null),null);
            Console.WriteLine("PASS 240 local target cases");
        }
    }
}
