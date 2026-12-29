using System;
using System.Collections.Generic;
using System.IO;
using System.Net.Http;
using System.Net.Http.Headers;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Media;
using Json = System.Collections.Generic.Dictionary<string, object>;

namespace OpenComputerUseDesktop
{
    internal sealed class VoiceSettings
    {
        public bool Configured { get; set; }
        // Persisted routes: 0 disabled, 1 offline Whisper (optional), 2 explicit separate ASR, 3 approved current provider ASR.
        public int Route { get; set; }
        public string AudioConsent { get; set; }
        // Process-wide latch prevents a newly opened capsule from reloading an
        // old on-disk authorization after a failed save in this session.
        private static int runtimeBlocked;
        internal static bool RuntimeBlocked {get{return Volatile.Read(ref runtimeBlocked)!=0;}}
        internal static void SuspendRuntime(){Interlocked.Exchange(ref runtimeBlocked,1);}
        private static void ResumeRuntime(){Interlocked.Exchange(ref runtimeBlocked,0);}
        public string LocalModel { get; set; }
        public string CloudEndpoint { get; set; }
        public string CloudModel { get; set; }
        public string CloudKey { get; set; }
        public bool HotkeyEnabled { get; set; }
        public uint HotkeyModifiers { get; set; }
        public uint HotkeyVk { get; set; }
        public string HotkeyLabel { get; set; }
        public bool VoiceStopEnabled { get { return true; } set { /* Ignore legacy opt-out. */ } }
        public string LanguageMode { get; set; }

        public VoiceSettings()
        {
            Configured = false;
            Route = 0;
            LocalModel = "tiny";
            CloudEndpoint = "https://api.openai.com/v1/audio/transcriptions";
            CloudModel = "gpt-transcribe";
            AudioConsent = "";
            CloudKey = "";
            HotkeyEnabled = true;
            HotkeyModifiers = VoiceHotkeyHelper.MOD_CONTROL | VoiceHotkeyHelper.MOD_SHIFT;
            HotkeyVk = 0x20;
            HotkeyLabel = "Ctrl+Shift+Space";
            VoiceStopEnabled = true;
            LanguageMode = "follow_ui";
        }

        private static string FileName
        {
            get { return Path.Combine(AppPaths.GetUserDataDir(), "voice-settings.dpapi"); }
        }

        private static string OffMarker { get { return FileName + ".off"; } }

        private static bool HasOffMarker()
        {
            try { File.GetAttributes(OffMarker); return true; }
            catch (FileNotFoundException) { return false; }
            catch (DirectoryNotFoundException) { return false; }
        }

        private static void RevokeBeforeSavingOff()
        {
            try
            {
                string marker = OffMarker;
                Directory.CreateDirectory(Path.GetDirectoryName(marker));
                using (var file = File.Open(marker, FileMode.OpenOrCreate, FileAccess.Write, FileShare.Read))
                    file.Flush(true);
            }
            // When the directory can't accept the marker, still try replacing
            // the old settings atomically. Both writes may be blocked.
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }

        internal bool Valid()
        {
            if (!Configured) return false;
            if (Route == 1)
            {
                string m = (LocalModel ?? "").Trim().ToLowerInvariant();
                return m == "tiny" || m == "base" || m == "small";
            }
            if (Route == 4) return true; // explicit scoped DSH SenseVoice route; readiness and consent checked separately
            if (Route == 3) return true;   // Actual availability is resolved from the approved current provider.
            if (Route == 2)
            {
                Uri uri;
                return !string.IsNullOrWhiteSpace(CloudModel)
                    && !string.IsNullOrWhiteSpace(CloudKey)
                    && !CloudKey.Contains("\n") && !CloudKey.Contains("\r")
                    && Uri.TryCreate(CloudEndpoint, UriKind.Absolute, out uri)
                    && (uri.Scheme == "https" || (uri.Scheme == "http" && uri.Host == "127.0.0.1"))
                    && uri.UserInfo == "" && uri.Query == "" && uri.Fragment == ""
                    && (uri.AbsolutePath.EndsWith("/audio/transcriptions",StringComparison.Ordinal) ||
                        (uri.Scheme=="https"&&uri.IsDefaultPort&&uri.Host=="api.deepseek.com"&&uri.AbsolutePath=="/v1/tools/asr"));
            }
            return false;
        }

        internal static VoiceSettings Read()
        {
            try
            {
                string path = FileName;
                if (HasOffMarker() || !File.Exists(path)) return new VoiceSettings();
                byte[] plain = ProtectedData.Unprotect(File.ReadAllBytes(path), null, DataProtectionScope.CurrentUser);
                try
                {
                    var parsed = new JavaScriptSerializer().Deserialize<VoiceSettings>(Encoding.UTF8.GetString(plain));
                    if (parsed == null || HasOffMarker()) return new VoiceSettings();
                    parsed.NormalizeHotkey();
                    if (string.IsNullOrWhiteSpace(parsed.LanguageMode))
                        parsed.LanguageMode = "follow_ui";
                    if (string.IsNullOrWhiteSpace(parsed.LocalModel))
                        parsed.LocalModel = "tiny";
                    return parsed;
                }
                finally { Array.Clear(plain, 0, plain.Length); }
            }
            catch
            {
                return new VoiceSettings();
            }
        }

        internal void Save()
        {
            if (!Valid()) throw new InvalidDataException("Invalid voice settings");
            Persist();
        }
        internal VoiceSettings DisabledForSession()
        {
            var copy=(VoiceSettings)MemberwiseClone();copy.Configured=false;copy.AudioConsent="";copy.HotkeyEnabled=false;
            return copy;
        }
        internal static bool TryPersistRuntime(VoiceSettings next,Action<VoiceSettings> persist,out VoiceSettings active)
        {
            // A failed write must never retain a previously approved in-memory
            // route (including local microphone). Disk failure is reported to user.
            SuspendRuntime();
            active=next.DisabledForSession();
            try{persist(next);active=next;ResumeRuntime();return true;}catch{return false;}
        }
        internal void SaveDraft()
        {
            AudioConsent="";
            Persist(); // An incomplete draft has no usable route and cannot upload.
        }
        internal static bool TrySaveOff(VoiceSettings previous, bool hotkeyEnabled, bool voiceStopEnabled,
            string languageMode, out VoiceSettings active)
        {
            // Only copy non-secret preferences. Off replaces the previous
            // route atomically; re-enabling can't reuse its key or consent.
            var off = new VoiceSettings
            {
                HotkeyEnabled = hotkeyEnabled,
                HotkeyModifiers = previous.HotkeyModifiers,
                HotkeyVk = previous.HotkeyVk,
                VoiceStopEnabled = voiceStopEnabled,
                LanguageMode = languageMode
            };
            return TryPersistRuntime(off, v =>
            {
                v.NormalizeHotkey();
                RevokeBeforeSavingOff();
                Persist(new
                {
                    v.HotkeyEnabled, v.HotkeyModifiers, v.HotkeyVk,
                    v.VoiceStopEnabled, v.LanguageMode
                });
                File.Delete(OffMarker);
            }, out active);
        }

        internal void NormalizeHotkey()
        {
            // Older settings could claim the application's emergency-stop keys.
            // Never let an old saved binding reach RegisterHotKey, even before
            // the user opens settings. Preserve the audio route and consent,
            // disable only the offending global shortcut until reselected.
            if (!VoiceHotkeyHelper.IsAllowed(HotkeyModifiers, HotkeyVk))
            {
                HotkeyEnabled = false;
                HotkeyModifiers = VoiceHotkeyHelper.MOD_CONTROL | VoiceHotkeyHelper.MOD_SHIFT;
                HotkeyVk = 0x20;
            }
            HotkeyLabel = VoiceHotkeyHelper.Format(HotkeyModifiers, HotkeyVk);
        }

        private void Persist()
        {
            NormalizeHotkey();
            Persist(this);
            File.Delete(OffMarker);
        }

        private static void Persist(object settings)
        {
            byte[] plain = Encoding.UTF8.GetBytes(new JavaScriptSerializer().Serialize(settings));
            try
            {
                byte[] data = ProtectedData.Protect(plain, null, DataProtectionScope.CurrentUser);
                string path = FileName;
                Directory.CreateDirectory(Path.GetDirectoryName(path));
                string temp = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
                try
                {
                    File.WriteAllBytes(temp,data);
                    if(File.Exists(path))File.Replace(temp,path,null);else File.Move(temp,path);
                }
                finally{try{if(File.Exists(temp))File.Delete(temp);}catch{}}
            }
            finally { Array.Clear(plain, 0, plain.Length); }
        }

        internal static void Clear()
        {
            SuspendRuntime();
            try{File.Delete(FileName);File.Delete(OffMarker);}catch(DirectoryNotFoundException){}
            ResumeRuntime();
        }
    }

    internal sealed class VoicePressGate
    {
        private bool held;
        internal bool Begin(){if(held)return false;held=true;return true;}
        internal bool Release(){if(!held)return false;held=false;return true;}
        internal bool Cancel(){bool value=held;held=false;return value;}
        internal bool Held{get{return held;}}
    }

    internal enum VoiceTranscriptTarget { Discard, GoalDraft, QuestionDraft }

    internal sealed class VoiceCaptureIntent
    {
        private readonly bool isQuestion;
        internal readonly object QuestionTask;
        private readonly int draftRevision;
        private readonly bool hasDraft;

        internal VoiceCaptureIntent(bool taskRunningOrPaused, int instructionRevision, bool hasInstructionDraft, object questionTask = null)
        {
            isQuestion = taskRunningOrPaused;
            QuestionTask = isQuestion ? questionTask : null;
            draftRevision = instructionRevision;
            hasDraft = hasInstructionDraft;
        }

        internal bool ProtectsDraft(int currentRevision, bool questionPending)
        {
            // Re-entering the same text or clearing it is also an edit.
            return hasDraft || draftRevision != currentRevision || questionPending;
        }

        internal VoiceTranscriptTarget Target(bool taskRunningOrPaused)
        {
            return isQuestion ? VoiceTranscriptTarget.QuestionDraft :
                taskRunningOrPaused ? VoiceTranscriptTarget.Discard : VoiceTranscriptTarget.GoalDraft;
        }

        internal static bool IsSameQuestionTask(object captured, object current)
        {
            return captured != null && Object.ReferenceEquals(captured, current);
        }

        internal static bool CanPublish(bool cancelled, int epoch, int currentEpoch,
            int captionGeneration, int currentCaptionGeneration, bool closing,
            bool excluded, bool routeUnchanged)
        {
            return !cancelled && epoch == currentEpoch && captionGeneration == currentCaptionGeneration &&
                !closing && excluded && routeUnchanged;
        }
    }

    internal sealed class VoiceRoutePlan
    {
        internal readonly int Route;
        internal readonly string Endpoint, Key, Model, Fingerprint, ProviderLabel;
        internal readonly bool DeepSeek, Approved;
        private VoiceRoutePlan(int route,string endpoint,string key,string model,string label,bool deep,string identity,bool approved)
        {
            Route=route;Endpoint=endpoint;Key=key;Model=model;ProviderLabel=label;DeepSeek=deep;
            using(var sha=SHA256.Create())
                Fingerprint=Convert.ToBase64String(sha.ComputeHash(Encoding.UTF8.GetBytes(new JavaScriptSerializer().Serialize(new[]{route.ToString(),endpoint,model,identity,key}))));
            Approved=approved;
        }
        // UI order prioritizes existing provider; persisted numeric values stay backward compatible.
        internal static int FromIndex(int i){return i==1?3:i==3?1:i;}
        internal static int ToIndex(int r){return r==3?1:r==1?3:r;}
        internal static VoiceRoutePlan Candidate(VoiceSettings settings,PlannerSettings planner,out string error)
        {
            error="not_configured";
            if(settings==null||!settings.Valid())return null;
            if(settings.Route==1){error=null;return new VoiceRoutePlan(1,"","",""+settings.LocalModel,"Whisper",false,"offline",true);}
            if(settings.Route==2)
            {
                var endpoint=new Uri(settings.CloudEndpoint);
                bool deep=endpoint.Scheme=="https"&&endpoint.IsDefaultPort&&endpoint.Host=="api.deepseek.com"&&endpoint.AbsolutePath=="/v1/tools/asr";
                error=null;return new VoiceRoutePlan(2,endpoint.AbsoluteUri,settings.CloudKey,deep?"":settings.CloudModel,endpoint.Host,deep,"manual",false);
            }
            if(settings.Route==4)
            {
                error="dsh.asr_unavailable";
                if(planner==null||!planner.Valid()||!planner.IsDsh||!DshHostClient.IsAllowed(planner)||String.IsNullOrEmpty(planner.PlannerId))return null;
                error=null;return new VoiceRoutePlan(4,"DSH Host (127.0.0.1)","","sensevoice-local","DSH Host / SenseVoice",false,planner.PlannerId+"|"+planner.DshGeneration+"|"+planner.DshProvider+"|"+planner.DshModel+"|"+planner.DshEffort+"|"+planner.DshIdentity+"|"+planner.DshConsentId,false);
            }
            if(settings.Route!=3){return null;}
            error="provider_unsupported";
            if(planner==null||!planner.Valid()||planner.IsAgent||planner.IsAcp||String.IsNullOrEmpty(planner.PlannerId))return null;
            Uri uri;
            if(!Uri.TryCreate(planner.Endpoint,UriKind.Absolute,out uri)||uri.Scheme!="https"||!uri.IsDefaultPort)return null;
            string id=planner.PlannerId+"|"+planner.ResolvedSource+"|"+planner.Endpoint;
            if(planner.Provider==2&&uri.Host=="api.deepseek.com"&&(uri.AbsolutePath=="/chat/completions"||uri.AbsolutePath=="/v1/chat/completions"))
            {
                error=null;return new VoiceRoutePlan(3,"https://api.deepseek.com/v1/tools/asr",planner.Key,"","DeepSeek ASR",true,id,false);
            }
            if(planner.Provider==1&&uri.Host=="api.openai.com"&&uri.AbsolutePath=="/v1/chat/completions")
            {
                error=null;return new VoiceRoutePlan(3,"https://api.openai.com/v1/audio/transcriptions",planner.Key,"gpt-transcribe","OpenAI gpt-transcribe",false,id,false);
            }
            return null;
        }
        internal static VoiceRoutePlan Resolve(VoiceSettings settings,out string error)
        {
            string fail;PlannerSettings current=null;
            if(settings!=null&&(settings.Route==3||settings.Route==4))current=PlannerSettings.ResolveEffective(out fail);
            return Resolve(settings,current,out error);
        }
        internal static VoiceRoutePlan Resolve(VoiceSettings settings,PlannerSettings planner,out string error)
        {
            if(VoiceSettings.RuntimeBlocked){error="voice_save_not_revoked";return null;}
            var candidate=Candidate(settings,planner,out error);
            if(candidate==null||candidate.Route==1)return candidate;
            if(!String.Equals(settings.AudioConsent,candidate.Fingerprint,StringComparison.Ordinal))
            {error="voice_consent";return null;}
            // Only matching consent can create a transport-capable plan.
            return new VoiceRoutePlan(candidate,true);
        }
        private VoiceRoutePlan(VoiceRoutePlan p,bool approved)
        {Route=p.Route;Endpoint=p.Endpoint;Key=p.Key;Model=p.Model;ProviderLabel=p.ProviderLabel;DeepSeek=p.DeepSeek;Fingerprint=p.Fingerprint;Approved=approved;}
        internal static bool Same(VoiceRoutePlan a,VoiceRoutePlan b)
        {return a!=null&&b!=null&&a.Approved&&b.Approved&&a.Fingerprint==b.Fingerprint;}
        internal static VoiceRoutePlan CurrentCandidate(VoiceSettings settings,out string error)
        {string ignored;return Candidate(settings,settings!=null&&(settings.Route==3||settings.Route==4)?PlannerSettings.ResolveEffective(out ignored):null,out error);}
        internal static async Task ProbeCapture(VoiceRoutePlan plan,CancellationToken cancel)
        {
            if(plan==null||!plan.Approved||VoiceSettings.RuntimeBlocked)throw new PlannerConnectionException("dsh.changed");
            if(plan.Route!=4)return;
            string failure;var planner=PlannerSettings.ResolveEffective(out failure);
            if(!Same(plan,Resolve(VoiceSettings.Read(),planner,out failure)))throw new PlannerConnectionException("dsh.changed");
            await DshHostClient.ProbeAsr(planner,cancel).ConfigureAwait(false);
            cancel.ThrowIfCancellationRequested();
            if(!Same(plan,Resolve(VoiceSettings.Read(),out failure)))throw new PlannerConnectionException("dsh.changed");
        }
        internal HttpRequestMessage BuildRequest(byte[] wav,string language)
        {
            if(!Approved||Route==1||Route==4||VoiceSettings.RuntimeBlocked)throw new InvalidOperationException();
            var form=new MultipartFormDataContent();
            var file=new ByteArrayContent(wav);file.Headers.ContentType=new MediaTypeHeaderValue("audio/wav");form.Add(file,"file","speech.wav");
            if(!DeepSeek)
            {
                form.Add(new StringContent(Model),"model");
                if(!String.IsNullOrEmpty(language))form.Add(new StringContent(language),Model=="gpt-transcribe"?"languages[]":"language");
            }
            var req=new HttpRequestMessage(HttpMethod.Post,Endpoint);
            req.Headers.Authorization=new AuthenticationHeaderValue("Bearer",Key);
            req.Content=form;return req;
        }
    }

    internal static class VoiceHotkeyHelper
    {
        internal const uint MOD_ALT = 0x0001;
        internal const uint MOD_CONTROL = 0x0002;
        internal const uint MOD_SHIFT = 0x0004;
        internal const uint MOD_WIN = 0x0008;
        internal const uint MOD_NOREPEAT = 0x4000;

        internal static readonly string[] Presets = new string[]
        {
            "Ctrl+Shift+Space",
            "Alt+Space",
            "Ctrl+Alt+V",
            "Ctrl+Shift+V",
            "F8",
            "F9",
            "F10"
        };

        internal static bool IsFunctionKey(uint vk)
        {
            return vk >= 0x70 && vk <= 0x87;
        }

        internal static bool IsAllowed(uint modifiers, uint vk)
        {
            // Esc is the shared emergency stop for both modes; Ctrl+Alt+F11 stays blocked for legacy config migration.
            // regardless of application order or currently selected mode.
            if ((modifiers & ~(MOD_CONTROL | MOD_ALT | MOD_SHIFT | MOD_WIN)) != 0) return false;
            if (vk == 0 || vk > 0xFF || vk == 0x1B) return false;
            if (modifiers == (MOD_CONTROL | MOD_ALT) && vk == 0x7A) return false;
            return modifiers != 0 || IsFunctionKey(vk);
        }

        internal static bool TryParse(string text, out uint modifiers, out uint vk, out string normalizedLabel)
        {
            modifiers = 0;
            vk = 0;
            normalizedLabel = "";
            if (string.IsNullOrWhiteSpace(text)) return false;
            string[] parts = text.Trim().Split('+');
            string keyPart = "";
            for (int i = 0; i < parts.Length; i++)
            {
                string p = parts[i].Trim();
                if (p.Length == 0) continue;
                string low = p.ToLowerInvariant();
                if (low == "ctrl" || low == "control") modifiers |= MOD_CONTROL;
                else if (low == "shift") modifiers |= MOD_SHIFT;
                else if (low == "alt") modifiers |= MOD_ALT;
                else if (low == "win" || low == "windows") modifiers |= MOD_WIN;
                else
                {
                    if (keyPart.Length > 0) return false;
                    keyPart = p;
                }
            }
            if (keyPart.Length == 0) return false;
            string kLow = keyPart.ToLowerInvariant();
            if (kLow == "space") vk = 0x20;
            else if (kLow == "enter") vk = 0x0D;
            else if (kLow == "tab") vk = 0x09;
            else if (kLow.StartsWith("f") && kLow.Length <= 3)
            {
                int fn;
                if (int.TryParse(kLow.Substring(1), out fn) && fn >= 1 && fn <= 24)
                    vk = (uint)(0x70 + fn - 1);
            }
            else if (keyPart.Length == 1)
            {
                char ch = char.ToUpperInvariant(keyPart[0]);
                if ((ch >= 'A' && ch <= 'Z') || (ch >= '0' && ch <= '9'))
                    vk = (uint)ch;
            }
            if (!IsAllowed(modifiers, vk)) return false;
            normalizedLabel = Format(modifiers, vk);
            return true;
        }

        internal static string Format(uint modifiers, uint vk)
        {
            var parts = new List<string>();
            if ((modifiers & MOD_CONTROL) != 0) parts.Add("Ctrl");
            if ((modifiers & MOD_ALT) != 0) parts.Add("Alt");
            if ((modifiers & MOD_SHIFT) != 0) parts.Add("Shift");
            if ((modifiers & MOD_WIN) != 0) parts.Add("Win");
            string keyName;
            if (vk == 0x20) keyName = "Space";
            else if (vk == 0x0D) keyName = "Enter";
            else if (vk == 0x09) keyName = "Tab";
            else if (IsFunctionKey(vk)) keyName = "F" + (vk - 0x70 + 1);
            else if ((vk >= 'A' && vk <= 'Z') || (vk >= '0' && vk <= '9')) keyName = ((char)vk).ToString();
            else keyName = "0x" + vk.ToString("X");
            parts.Add(keyName);
            return string.Join("+", parts.ToArray());
        }
    }

    internal sealed class WaveRecorder : IDisposable
    {
        private const int SampleRate = 16000;
        private const int Channels = 1;
        private const int BitsPerSample = 16;
        private const int BufferCount = 4;
        private int BufferBytes { get { return Frame == null ? 1600 : 640; } }
        internal Action<byte[]> Frame;
        internal bool StopOnly;
        private const int CALLBACK_EVENT = 0x00050000;
        private const uint WHDR_DONE = 0x00000001;

        [StructLayout(LayoutKind.Sequential)]
        internal struct WAVEFORMATEX
        {
            public ushort wFormatTag;
            public ushort nChannels;
            public uint nSamplesPerSec;
            public uint nAvgBytesPerSec;
            public ushort nBlockAlign;
            public ushort wBitsPerSample;
            public ushort cbSize;
        }

        [StructLayout(LayoutKind.Sequential)]
        internal struct WAVEHDR
        {
            public IntPtr lpData;
            public uint dwBufferLength;
            public uint dwBytesRecorded;
            public IntPtr dwUser;
            public uint dwFlags;
            public uint dwLoops;
            public IntPtr lpNext;
            public IntPtr reserved;
        }

        internal interface IWaveInApi
        {
            int Open(out IntPtr device, ref WAVEFORMATEX format, AutoResetEvent signal);
            int Prepare(IntPtr device, IntPtr header, int size);
            int Add(IntPtr device, IntPtr header, int size);
            int Start(IntPtr device);
            int Stop(IntPtr device);
            int Reset(IntPtr device);
            int Unprepare(IntPtr device, IntPtr header, int size);
            int Close(IntPtr device);
        }

        private sealed class NativeWaveInApi : IWaveInApi
        {
            [DllImport("winmm.dll")] private static extern int waveInOpen(out IntPtr phwi, uint uDeviceID, ref WAVEFORMATEX pwfx, IntPtr dwCallback, IntPtr dwInstance, int fdwOpen);
            [DllImport("winmm.dll")] private static extern int waveInPrepareHeader(IntPtr hwi, IntPtr pwh, int cbwh);
            [DllImport("winmm.dll")] private static extern int waveInUnprepareHeader(IntPtr hwi, IntPtr pwh, int cbwh);
            [DllImport("winmm.dll")] private static extern int waveInAddBuffer(IntPtr hwi, IntPtr pwh, int cbwh);
            [DllImport("winmm.dll")] private static extern int waveInStart(IntPtr hwi);
            [DllImport("winmm.dll")] private static extern int waveInStop(IntPtr hwi);
            [DllImport("winmm.dll")] private static extern int waveInReset(IntPtr hwi);
            [DllImport("winmm.dll")] private static extern int waveInClose(IntPtr hwi);
            public int Open(out IntPtr d, ref WAVEFORMATEX f, AutoResetEvent e){return waveInOpen(out d,0xFFFFFFFFu,ref f,e.SafeWaitHandle.DangerousGetHandle(),IntPtr.Zero,CALLBACK_EVENT);}
            public int Prepare(IntPtr d,IntPtr h,int s){return waveInPrepareHeader(d,h,s);}
            public int Add(IntPtr d,IntPtr h,int s){return waveInAddBuffer(d,h,s);}
            public int Start(IntPtr d){return waveInStart(d);}
            public int Stop(IntPtr d){return waveInStop(d);}
            public int Reset(IntPtr d){return waveInReset(d);}
            public int Unprepare(IntPtr d,IntPtr h,int s){return waveInUnprepareHeader(d,h,s);}
            public int Close(IntPtr d){return waveInClose(d);}
        }

        private readonly object sync = new object();
        private readonly IWaveInApi api;
        private readonly MemoryStream pcm = new MemoryStream();
        private volatile bool overflow, captureFailed;
        internal bool TooLong {get{return overflow;}}
        internal bool CaptureFailed {get{return captureFailed;}}
        private readonly IntPtr[] headers = new IntPtr[BufferCount];
        private readonly IntPtr[] buffers = new IntPtr[BufferCount];
        private readonly bool[] prepared = new bool[BufferCount];
        private readonly Queue<int> queued = new Queue<int>();
        private AutoResetEvent dataReady;
        private IntPtr device = IntPtr.Zero;
        private volatile bool recording;
        private bool disposed;
        private bool started;
        private int epoch;
        // If a stubborn driver refuses to return/close a buffer, retaining the
        // native resources until process exit is safer than freeing live memory.
        // Do not open another recorder after such an unresolved disposal.
        private static readonly object quarantineSync = new object();
        private static readonly List<WaveRecorder> quarantined = new List<WaveRecorder>();

        internal WaveRecorder():this(new NativeWaveInApi()){}
        internal WaveRecorder(IWaveInApi api){if(api==null)throw new ArgumentNullException("api");this.api=api;}

        internal event Action<double> LevelChanged;
        internal bool IsRecording { get { return recording; } }

        private static readonly int HeaderSize=Marshal.SizeOf(typeof(WAVEHDR));
        private bool Checked(Func<int> native)
        {
            try{if(native()==0)return true;}catch{}
            captureFailed=true;return false;
        }

        internal bool Start()
        {
            lock (sync)
            {
                if(recording||disposed)return false;
                lock(quarantineSync)if(quarantined.Count>0)return false;
                if(device!=IntPtr.Zero){Cleanup(false);if(device!=IntPtr.Zero)return false;}
                ClearPcm();overflow=false;captureFailed=false;started=false;
                var fmt=new WAVEFORMATEX{wFormatTag=1,nChannels=Channels,nSamplesPerSec=SampleRate,wBitsPerSample=BitsPerSample,nBlockAlign=(ushort)(Channels*BitsPerSample/8),nAvgBytesPerSec=(uint)(SampleRate*Channels*BitsPerSample/8),cbSize=0};
                try
                {
                    dataReady=new AutoResetEvent(false);
                    if(api.Open(out device,ref fmt,dataReady)!=0||device==IntPtr.Zero){captureFailed=true;Cleanup(false);return false;}
                    for(int i=0;i<BufferCount;i++)
                    {
                        buffers[i]=Marshal.AllocHGlobal(BufferBytes);
                        headers[i]=Marshal.AllocHGlobal(HeaderSize);
                        var hdr=new WAVEHDR{lpData=buffers[i],dwBufferLength=(uint)BufferBytes,dwUser=new IntPtr(i)};
                        Marshal.StructureToPtr(hdr,headers[i],false);
                        int slot=i;
                        // Unprepare is harmless on an unprepared header. Mark the
                        // attempt first so a partial native failure cannot free it early.
                        prepared[i]=true;
                        if(!Checked(()=>api.Prepare(device,headers[slot],HeaderSize))){Cleanup(false);return false;}
                        if(!QueueBuffer(i)){Cleanup(false);return false;}
                    }
                    if(!Checked(()=>api.Start(device))){Cleanup(false);return false;}
                    started=true;recording=true;
                    int generation=++epoch;var signal=dataReady;
                    var worker=new Thread(()=>CaptureLoop(generation,signal)){IsBackground=true,Name="ocu-wave-input"};worker.Start();
                    return true;
                }
                catch{captureFailed=true;recording=false;Cleanup(false);return false;}
            }
        }

        private bool QueueBuffer(int i)
        {
            var hdr=(WAVEHDR)Marshal.PtrToStructure(headers[i],typeof(WAVEHDR));
            hdr.dwBytesRecorded=0;hdr.dwFlags&=~WHDR_DONE;
            Marshal.StructureToPtr(hdr,headers[i],false);
            if(!Checked(()=>api.Add(device,headers[i],HeaderSize)))return false;
            queued.Enqueue(i);return true;
        }

        private void CaptureLoop(int generation,AutoResetEvent signal)
        {
            // WinMM event notification permits all driver operations on this
            // worker, not inside waveInProc (calling WinMM there can deadlock).
            while(true)
            {
                try{signal.WaitOne(50);}catch(ObjectDisposedException){return;}
                double level=0;
                lock(sync)
                {
                    if(generation!=epoch||!recording||captureFailed)return;
                    try{level=Drain(true);}catch{captureFailed=true;return;}
                }
                var handler=LevelChanged;
                if(handler!=null){try{handler(level);}catch{}}
            }
        }

        // WinMM completes input headers FIFO. A coalesced event is allowed:
        // drain the queue head until pending, exactly once, including reset tail.
        private double Drain(bool requeue)
        {
            double maxLevel=0;
            while(queued.Count>0)
            {
                int i=queued.Peek();
                var hdr=(WAVEHDR)Marshal.PtrToStructure(headers[i],typeof(WAVEHDR));
                if((hdr.dwFlags&WHDR_DONE)==0)break;
                queued.Dequeue();
                if(hdr.dwBytesRecorded>BufferBytes||(hdr.dwBytesRecorded%2)!=0||hdr.lpData!=buffers[i]){captureFailed=true;break;}
                int bytes=(int)hdr.dwBytesRecorded;
                if(bytes>0&&!captureFailed)
                {
                    byte[] chunk=new byte[bytes];
                    try
                    {
                        Marshal.Copy(hdr.lpData,chunk,0,bytes);
                        var consumer=Frame;
                        if(consumer!=null)consumer((byte[])chunk.Clone());
                        if(!StopOnly){
                            if(pcm.Length+bytes<=SampleRate*Channels*(BitsPerSample/8)*120&&!overflow)pcm.Write(chunk,0,bytes);
                            else overflow=true;
                        }
                        double sum=0;for(int j=0;j<bytes;j+=2){double sample=BitConverter.ToInt16(chunk,j)/32768.0;sum+=sample*sample;}
                        maxLevel=Math.Max(maxLevel,Math.Min(1.0,Math.Sqrt(sum/(bytes/2))*5.0));
                    }
                    finally{Array.Clear(chunk,0,chunk.Length);}
                }
                if(requeue&&!overflow&&!captureFailed&&!QueueBuffer(i))break;
            }
            return maxLevel;
        }

        private void FreeBuffer(int i)
        {
            if(headers[i]!=IntPtr.Zero){Marshal.FreeHGlobal(headers[i]);headers[i]=IntPtr.Zero;}
            if(buffers[i]!=IntPtr.Zero){for(int j=0;j<BufferBytes;j++)Marshal.WriteByte(buffers[i],j,0);Marshal.FreeHGlobal(buffers[i]);buffers[i]=IntPtr.Zero;}
        }
        private void ClearPcm(){var buffer=pcm.GetBuffer();Array.Clear(buffer,0,buffer.Length);pcm.SetLength(0);}

        // Caller holds sync. Only unprepared buffers may be freed. Closing the
        // event is safe only after a successful device close.
        private void Cleanup(bool keepTail)
        {
            recording=false;epoch++;
            if(dataReady!=null)dataReady.Set();
            if(device!=IntPtr.Zero)
            {
                if(started)Checked(()=>api.Stop(device));
                bool reset=Checked(()=>api.Reset(device));
                started=false;
                if(reset&&keepTail&&!captureFailed)
                {
                    try{Drain(false);if(queued.Count!=0)captureFailed=true;}catch{captureFailed=true;}
                }
                bool allReleased=true;
                for(int i=0;i<BufferCount;i++)
                {
                    int slot=i;
                    if(prepared[i])
                    {
                        if(!Checked(()=>api.Unprepare(device,headers[slot],HeaderSize))){allReleased=false;continue;}
                        prepared[i]=false;
                    }
                    FreeBuffer(i);
                }
                if(allReleased&&Checked(()=>api.Close(device)))device=IntPtr.Zero;
            }
            else for(int i=0;i<BufferCount;i++)FreeBuffer(i);
            // A failed reset may leave stale queue entries, but they will never
            // be read again; retries only attempt native cleanup.
            queued.Clear();
            if(device==IntPtr.Zero&&dataReady!=null){dataReady.Dispose();dataReady=null;}
        }

        internal const int MinAudioDurationMs = 250;
        internal const double MinAudioRms = 0.008;

        internal static bool HasSufficientSpeech(byte[] wav, out string reason)
        {
            reason = "";
            if (wav == null || wav.Length <= 44) { reason = "too_short"; return false; }
            int pcmBytes = wav.Length - 44;
            int minBytes = (SampleRate * Channels * (BitsPerSample / 8) * MinAudioDurationMs) / 1000;
            if (pcmBytes < minBytes) { reason = "too_short"; return false; }
            int samples = pcmBytes / 2;
            double sum = 0.0;
            for (int i = 44; i + 1 < wav.Length; i += 2)
            {
                double sample = BitConverter.ToInt16(wav, i) / 32768.0;
                sum += sample * sample;
            }
            double rms = Math.Sqrt(sum / Math.Max(1, samples));
            if (rms < MinAudioRms) { reason = "too_quiet"; return false; }
            return true;
        }

        internal byte[] StopAndBuildWav()
        {
            byte[] payload;
            lock(sync)
            {
                if(!recording&&device==IntPtr.Zero)return new byte[0];
                Cleanup(true);
                payload=overflow||captureFailed?new byte[0]:pcm.ToArray();
                ClearPcm();
            }
            if(payload.Length==0)return payload;
            try{return WrapPcmAsWav(payload,SampleRate,Channels,BitsPerSample);}
            finally{Array.Clear(payload,0,payload.Length);}
        }

        internal static byte[] WrapPcmAsWav(byte[] pcmData, int sampleRate, int channels, int bitsPerSample)
        {
            using (var ms = new MemoryStream(44 + pcmData.Length))
            using (var bw = new BinaryWriter(ms))
            {
                int byteRate = sampleRate * channels * bitsPerSample / 8;
                short blockAlign = (short)(channels * bitsPerSample / 8);
                bw.Write(Encoding.ASCII.GetBytes("RIFF"));
                bw.Write(36 + pcmData.Length);
                bw.Write(Encoding.ASCII.GetBytes("WAVE"));
                bw.Write(Encoding.ASCII.GetBytes("fmt "));
                bw.Write(16);
                bw.Write((short)1);
                bw.Write((short)channels);
                bw.Write(sampleRate);
                bw.Write(byteRate);
                bw.Write(blockAlign);
                bw.Write((short)bitsPerSample);
                bw.Write(Encoding.ASCII.GetBytes("data"));
                bw.Write(pcmData.Length);
                bw.Write(pcmData);
                return ms.ToArray();
            }
        }

        public void Dispose()
        {
            lock(sync)
            {
                if(disposed)return;
                disposed=true;Cleanup(false);ClearPcm();pcm.Dispose();
                if(device!=IntPtr.Zero){lock(quarantineSync)quarantined.Add(this);}
            }
        }
    }

    internal sealed class LocalSpeech : IDisposable
    {
        private readonly int port;
        private readonly string bearer, key=Guid.NewGuid().ToString("N");
        private readonly CancellationTokenSource life=new CancellationTokenSource();
        private readonly System.Collections.Concurrent.BlockingCollection<byte[]> frames=
            new System.Collections.Concurrent.BlockingCollection<byte[]>(20);
        private Task<Json> pump;
        private int seq;
        private volatile bool overflow;
        internal event Action<string> Partial;
        internal event Action Stop;
        internal event Action Failed;
        internal LocalSpeech(int port,string bearer){this.port=port; this.bearer=bearer;}
        internal async Task Open(bool dictate,CancellationToken cancel)
        {
            var reply=await VoiceTranscriber.StreamCall(port,bearer,new {op="open",key=key,dictate=dictate},cancel);
            if(!Equals(reply["ok"],true))throw new InvalidDataException();
            pump=Task.Run((Func<Task<Json>>)Run);
        }
        internal void Push(byte[] data)
        {
            try{if(frames.TryAdd(data))return;}
            catch(InvalidOperationException){}
            Array.Clear(data,0,data.Length);
            overflow=true;
        }
        private async Task<Json> Run()
        {
            try{
                while(true){
                    byte[] data;
                    if(overflow)throw new IOException();
                    bool final=!frames.TryTake(out data,1200,life.Token);
                    if(final && !frames.IsCompleted)throw new TimeoutException();
                    Json reply;
                    using(var timeout=CancellationTokenSource.CreateLinkedTokenSource(life.Token)){
                        timeout.CancelAfter(final?5000:1200);
                        try{
                            reply=await VoiceTranscriber.StreamCall(port,bearer,new {
                                op=final?"end":"frame",key=key,seq=seq++,pcm=final?"":Convert.ToBase64String(data)
                            },timeout.Token).ConfigureAwait(false);
                        }finally{if(data!=null)Array.Clear(data,0,data.Length);}
                    }
                    if(!Equals(reply["ok"],true))throw new InvalidDataException();
                    if(reply.ContainsKey("stop")&&Equals(reply["stop"],true)){
                        if(Stop!=null)Stop();
                        return new Json{{"ok",true},{"text",""}};
                    }
                    if(final)return reply;
                    if(reply.ContainsKey("text")&&Partial!=null)Partial(Convert.ToString(reply["text"]));
                }
            }catch(Exception){
                if(!life.IsCancellationRequested && Failed!=null)Failed();
                return new Json{{"ok",false},{"error","stream_unavailable"}};
            }finally{
                byte[] rest;while(frames.TryTake(out rest))Array.Clear(rest,0,rest.Length);
            }
        }
        internal async Task<Json> Finish()
        {
            frames.CompleteAdding();
            return await pump;
        }
        public void Dispose()
        {
            if(life.IsCancellationRequested)return;
            life.Cancel();frames.CompleteAdding();
            Task.Run(async delegate {try{await VoiceTranscriber.StreamCall(port,bearer,new{op="close",key=key},CancellationToken.None);}catch{}});
        }
    }

    internal static class VoiceTranscriber
    {
        private static readonly HttpClient Client = new HttpClient(new HttpClientHandler
        {
            AllowAutoRedirect = false, UseProxy = false, UseCookies = false
        }) { MaxResponseContentBufferSize = 4 * 1024 * 1024, Timeout = TimeSpan.FromSeconds(120) };

        private static readonly HttpClient PublicClient = new HttpClient(new HttpClientHandler
        {
            AllowAutoRedirect = false, UseProxy = true, UseCookies = false
        }) { MaxResponseContentBufferSize = 4 * 1024 * 1024, Timeout = TimeSpan.FromSeconds(120) };

        internal static async Task<Json> StreamCall(int port,string bearer,object command,CancellationToken token)
        {
            using(var req=new HttpRequestMessage(HttpMethod.Post,"http://127.0.0.1:"+port+"/_hub/admin/voice-stream")){
                req.Headers.Authorization=new AuthenticationHeaderValue("Bearer",bearer);
                var ser=new JavaScriptSerializer();
                req.Content=new StringContent(ser.Serialize(command),Encoding.UTF8,"application/json");
                using(var res=await Client.SendAsync(req,token).ConfigureAwait(false)){
                    res.EnsureSuccessStatusCode();
                    return ser.Deserialize<Json>(await res.Content.ReadAsStringAsync().ConfigureAwait(false));
                }
            }
        }

        internal static async Task<Json> LocalStatus(int port, string bearer, string model, CancellationToken cancel)
        {
            string url = "http://127.0.0.1:" + port + "/_hub/admin/voice-status";
            var serializer = new JavaScriptSerializer();
            using (var req = new HttpRequestMessage(HttpMethod.Post, url))
            {
                req.Headers.Authorization = new AuthenticationHeaderValue("Bearer", bearer);
                req.Content = new StringContent(serializer.Serialize(new { model = model }), Encoding.UTF8, "application/json");
                using (var resp = await Client.SendAsync(req, cancel).ConfigureAwait(false))
                {
                    string body = await resp.Content.ReadAsStringAsync().ConfigureAwait(false);
                    return serializer.Deserialize<Json>(body);
                }
            }
        }

        internal static async Task<Json> DownloadLocalModel(int port, string bearer, string model, CancellationToken cancel)
        {
            string url = "http://127.0.0.1:" + port + "/_hub/admin/voice-download";
            var serializer = new JavaScriptSerializer();
            using (var req = new HttpRequestMessage(HttpMethod.Post, url))
            {
                req.Headers.Authorization = new AuthenticationHeaderValue("Bearer", bearer);
                req.Content = new StringContent(serializer.Serialize(new { model = model }), Encoding.UTF8, "application/json");
                using (var resp = await Client.SendAsync(req, cancel).ConfigureAwait(false))
                {
                    string body = await resp.Content.ReadAsStringAsync().ConfigureAwait(false);
                    return serializer.Deserialize<Json>(body);
                }
            }
        }

        internal static string WhisperLanguageFromLocale(string locale)
        {
            if (string.IsNullOrWhiteSpace(locale)) return null;
            string primary = locale.Trim().Replace('_', '-').Split('-')[0].ToLowerInvariant();
            switch (primary)
            {
                case "zh":
                case "en":
                case "ja":
                case "ko":
                case "fr":
                case "de":
                case "it":
                case "ru":
                case "es":
                    return primary;
                default:
                    return null;
            }
        }

        internal static string ResolveLanguage(VoiceSettings settings, string uiLocale)
        {
            // The pinned DSH SenseVoice bridge currently exposes only automatic detection.
            if (settings != null && settings.Route == 4) return null;
            string mode = (settings != null && !string.IsNullOrWhiteSpace(settings.LanguageMode))
                ? settings.LanguageMode.Trim()
                : "follow_ui";
            if (string.Equals(mode, "auto", StringComparison.OrdinalIgnoreCase))
                return null;
            if (string.Equals(mode, "follow_ui", StringComparison.OrdinalIgnoreCase))
                return WhisperLanguageFromLocale(uiLocale);
            return WhisperLanguageFromLocale(mode);
        }

        internal static async Task<Json> Transcribe(VoiceSettings settings, byte[] wavBytes, CancellationToken cancel, string language = null)
        {
            string error;var plan=VoiceRoutePlan.Resolve(settings,out error);
            if(plan==null)return new Json{{"ok",false},{"error",error??"not_configured"}};
            return await Transcribe(plan,wavBytes,cancel,language).ConfigureAwait(false);
        }

        internal static async Task<Json> Transcribe(VoiceRoutePlan plan, byte[] wavBytes, CancellationToken cancel, string language=null, HttpClient transport=null)
        {
            cancel.ThrowIfCancellationRequested();
            if(VoiceSettings.RuntimeBlocked)return new Json{{"ok",false},{"error","voice_save_not_revoked"}};
            if(plan==null||!plan.Approved)return new Json{{"ok",false},{"error","voice_consent"}};
            if(wavBytes==null||wavBytes.Length<=44)return new Json{{"ok",false},{"error","empty_audio"}};
            // Recorder generates canonical 16kHz mono PCM16; enforce actual
            // duration and format before crossing the network or local daemon.
            if(wavBytes.Length>44+16000*2*120||wavBytes.Length>8*1024*1024)
                return new Json{{"ok",false},{"error","audio_too_long"}};
            if(Encoding.ASCII.GetString(wavBytes,0,4)!="RIFF"||Encoding.ASCII.GetString(wavBytes,8,4)!="WAVE"||
               Encoding.ASCII.GetString(wavBytes,12,4)!="fmt "||BitConverter.ToInt16(wavBytes,20)!=1||
               BitConverter.ToInt16(wavBytes,22)!=1||BitConverter.ToInt32(wavBytes,24)!=16000||
               BitConverter.ToInt16(wavBytes,34)!=16||Encoding.ASCII.GetString(wavBytes,36,4)!="data"||
               BitConverter.ToInt32(wavBytes,40)!=wavBytes.Length-44)
                return new Json{{"ok",false},{"error","invalid_audio"}};
            string lang=WhisperLanguageFromLocale(language);
            var serializer=new JavaScriptSerializer{MaxJsonLength=8*1024*1024};
            var client=transport??(plan.Route==1 || (plan.Route!=4 && PlannerSettings.IsLoopback(new Uri(plan.Endpoint))) ? Client : PublicClient);
            if(plan.Route==1)
            {
                int port;string bearer;
                if(!DesktopView.TryReadHubEndpoint(out port,out bearer))return new Json{{"ok",false},{"error","offline"}};
                var bodyObj=new Json{{"audio_b64",Convert.ToBase64String(wavBytes)},{"model",plan.Model}};
                if(!String.IsNullOrEmpty(lang))bodyObj["language"]=lang;
                using(var req=new HttpRequestMessage(HttpMethod.Post,"http://127.0.0.1:"+port+"/_hub/admin/voice-transcribe"))
                {
                    req.Headers.Authorization=new AuthenticationHeaderValue("Bearer",bearer);
                    req.Content=new StringContent(serializer.Serialize(bodyObj),Encoding.UTF8,"application/json");
                    cancel.ThrowIfCancellationRequested();
                    if(VoiceSettings.RuntimeBlocked)return new Json{{"ok",false},{"error","voice_save_not_revoked"}};
                    using(var resp=await client.SendAsync(req,cancel).ConfigureAwait(false))
                    {cancel.ThrowIfCancellationRequested();if(VoiceSettings.RuntimeBlocked)return new Json{{"ok",false},{"error","voice_save_not_revoked"}};return serializer.Deserialize<Json>(await resp.Content.ReadAsStringAsync().ConfigureAwait(false));}
                }
            }
            if(plan.Route==4)
            {
                try
                {
                    string fail;var current=PlannerSettings.ResolveEffective(out fail);
                    Func<bool> consent=()=>!VoiceSettings.RuntimeBlocked&&VoiceRoutePlan.Same(plan,VoiceRoutePlan.Resolve(VoiceSettings.Read(),out fail));
                    if(current==null||!current.IsDsh||!consent())return new Json{{"ok",false},{"error","dsh.changed"}};
                    string text=await DshHostClient.Transcribe(current,wavBytes,consent,cancel).ConfigureAwait(false);
                    if(!consent())return new Json{{"ok",false},{"error","dsh.changed"}};
                    return new Json{{"ok",true},{"text",text},{"offline",true}};
                }
                catch(PlannerConnectionException ex){return new Json{{"ok",false},{"error",ex.ErrorKey}};}
            }
            // Explicit route and same approved destination, no retries, redirect,
            // silent network fallback, or extraction of local Agent credentials.
            using(var req=plan.BuildRequest(wavBytes,lang))
            {
                cancel.ThrowIfCancellationRequested();
                if(VoiceSettings.RuntimeBlocked)return new Json{{"ok",false},{"error","voice_save_not_revoked"}};
                using(var resp=await client.SendAsync(req,cancel).ConfigureAwait(false))
                {
                    cancel.ThrowIfCancellationRequested();
                    if(VoiceSettings.RuntimeBlocked)return new Json{{"ok",false},{"error","voice_save_not_revoked"}};
                    if((int)resp.StatusCode!=200)return new Json{{"ok",false},{"error","cloud_failed"}};
                    var parsed=serializer.Deserialize<Json>(await resp.Content.ReadAsStringAsync().ConfigureAwait(false));
                    cancel.ThrowIfCancellationRequested();
                    if(parsed==null||!parsed.ContainsKey("text")||!(parsed["text"] is string))return new Json{{"ok",false},{"error","cloud_failed"}};
                    return new Json{{"ok",true},{"text",(string)parsed["text"]},{"offline",false}};
                }
            }
        }

    }

    internal sealed class WaveformMeter : FrameworkElement
    {
        private const int BarCount = 12;
        private readonly double[] levels = new double[BarCount];
        private int head;
        internal Brush MeterBrush { get; set; }

        internal WaveformMeter()
        {
            Width = 54;
            Height = 26;
            VerticalAlignment = VerticalAlignment.Center;
            Margin = new Thickness(4, 0, 2, 0);
            Visibility = Visibility.Collapsed;
        }

        internal void Push(double level)
        {
            if (Double.IsNaN(level) || Double.IsInfinity(level) || level < 0.03) level = 0.0;
            if (level > 1.0) level = 1.0;
            levels[head] = level;
            head = (head + 1) % BarCount;
            InvalidateVisual();
        }

        internal void Reset()
        {
            for (int i = 0; i < BarCount; i++) levels[i] = 0.0;
            InvalidateVisual();
        }

        protected override void OnRender(DrawingContext dc)
        {
            double w = ActualWidth > 0 ? ActualWidth : Width;
            double h = ActualHeight > 0 ? ActualHeight : Height;
            double gap = Math.Min(1.5,w/BarCount*.45);
            double barW = Math.Max(1.0, (w - gap * (BarCount - 1)) / BarCount);
            var brush = MeterBrush ?? new SolidColorBrush(Color.FromRgb(25, 90, 69));
            for (int i = 0; i < BarCount; i++)
            {
                double val = levels[(head + i) % BarCount];
                double bh = Math.Max(2.0, val * (h - 4.0));
                double x = i * (barW + gap);
                double y = (h - bh) / 2.0;
                dc.DrawRoundedRectangle(brush, null, new Rect(x, y, barW, bh), 1.5, 1.5);
            }
        }
    }
}
