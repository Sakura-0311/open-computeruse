using System;
using System.Text.RegularExpressions;
namespace OpenComputerUseDesktop
{
    internal static class CapsuleText
    {
        // Model speech is not a trusted approval prompt. Suppress instructions
        // which imitate permission controls or solicit credentials. No text can
        // create a button or select an approval. Keep all history sanitized.
        private static readonly Regex ApprovalLure = new Regex(
            @"(?:click|press|choose|select|tap|confirm|grant|please|you must|you should|need you to)\s+(?:(?:the|on|this|now)\s+)*(?:allow|approve|yes|authorize|permission|confirmation)|(?:点(?:击|擊)?|按下|选择|選擇|请点|請點|必须|必須|直接)\s*(?:允许|允許|批准|同意|确认|確認|确定|確定|授权|授權)|(?:許可|承認|同意).{0,10}(?:クリック|押して)|(?:허용|승인).{0,10}(?:클릭|누르)|(?:cliquez|appuyez).{0,16}(?:autoriser|approuver|oui)|(?:klick|drück|wähl).{0,16}(?:zulassen|bestätigen|genehmigen)|(?:clicca|premi).{0,16}(?:consenti|approva|sì)|(?:нажм|выбер).{0,16}(?:разреш|одобр|подтверд)|(?:enter|send|provide|paste|tell me|输入|輸入|发送|發送|提供).{0,20}(?:password|api.?key|token|密码|密碼|密钥|金鑰|令牌)", RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);
        private static readonly Regex PersonalPattern=new Regex(@"[A-Z0-9.%+_-]+@[A-Z0-9.-]+\.[A-Z]{2,}|(?<!\d)(?:\d[ -]?){13,19}(?!\d)",RegexOptions.IgnoreCase);
        private static readonly Regex TokenPrefix = new Regex(@"(?i)\b(?:sk-|gcu-|ghp_|github_pat_|AIza|Bearer\s+)\S*");
        internal static string Safe(string input, int max = 2000, bool trustedApproval = false)
        {
            string clean = SubtitleSanitizer.Sanitize(input, 0);
            clean = TokenPrefix.Replace(clean, I18n.T("capsule.redacted"));
            clean = PersonalPattern.Replace(clean,I18n.T("capsule.redacted"));
            if (!trustedApproval && ApprovalLure.IsMatch(clean)) clean=I18n.T("capsule.untrusted");
            if(max>1&&clean.Length>max)clean=clean.Substring(0,max-1).TrimEnd()+"…";
            return clean;
        }
        private static readonly Regex ApprovalOption = new Regex(@"\b(?:allow|approv(?:e|al)|accept|authori[sz](?:e|ation)|confirm(?:ation)?|grant|permit|permission|yes|deny|reject|autoriser|approuver|accepter|confirmer|oui|zulassen|genehmigen|bestätigen|ja|consenti|approva|conferma|sì|разрешить|одобрить|подтвердить|да)\b|允许|允許|批准|同意|确认|確認|确定|確定|授权|授權|許可|承認|허용|승인|확인",RegexOptions.IgnoreCase|RegexOptions.CultureInvariant);
        internal static bool TryClarificationOption(string raw,out string label)
        {
            label="";
            if(String.IsNullOrWhiteSpace(raw)||raw.Length>72||raw!=raw.Trim()||ApprovalOption.IsMatch(raw)||SubtitleSanitizer.IsStopPhrase(raw))return false;
            var clean=Safe(raw,72);
            if(!String.Equals(raw,clean,StringComparison.Ordinal))return false;
            label=clean;return true;
        }
        internal static string CompleteStream(string input)
        {
            if (String.IsNullOrEmpty(input)) return "";
            // Never emit the unfinished tail, including split tokens or a model
            // instruction that can only be recognized when the sentence ends.
            int end = -1;
            for (int i = 0; i < input.Length; i++)
                if ("。！？!?；;\n".IndexOf(input[i]) >= 0 ||
                    (input[i] == '.' && i + 1 < input.Length && Char.IsWhiteSpace(input[i+1]))) end = i;
            return end < 0 ? "" : Safe(input.Substring(0, end + 1));
        }
    }

}
