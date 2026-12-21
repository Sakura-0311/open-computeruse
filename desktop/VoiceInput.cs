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
        // 0 = unconfigured, 1 = local offline Whisper, 2 = cloud OpenAI-compatible audio/transcriptions
        public int Route { get; set; }
        public string LocalModel { get; set; }
        public string CloudEndpoint { get; set; }
        public string CloudModel { get; set; }
        public string CloudKey { get; set; }
        public bool HotkeyEnabled { get; set; }
        public uint HotkeyModifiers { get; set; }
        public uint HotkeyVk { get; set; }
        public string HotkeyLabel { get; set; }
        public bool VoiceStopEnabled { get; set; }
        public string LanguageMode { get; set; }

        public VoiceSettings()
        {
            Configured = false;
            Route = 0;
            LocalModel = "tiny";
            CloudEndpoint = "https://api.openai.com/v1/audio/transcriptions";
            CloudModel = "whisper-1";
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

        internal bool Valid()
        {
            if (!Configured) return false;
            if (Route == 1)
            {
                string m = (LocalModel ?? "").Trim().ToLowerInvariant();
                return m == "tiny" || m == "base" || m == "small";
            }
            if (Route == 2)
            {
                Uri uri;
                return !string.IsNullOrWhiteSpace(CloudModel)
                    && !string.IsNullOrWhiteSpace(CloudKey)
                    && !CloudKey.Contains("\n") && !CloudKey.Contains("\r")
                    && Uri.TryCreate(CloudEndpoint, UriKind.Absolute, out uri)
                    && (uri.Scheme == "https" || (uri.Scheme == "http" && uri.Host == "127.0.0.1"))
                    && uri.UserInfo == "" && uri.Query == "" && uri.Fragment == "";
            }
            return false;
        }

        internal static VoiceSettings Read()
        {
            try
            {
                string path = FileName;
                if (!File.Exists(path)) return new VoiceSettings();
                byte[] plain = ProtectedData.Unprotect(File.ReadAllBytes(path), null, DataProtectionScope.CurrentUser);
                try
                {
                    var parsed = new JavaScriptSerializer().Deserialize<VoiceSettings>(Encoding.UTF8.GetString(plain));
                    if (parsed == null) return new VoiceSettings();
                    if (parsed.HotkeyVk == 0)
                    {
                        parsed.HotkeyModifiers = VoiceHotkeyHelper.MOD_CONTROL | VoiceHotkeyHelper.MOD_SHIFT;
                        parsed.HotkeyVk = 0x20;
                        parsed.HotkeyLabel = "Ctrl+Shift+Space";
                    }
                    if (string.IsNullOrWhiteSpace(parsed.HotkeyLabel))
                        parsed.HotkeyLabel = VoiceHotkeyHelper.Format(parsed.HotkeyModifiers, parsed.HotkeyVk);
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
            byte[] plain = Encoding.UTF8.GetBytes(new JavaScriptSerializer().Serialize(this));
            try
            {
                byte[] data = ProtectedData.Protect(plain, null, DataProtectionScope.CurrentUser);
                string path = FileName;
                Directory.CreateDirectory(Path.GetDirectoryName(path));
                string temp = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
                File.WriteAllBytes(temp, data);
                if (File.Exists(path)) File.Replace(temp, path, null);
                else File.Move(temp, path);
            }
            finally { Array.Clear(plain, 0, plain.Length); }
        }

        internal static void Clear()
        {
            if (File.Exists(FileName)) File.Delete(FileName);
        }
    }

    internal static class VoiceHotkeyHelper
    {
        internal const uint MOD_ALT = 0x0001;
        internal const uint MOD_CONTROL = 0x0002;
        internal const uint MOD_SHIFT = 0x0004;
        internal const uint MOD_WIN = 0x0008;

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
            if (vk == 0) return false;
            // Reject bare non-function keys so global hotkeys never swallow normal typing.
            if (modifiers == 0 && !IsFunctionKey(vk)) return false;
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
        private const int BufferBytes = 1600; // 50ms at 16kHz 16-bit mono
        private const int CALLBACK_FUNCTION = 0x00030000;
        private const int WIM_DATA = 0x3C0;

        [StructLayout(LayoutKind.Sequential)]
        private struct WAVEFORMATEX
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
        private struct WAVEHDR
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

        private delegate void WaveInProc(IntPtr hwi, uint uMsg, IntPtr dwInstance, IntPtr dwParam1, IntPtr dwParam2);

        [DllImport("winmm.dll")]
        private static extern int waveInOpen(out IntPtr phwi, uint uDeviceID, ref WAVEFORMATEX pwfx, WaveInProc dwCallback, IntPtr dwInstance, int fdwOpen);
        [DllImport("winmm.dll")]
        private static extern int waveInPrepareHeader(IntPtr hwi, IntPtr pwh, int cbwh);
        [DllImport("winmm.dll")]
        private static extern int waveInUnprepareHeader(IntPtr hwi, IntPtr pwh, int cbwh);
        [DllImport("winmm.dll")]
        private static extern int waveInAddBuffer(IntPtr hwi, IntPtr pwh, int cbwh);
        [DllImport("winmm.dll")]
        private static extern int waveInStart(IntPtr hwi);
        [DllImport("winmm.dll")]
        private static extern int waveInStop(IntPtr hwi);
        [DllImport("winmm.dll")]
        private static extern int waveInReset(IntPtr hwi);
        [DllImport("winmm.dll")]
        private static extern int waveInClose(IntPtr hwi);

        private readonly object sync = new object();
        private readonly MemoryStream pcm = new MemoryStream();
        private readonly IntPtr[] headers = new IntPtr[BufferCount];
        private readonly IntPtr[] buffers = new IntPtr[BufferCount];
        private WaveInProc callback;
        private IntPtr device = IntPtr.Zero;
        private volatile bool recording;
        private bool disposed;

        internal event Action<double> LevelChanged;
        internal bool IsRecording { get { return recording; } }

        internal bool Start()
        {
            lock (sync)
            {
                if (recording || disposed) return false;
                pcm.SetLength(0);
                var fmt = new WAVEFORMATEX
                {
                    wFormatTag = 1,
                    nChannels = Channels,
                    nSamplesPerSec = SampleRate,
                    wBitsPerSample = BitsPerSample,
                    nBlockAlign = (ushort)(Channels * BitsPerSample / 8),
                    nAvgBytesPerSec = (uint)(SampleRate * Channels * BitsPerSample / 8),
                    cbSize = 0
                };
                callback = OnWaveMessage;
                if (waveInOpen(out device, 0xFFFFFFFFu, ref fmt, callback, IntPtr.Zero, CALLBACK_FUNCTION) != 0)
                {
                    device = IntPtr.Zero;
                    return false;
                }
                int hdrSize = Marshal.SizeOf(typeof(WAVEHDR));
                for (int i = 0; i < BufferCount; i++)
                {
                    buffers[i] = Marshal.AllocHGlobal(BufferBytes);
                    headers[i] = Marshal.AllocHGlobal(hdrSize);
                    var hdr = new WAVEHDR
                    {
                        lpData = buffers[i],
                        dwBufferLength = BufferBytes,
                        dwUser = new IntPtr(i)
                    };
                    Marshal.StructureToPtr(hdr, headers[i], false);
                    waveInPrepareHeader(device, headers[i], hdrSize);
                    waveInAddBuffer(device, headers[i], hdrSize);
                }
                recording = true;
                if (waveInStart(device) != 0)
                {
                    StopAndBuildWav();
                    return false;
                }
                return true;
            }
        }

        private void OnWaveMessage(IntPtr hwi, uint uMsg, IntPtr dwInstance, IntPtr dwParam1, IntPtr dwParam2)
        {
            if (uMsg != WIM_DATA || !recording) return;
            try
            {
                var hdr = (WAVEHDR)Marshal.PtrToStructure(dwParam1, typeof(WAVEHDR));
                int bytes = (int)hdr.dwBytesRecorded;
                if (bytes > 0)
                {
                    byte[] chunk = new byte[bytes];
                    Marshal.Copy(hdr.lpData, chunk, 0, bytes);
                    lock (sync)
                    {
                        if (pcm.Length + chunk.Length < 10 * 1024 * 1024)
                            pcm.Write(chunk, 0, chunk.Length);
                    }
                    double sumSq = 0.0;
                    int sampleCount = bytes / 2;
                    for (int i = 0; i < sampleCount; i++)
                    {
                        short sample = BitConverter.ToInt16(chunk, i * 2);
                        double norm = sample / 32768.0;
                        sumSq += norm * norm;
                    }
                    double rms = sampleCount > 0 ? Math.Sqrt(sumSq / sampleCount) : 0.0;
                    double level = Math.Min(1.0, rms * 5.0);
                    var handler = LevelChanged;
                    if (handler != null) handler(level);
                }
                if (recording && device != IntPtr.Zero)
                    waveInAddBuffer(device, dwParam1, Marshal.SizeOf(typeof(WAVEHDR)));
            }
            catch { }
        }

        internal byte[] StopAndBuildWav()
        {
            byte[] payload;
            lock (sync)
            {
                if (!recording && device == IntPtr.Zero) return new byte[0];
                recording = false;
                if (device != IntPtr.Zero)
                {
                    try { waveInStop(device); } catch { }
                    try { waveInReset(device); } catch { }
                    int hdrSize = Marshal.SizeOf(typeof(WAVEHDR));
                    for (int i = 0; i < BufferCount; i++)
                    {
                        if (headers[i] != IntPtr.Zero)
                        {
                            try { waveInUnprepareHeader(device, headers[i], hdrSize); } catch { }
                            Marshal.FreeHGlobal(headers[i]);
                            headers[i] = IntPtr.Zero;
                        }
                        if (buffers[i] != IntPtr.Zero)
                        {
                            Marshal.FreeHGlobal(buffers[i]);
                            buffers[i] = IntPtr.Zero;
                        }
                    }
                    try { waveInClose(device); } catch { }
                    device = IntPtr.Zero;
                }
                payload = pcm.ToArray();
            }
            if (payload.Length == 0) return payload;
            return WrapPcmAsWav(payload, SampleRate, Channels, BitsPerSample);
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
            disposed = true;
            StopAndBuildWav();
            pcm.Dispose();
        }
    }

    internal static class VoiceTranscriber
    {
        private static readonly HttpClient Client = new HttpClient(new HttpClientHandler
        {
            AllowAutoRedirect = false, UseProxy = false, UseCookies = false
        }) { MaxResponseContentBufferSize = 4 * 1024 * 1024, Timeout = TimeSpan.FromSeconds(120) };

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
            if (settings == null || !settings.Valid())
                return new Json { { "ok", false }, { "error", "not_configured" } };
            if (wavBytes == null || wavBytes.Length < 44)
                return new Json { { "ok", false }, { "error", "empty_audio" } };

            string lang = WhisperLanguageFromLocale(language);
            var serializer = new JavaScriptSerializer { MaxJsonLength = 4194304 };
            if (settings.Route == 1)
            {
                int port;
                string bearer;
                if (!DesktopView.TryReadHubEndpoint(out port, out bearer))
                    return new Json { { "ok", false }, { "error", "offline" } };
                string url = "http://127.0.0.1:" + port + "/_hub/admin/voice-transcribe";
                var bodyObj = new Json
                {
                    { "audio_b64", Convert.ToBase64String(wavBytes) },
                    { "model", settings.LocalModel }
                };
                if (!string.IsNullOrEmpty(lang)) bodyObj["language"] = lang;
                string payload = serializer.Serialize(bodyObj);
                using (var req = new HttpRequestMessage(HttpMethod.Post, url))
                {
                    req.Headers.Authorization = new AuthenticationHeaderValue("Bearer", bearer);
                    req.Content = new StringContent(payload, Encoding.UTF8, "application/json");
                    using (var resp = await Client.SendAsync(req, cancel).ConfigureAwait(false))
                    {
                        string body = await resp.Content.ReadAsStringAsync().ConfigureAwait(false);
                        return serializer.Deserialize<Json>(body);
                    }
                }
            }
            else
            {
                using (var form = new MultipartFormDataContent())
                using (var fileContent = new ByteArrayContent(wavBytes))
                {
                    fileContent.Headers.ContentType = new MediaTypeHeaderValue("audio/wav");
                    form.Add(fileContent, "file", "speech.wav");
                    form.Add(new StringContent(settings.CloudModel), "model");
                    if (!string.IsNullOrEmpty(lang))
                        form.Add(new StringContent(lang), "language");
                    using (var req = new HttpRequestMessage(HttpMethod.Post, settings.CloudEndpoint))
                    {
                        req.Headers.Authorization = new AuthenticationHeaderValue("Bearer", settings.CloudKey);
                        req.Content = form;
                        using (var resp = await Client.SendAsync(req, cancel).ConfigureAwait(false))
                        {
                            string body = await resp.Content.ReadAsStringAsync().ConfigureAwait(false);
                            if ((int)resp.StatusCode != 200)
                                return new Json { { "ok", false }, { "error", "cloud_failed" } };
                            var parsed = serializer.Deserialize<Json>(body);
                            string text = (parsed != null && parsed.ContainsKey("text")) ? Convert.ToString(parsed["text"]) : "";
                            return new Json { { "ok", true }, { "text", text }, { "offline", false } };
                        }
                    }
                }
            }
        }
    }

    internal sealed class WaveformMeter : FrameworkElement
    {
        private const int BarCount = 12;
        private readonly double[] levels = new double[BarCount];
        private int head;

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
            if (level < 0.05) level = 0.05;
            if (level > 1.0) level = 1.0;
            levels[head] = level;
            head = (head + 1) % BarCount;
            InvalidateVisual();
        }

        internal void Reset()
        {
            for (int i = 0; i < BarCount; i++) levels[i] = 0.08;
            InvalidateVisual();
        }

        protected override void OnRender(DrawingContext dc)
        {
            double w = ActualWidth > 0 ? ActualWidth : Width;
            double h = ActualHeight > 0 ? ActualHeight : Height;
            double gap = 2.0;
            double barW = Math.Max(2.0, (w - gap * (BarCount - 1)) / BarCount);
            var brush = new SolidColorBrush(Color.FromRgb(25, 90, 69));
            brush.Freeze();
            for (int i = 0; i < BarCount; i++)
            {
                double val = levels[(head + i) % BarCount];
                double bh = Math.Max(3.0, val * (h - 4.0));
                double x = i * (barW + gap);
                double y = (h - bh) / 2.0;
                dc.DrawRoundedRectangle(brush, null, new Rect(x, y, barW, bh), 1.5, 1.5);
            }
        }
    }
}
