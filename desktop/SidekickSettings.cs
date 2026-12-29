using System;
using System.IO;
using System.Text;
using System.Web.Script.Serialization;

namespace OpenComputerUseDesktop
{
    internal sealed class SidekickSettings
    {
        internal const string DefaultGuideColor = "#00D4AA";
        internal static readonly string[] GuideColorPresets = new string[]
        {
            "#00D4AA",
            "#2D8CFF",
            "#FFB020",
            "#E04F5F",
            "#9B6BFF"
        };

        public bool Enabled { get; set; }
        public bool GuideEnabled { get; set; }
        public string GuideColor { get; set; }
        // Never inherit the old preview/auto-execute flag as authorization.
        public bool DirectControl { get; set; }
        public string DirectRevision { get; set; }
        internal static readonly string Session = Guid.NewGuid().ToString("N");
        public string DesktopDuration { get; set; }
        public string DesktopSession { get; set; }
        public string ImageRoute { get; set; }
        public string ImageRevision { get; set; }
        public bool? ImageAllowed { get; set; }
        public bool TaskMicrophone { get; set; }
        public bool StreamVoice { get; set; }
        public bool MicrophoneAsked { get; set; }

        internal bool WholeDesktop
        {
            get { return Enabled && DirectControl && (DesktopDuration == "always" ||
                (DesktopDuration == "session" && DesktopSession == Session)); }
        }

        internal void SetDesktop(string duration)
        {
            SetDirectControl(true);
            DesktopDuration = duration;
            DesktopSession = duration == "session" ? Session : null;
        }

        internal static void EndTemporaryDesktop()
        {
            var policy = Read();
            if (policy.DesktopDuration != "session" || policy.DesktopSession != Session) return;
            policy.SetDirectControl(false);
            policy.Save();
        }
        internal void SetDirectControl(bool enabled)
        {
            DesktopDuration = DesktopSession = null;
            DirectControl = enabled;
            DirectRevision = enabled ? Guid.NewGuid().ToString("N") : null;
        }
        public int MaxSteps { get; set; }
        public bool HumanTakeoverPause { get; set; }
        public string HighRiskConfirmMode { get; set; }
        public bool ReplayEnabled { get; set; }
        public int LogRetentionDays { get; set; }
        public bool RelocateOnFail { get; set; }

        public SidekickSettings()
        {
            Enabled = false;
            GuideEnabled = true;
            GuideColor = DefaultGuideColor;
            DirectControl = false;
            MaxSteps = 12;
            HumanTakeoverPause = false;
            HighRiskConfirmMode = "dialog";
            ReplayEnabled = true;
            LogRetentionDays = 14;
            RelocateOnFail = true;
        }

        private static string FileName
        {
            get { return Path.Combine(AppPaths.GetUserDataDir(), "sidekick-settings.json"); }
        }

        internal static string GetReplayDir()
        {
            return Path.Combine(AppPaths.GetUserDataDir(), "sidekick-replay");
        }

        internal static string NormalizeGuideColor(string hex)
        {
            if (string.IsNullOrWhiteSpace(hex)) return DefaultGuideColor;
            string s = hex.Trim().ToUpperInvariant();
            if (!s.StartsWith("#", StringComparison.Ordinal)) s = "#" + s;
            if (s.Length != 7) return DefaultGuideColor;
            for (int i = 1; i < 7; i++)
            {
                char c = s[i];
                bool ok = (c >= '0' && c <= '9') || (c >= 'A' && c <= 'F');
                if (!ok) return DefaultGuideColor;
            }
            return s;
        }

        // High-risk confirmation can never be turned off; any unknown value falls back to "dialog".
        internal static string NormalizeConfirmMode(string mode)
        {
            if (string.Equals(mode, "subtitle_bar", StringComparison.OrdinalIgnoreCase))
                return "subtitle_bar";
            return "dialog";
        }

        internal void Clamp()
        {
            Guid revision;
            if ((!String.IsNullOrEmpty(DesktopDuration) && !WholeDesktop) || !Enabled || !DirectControl || !Guid.TryParseExact(DirectRevision, "N", out revision))
                SetDirectControl(false);
            GuideColor = NormalizeGuideColor(GuideColor);
            if (MaxSteps < 1) MaxSteps = 1;
            if (MaxSteps > 30) MaxSteps = 30;
            HighRiskConfirmMode = NormalizeConfirmMode(HighRiskConfirmMode);
            if (LogRetentionDays < 1) LogRetentionDays = 1;
            if (LogRetentionDays > 90) LogRetentionDays = 90;
        }

        internal SidekickSettings Clone()
        {
            var copy = new SidekickSettings
            {
                Enabled = Enabled,
                GuideEnabled = GuideEnabled,
                GuideColor = GuideColor,
                DirectControl = DirectControl,
                DirectRevision = DirectRevision,
                DesktopDuration = DesktopDuration, DesktopSession = DesktopSession,
                ImageAllowed = ImageAllowed, ImageRevision = ImageRevision, ImageRoute = ImageRoute,
                TaskMicrophone = TaskMicrophone, StreamVoice = StreamVoice, MicrophoneAsked = MicrophoneAsked,
                MaxSteps = MaxSteps,
                HumanTakeoverPause = HumanTakeoverPause,
                HighRiskConfirmMode = HighRiskConfirmMode,
                ReplayEnabled = ReplayEnabled,
                LogRetentionDays = LogRetentionDays,
                RelocateOnFail = RelocateOnFail
            };
            copy.Clamp();
            return copy;
        }

        internal static SidekickSettings Read()
        {
            try
            {
                string path = FileName;
                if (!File.Exists(path)) return new SidekickSettings();
                string json = File.ReadAllText(path, Encoding.UTF8);
                var parsed = new JavaScriptSerializer().Deserialize<SidekickSettings>(json);
                if (parsed == null) return new SidekickSettings();
                parsed.Clamp();
                return parsed;
            }
            catch (Exception ex)
            {
                System.Diagnostics.Debug.WriteLine("SidekickSettings.Read failed: " + ex.GetType().Name);
                return new SidekickSettings();
            }
        }

        internal void Save()
        {
            Clamp();
            string path = FileName;
            Directory.CreateDirectory(Path.GetDirectoryName(path));
            string json = new JavaScriptSerializer().Serialize(this);
            string temp = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
            File.WriteAllText(temp, json, new UTF8Encoding(false));
            if (File.Exists(path)) File.Replace(temp, path, null);
            else File.Move(temp, path);
        }
    }
}
