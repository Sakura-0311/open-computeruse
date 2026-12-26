using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using Microsoft.Win32.SafeHandles;

namespace OpenComputerUseDesktop
{
    internal static partial class LocalAgentConnector
    {
        private static InvalidDataException ProfileMismatch()
        {
            return new InvalidDataException(I18n.T("agent.profile_mismatch"));
        }

        // The config path is never a source of authority. Derive the one valid destination
        // from the selection snapshot and check it again at each filesystem commit.
        private static void VerifyProfilePath(LocalAgentDescriptor desc, string path)
        {
            if (desc.Kind != LocalAgentKind.Antigravity && desc.Profile == null) return;
            if (desc.Kind != LocalAgentKind.Antigravity || !desc.IsProfileBound || desc.IsToml || desc.UsesClaudeCli ||
                desc.ProfileFingerprint != ProfileHash(desc.ProfileHome) || desc.Id != "antigravity-" + desc.ProfileFingerprint ||
                !ProfileComparer.Equals(path, Path.Combine(desc.ProfileHome, AntigravityConfig)) ||
                !ProfileComparer.Equals(desc.ConfigPath, path)) throw ProfileMismatch();
        }

        private sealed class ProfileGuard : IDisposable
        {
            [StructLayout(LayoutKind.Sequential)]
            private struct FileInfoByHandle
            {
                public uint Attributes, CreationLow, CreationHigh, AccessLow, AccessHigh, WriteLow, WriteHigh;
                public uint VolumeSerial, SizeHigh, SizeLow, Links, IndexHigh, IndexLow;
            }

            [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
            private static extern SafeFileHandle CreateFileW(string name, uint access, uint share,
                IntPtr security, uint creation, uint flags, IntPtr template);
            [DllImport("kernel32.dll", SetLastError = true)]
            private static extern bool GetFileInformationByHandle(SafeFileHandle file, out FileInfoByHandle info);
            [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
            private static extern uint GetFinalPathNameByHandleW(SafeFileHandle file, StringBuilder text, uint length, uint flags);

            private readonly List<SafeFileHandle> directories = new List<SafeFileHandle>();
            private readonly LocalAgentDescriptor desc;
            private readonly string path;
            private string pending;

            internal ProfileGuard(LocalAgentDescriptor agent, string target, bool create)
            {
                desc = agent;
                path = target;
                if (desc.Kind != LocalAgentKind.Antigravity && desc.Profile == null) return;
                try
                {
                    VerifyProfilePath(desc, path);
                    // Hold directory handles without FILE_SHARE_DELETE until verification / rollback
                    // finishes. A swapped junction or a renamed parent must never redirect the write.
                    var components = new Stack<string>();
                    for (string p = desc.ProfileHome; p != null && p != Path.GetPathRoot(p); p = Path.GetDirectoryName(p))
                        components.Push(p);
                    while (components.Count > 0) Pin(components.Pop(), false);
                    string gemini = Path.Combine(desc.ProfileHome, ".gemini");
                    foreach (string folder in new[] { gemini, Path.GetDirectoryName(path) })
                    {
                        if (!Directory.Exists(folder))
                        {
                            if (!create) { pending = folder; break; }
                            Directory.CreateDirectory(folder);
                        }
                        Pin(folder, false);
                    }
                    Check();
                }
                catch { Dispose(); throw; }
            }

            private void Pin(string name, bool file)
            {
                // FILE_READ_ATTRIBUTES, OPEN_EXISTING, FILE_FLAG_OPEN_REPARSE_POINT | BACKUP_SEMANTICS
                SafeFileHandle handle = CreateFileW(name, 0x80, 3, IntPtr.Zero, 3, 0x02200000, IntPtr.Zero);
                try
                {
                    FileInfoByHandle info;
                    if (handle.IsInvalid || !GetFileInformationByHandle(handle, out info) ||
                        (info.Attributes & (uint)FileAttributes.ReparsePoint) != 0 ||
                        ((info.Attributes & (uint)FileAttributes.Directory) != 0) == file ||
                        (file && info.Links != 1)) throw ProfileMismatch();
                    var actual = new StringBuilder(32768);
                    uint size = GetFinalPathNameByHandleW(handle, actual, (uint)actual.Capacity, 0);
                    if (size == 0 || size >= actual.Capacity ||
                        !ProfileComparer.Equals(actual.ToString(), @"\\?\" + name)) throw ProfileMismatch();
                    if (!file) { directories.Add(handle); handle = null; }
                }
                finally { if (handle != null) handle.Dispose(); }
            }

            internal void Check()
            {
                VerifyProfilePath(desc, path);
                if (!desc.IsProfileBound) return;
                if (pending != null && Directory.Exists(pending)) throw ProfileMismatch();
                if (File.Exists(path)) Pin(path, true);
                else if (Directory.Exists(path)) throw ProfileMismatch();
            }

            public void Dispose()
            {
                foreach (var handle in directories) handle.Dispose();
                directories.Clear();
            }
        }
    }
}
