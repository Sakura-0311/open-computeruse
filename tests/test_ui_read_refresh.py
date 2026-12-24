"""Synthetic STA Dispatcher benchmark; never starts OCU or reads authorization state."""
from pathlib import Path
import json
import os
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CSC = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
HARNESS = r'''
using System;
using System.Diagnostics;
using System.Threading;
using System.Windows.Threading;
using OpenComputerUseDesktop;
class Fixture {
    static Dispatcher ui;
    static int ticks, loads, running, maxRunning, failures, applied;
    static string value;
    static void Check(bool condition,string reason){if(!condition)throw new Exception(reason);}
    static void PumpUntil(Func<bool> condition,int timeout){
        var watch=Stopwatch.StartNew();
        var frame=new DispatcherFrame();
        var timer=new DispatcherTimer(DispatcherPriority.Background){Interval=TimeSpan.FromMilliseconds(10)};
        timer.Tick+=(s,e)=>{if(condition()||watch.ElapsedMilliseconds>timeout)frame.Continue=false;};
        timer.Start();Dispatcher.PushFrame(frame);timer.Stop();
        Check(condition(),"fixture deadline");
    }
    static string Load(string result,int delay){
        Interlocked.Increment(ref loads);int live=Interlocked.Increment(ref running);
        if(live>maxRunning)maxRunning=live;
        try{Thread.Sleep(delay);return result;}finally{Interlocked.Decrement(ref running);}
    }
    static void Apply(string v){Check(ui.CheckAccess(),"not on dispatcher");applied++;value=v;}
    static void Failed(){Check(ui.CheckAccess(),"not on dispatcher");failures++;}
    [STAThread]
    static int Main(){
        try {
            ui=Dispatcher.CurrentDispatcher;
            var pulse=new DispatcherTimer(DispatcherPriority.Normal){Interval=TimeSpan.FromMilliseconds(20)};
            pulse.Tick+=(s,e)=>ticks++;pulse.Start();
            var gate=new LatestReadRefresh<string>(a=>ui.BeginInvoke(DispatcherPriority.Background,a),TimeSpan.FromSeconds(5));
            var watch=Stopwatch.StartNew();
            gate.Refresh(()=>Load("safe-old",350),Apply,Failed);
            for(int i=0;i<100;i++)gate.Refresh(()=>Load("duplicate",350),Apply,Failed);
            gate.Invalidate();gate.Refresh(()=>Load("full-old",350),Apply,Failed);
            gate.Invalidate();gate.Refresh(()=>Load("safe-new",2000),Apply,Failed);
            for(int i=0;i<100;i++)gate.Refresh(()=>Load("safe-new",2000),Apply,Failed);
            Check(watch.ElapsedMilliseconds<200,"dispatcher request blocked");
            PumpUntil(()=>applied==1,5500);
            Check(value=="safe-new"&&loads==2&&maxRunning==1&&failures==0,"stale/mode-crossing or duplicate read");
            Check(ticks>=35,"dispatcher failed to pulse during 2s read");
            Console.WriteLine("pulse="+ticks+" loads="+loads+" maxRunning="+maxRunning);
            gate.Refresh(()=>{throw new InvalidOperationException("synthetic read error");},Apply,Failed);
            PumpUntil(()=>failures==1,1500);Check(applied==1,"error applied value");
            gate.Refresh(()=> "bad-render", v=>{throw new ArgumentOutOfRangeException();}, Failed);
            PumpUntil(()=>failures==2,1500);Check(applied==1,"render error applied value");
            gate.Refresh(()=>Load("after-close",350),Apply,Failed);
            gate.Invalidate();gate.Refresh(()=>Load("never-start",350),Apply,Failed);
            gate.Dispose();
            PumpUntil(()=>!gate.IsRunning,1800);
            Check(applied==1&&failures==2&&running==0&&loads==3,"close applied stale or started queued load");
            var stale=new LatestReadRefresh<string>(a=>ui.BeginInvoke(DispatcherPriority.Background,a),TimeSpan.FromMilliseconds(100));
            stale.Refresh(()=>Load("expired",350),Apply,Failed);
            PumpUntil(()=>failures==3,1500);stale.Dispose();pulse.Stop();
            Check(applied==1&&running==0&&maxRunning==1,"expired snapshot applied");
            Console.WriteLine("PASS generation, error, close, stale and dispatcher responsiveness");
            return 0;
        } catch(Exception e){Console.Error.WriteLine(e);return 1;}
    }
}
'''


class UiReadRefreshTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt" and CSC.exists(), "Windows WPF dispatcher")
    def test_synthetic_dispatcher_delays_and_generation(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            fixture = folder / "Fixture.cs"
            exe = folder / "Fixture.exe"
            fixture.write_text(HARNESS, encoding="utf-8")
            # WPF Dispatcher uses its normal message pump but no Window/application.
            built = subprocess.run(
                [str(CSC), "/nologo", "/target:exe", "/langversion:5", "/platform:x64",
                 f"/out:{exe}", f"/reference:{CSC.parent / 'WPF/WindowsBase.dll'}",
                 str(ROOT / "desktop/LatestReadRefresh.cs"), str(fixture)],
                capture_output=True, text=True, errors="replace", timeout=30,
            )
            self.assertEqual(built.returncode, 0, built.stdout + built.stderr)
            run = subprocess.run([str(exe)], capture_output=True, text=True, errors="replace", timeout=15)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertIn("PASS generation", run.stdout)
            print(run.stdout.strip())

    @unittest.skipUnless(os.name == "nt" and CSC.exists(), "Windows DPAPI fixture")
    def test_strict_token_read_rejects_missing_inconsistent_and_bad_timestamp(self):
        # Compiles token reader with an isolated AppPaths stub; no actual OCU state.
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            fixture = folder / "TokenFixture.cs"
            exe = folder / "TokenFixture.exe"
            fixture.write_text(r"""
using System;
using System.IO;
using System.Security.Cryptography;
using System.Diagnostics;
using System.Reflection;
using System.Collections.Generic;
using System.Web.Script.Serialization;
using System.Text;
using OpenComputerUseDesktop;
namespace OpenComputerUseDesktop {
    internal static class AppPaths {
        internal static string GetUserDataDir() { return Environment.GetEnvironmentVariable("OCU_TEST_STATE"); }
    }
}
class Fixture {
    static void MustFail() {
        try {
            var snapshot=FullAccessTokenClient.EnsureAndLoadStatus(false);
            if(snapshot.CredentialRecoveryRequired && !snapshot.RemoteEnabled && !snapshot.RemoteAllowed) return;
        }
        catch (Exception) { return; }
        throw new Exception("invalid snapshot accepted");
    }
    static void Child(string action) {
        using (var child = Process.Start(new ProcessStartInfo(Process.GetCurrentProcess().MainModule.FileName, action) { UseShellExecute=false, CreateNoWindow=true })) {
            if (!child.WaitForExit(5000) || child.ExitCode != 0) throw new Exception("isolated child failed: "+action);
        }
    }
    static void Main(string[] args) {
        if (args.Length != 0) {
            if (args[0] == "close") FullAccessTokenClient.SetRemoteSwitchCas(false, 8, false, "ignored", true);
            else if (args[0] == "revoke-local") FullAccessTokenClient.Revoke("local_http");
            else if (args[0] == "export-denied") {
                if (FullAccessTokenClient.GetActiveToken("local_http")!=null || FullAccessTokenClient.GetActiveToken("public_tunnel")!=null)
                    throw new Exception("restarted reader exposed a token");
                if (!FullAccessTokenClient.EnsureAndLoadStatus(false).CredentialRecoveryRequired) throw new Exception("restarted reader lost recovery state");
            }
            else throw new Exception("unknown child action");
            return;
        }
        var dir = AppPaths.GetUserDataDir();
        var secrets = Path.Combine(dir, "full-access-tokens.dpapi");
        var meta = Path.Combine(dir, "full-access-tokens-meta.json");
        var freshStatus=FullAccessTokenClient.EnsureAndLoadStatus(false);
        if (!freshStatus.CredentialsUnissued || freshStatus.CredentialRecoveryRequired || freshStatus.RemoteAllowed ||
            File.Exists(secrets) || File.Exists(meta) || FullAccessTokenClient.GetActiveToken("local_http")!=null)
            throw new Exception("first issue read was mistaken for corruption or issued credentials");
        File.WriteAllBytes(secrets, ProtectedData.Protect(Encoding.UTF8.GetBytes("{\"local_http\":null,\"public_tunnel\":null}"), null, DataProtectionScope.CurrentUser));
        MustFail();
        string history = "\"preview\":\"\",\"created_at\":null,\"rotated_at\":null,\"revoked_at\":null,";
        string prefix = "{\"schema_version\":1,\"remote_enabled\":false,\"auto_close_hours\":8,\"scopes\":{\"local_http\":{" + history;
        string suffix = "},\"public_tunnel\":{" + history + "\"active\":false}}}";
        File.WriteAllText(meta, prefix + "\"active\":true" + suffix); MustFail();
        File.WriteAllText(meta, prefix + "\"active\":false,\"last_used_at\":253402300800" + suffix); MustFail();
        File.WriteAllText(meta, prefix + "\"active\":false" + suffix);
        var snap = FullAccessTokenClient.EnsureAndLoadStatus(false);
        if (snap.RemoteEnabled || snap.LocalHttp.Active || snap.PublicTunnel.Active) throw new Exception("wrong valid snapshot");
        var generation = new String('a', 32);
        var expiry = DateTimeOffset.UtcNow.ToUnixTimeSeconds() + 3600;
        string valid = "{\"schema_version\":1,\"remote_enabled\":true,\"auto_close_hours\":8,\"remote_generation\":\"" + generation + "\",\"remote_auto_close_mode\":\"timed\",\"remote_expires_at\":" + expiry + ",\"scopes\":{\"local_http\":{" + history + "\"active\":false},\"public_tunnel\":{" + history + "\"active\":false}}}";
        foreach (var bad in new [] { valid.Replace("timed", "broken"), valid.Replace(expiry.ToString(), "true"),
            valid.Replace(generation, "invalid"), valid.Replace("\"auto_close_hours\":8", "\"auto_close_hours\":\"8\"") }) {
            File.WriteAllText(meta,bad); MustFail();
            bool ensureRejected=false;
            try { FullAccessTokenClient.EnsureAndLoadStatus(true); }
            catch (InvalidDataException) { ensureRejected=true; }
            if (!ensureRejected || File.ReadAllText(meta)!=bad) throw new Exception("ensure silently repaired invalid storage");
        }
        File.WriteAllText(meta, valid);
        snap = FullAccessTokenClient.EnsureAndLoadStatus(false);
        if (!snap.RemoteAllowed || snap.RemoteGeneration != generation) throw new Exception("valid timed status failed");
        using (var child = Process.Start(new ProcessStartInfo(Process.GetCurrentProcess().MainModule.FileName, "close") { UseShellExecute=false, CreateNoWindow=true })) {
            if (!child.WaitForExit(5000) || child.ExitCode != 0) throw new Exception("child close failed");
        }
        bool conflict = false;
        try { FullAccessTokenClient.SetRemoteSwitchCas(true, 8, false, generation, true); }
        catch (InvalidOperationException) { conflict = true; }
        if (!conflict) throw new Exception("stale enable overwrote cross-process close");
        snap = FullAccessTokenClient.EnsureAndLoadStatus(false);
        if (snap.RemoteAllowed) throw new Exception("remote unexpectedly enabled");
        snap = FullAccessTokenClient.SetRemoteSwitchCas(true, 8, false, snap.RemoteGeneration, false);
        if (!snap.RemoteAllowed) throw new Exception("fresh enable rejected");
        string fresh = Path.Combine(dir, "fresh-close");
        Directory.CreateDirectory(fresh);
        Environment.SetEnvironmentVariable("OCU_TEST_STATE", fresh);
        FullAccessTokenClient.SetRemoteSwitchCas(false, 8, false, null, false);
        var issued = FullAccessTokenClient.EnsureAndLoadStatus(true);
        if (!issued.LocalHttp.Active || !issued.PublicTunnel.Active) throw new Exception("fresh close left a partial pair");
        string freshMeta = Path.Combine(fresh, "full-access-tokens-meta.json");
        var oldMeta = File.ReadAllText(freshMeta);
        var active=FullAccessTokenClient.GetActiveToken("local_http");
        if (String.IsNullOrEmpty(active) || FullAccessTokenClient.GetActiveToken("public_tunnel")==null) throw new Exception("valid pair export rejected");
        var integrityMeta = new JavaScriptSerializer().Deserialize<Dictionary<string,object>>(oldMeta);
        integrityMeta["credential_recovery_required"]=true;
        File.WriteAllText(freshMeta,new JavaScriptSerializer().Serialize(integrityMeta));
        if (FullAccessTokenClient.GetActiveToken("local_http")!=null || FullAccessTokenClient.GetActiveToken("public_tunnel")!=null)
            throw new Exception("durable recovery veto did not block credential export");
        Child("export-denied"); // fresh process must also fail closed
        var issuedFile=Path.Combine(fresh,"full-access-tokens.dpapi");
        var issuedBytes=File.ReadAllBytes(issuedFile);
        // Invalid UTF-8 in an otherwise ignorable extra JSON string must not
        // lead to token export. UTF-8 BOM rejects like Python JSON.
        byte[] invalidMeta=Encoding.UTF8.GetBytes(oldMeta.TrimEnd().Substring(0,oldMeta.TrimEnd().Length-1) + ",\"extra\":\"x\"}");
        for (int i=invalidMeta.Length-1;i>=0;i--) if(invalidMeta[i]==(byte)'x') { invalidMeta[i]=255; break; }
        byte[] bomMeta=new byte[Encoding.UTF8.GetByteCount(oldMeta)+3];
        bomMeta[0]=239; bomMeta[1]=187; bomMeta[2]=191;
        Array.Copy(Encoding.UTF8.GetBytes(oldMeta),0,bomMeta,3,bomMeta.Length-3);
        foreach(var damagedMeta in new [] {invalidMeta,bomMeta}) {
            File.WriteAllBytes(freshMeta,damagedMeta);
            if(FullAccessTokenClient.GetActiveToken("local_http")!=null || !FullAccessTokenClient.EnsureAndLoadStatus(false).CredentialRecoveryRequired)
                throw new Exception("invalid metadata encoding accepted");
        }
        File.WriteAllText(freshMeta,oldMeta);
        byte[] realPlain=ProtectedData.Unprotect(issuedBytes,null,DataProtectionScope.CurrentUser);
        byte[] invalidPlain=Encoding.UTF8.GetBytes(Encoding.UTF8.GetString(realPlain).TrimEnd().Substring(0,Encoding.UTF8.GetString(realPlain).TrimEnd().Length-1) + ",\"extra\":\"x\"}");
        for(int i=invalidPlain.Length-1;i>=0;i--) if(invalidPlain[i]==(byte)'x') {invalidPlain[i]=255;break;}
        var bomPlain=new byte[realPlain.Length+3];bomPlain[0]=239;bomPlain[1]=187;bomPlain[2]=191;
        Array.Copy(realPlain,0,bomPlain,3,realPlain.Length);
        foreach(var damagedPlain in new [] {invalidPlain,bomPlain}) {
            File.WriteAllBytes(issuedFile,ProtectedData.Protect(damagedPlain,null,DataProtectionScope.CurrentUser));
            if(FullAccessTokenClient.GetActiveToken("public_tunnel")!=null || !FullAccessTokenClient.EnsureAndLoadStatus(false).CredentialRecoveryRequired)
                throw new Exception("invalid secret encoding accepted");
        }
        File.WriteAllBytes(issuedFile,issuedBytes);
        File.WriteAllText(freshMeta,oldMeta);
        File.WriteAllBytes(issuedFile,new byte[]{1,2,3});
        if (FullAccessTokenClient.GetActiveToken("local_http")!=null || FullAccessTokenClient.GetActiveToken("public_tunnel")!=null ||
            !FullAccessTokenClient.EnsureAndLoadStatus(false).CredentialRecoveryRequired)
            throw new Exception("corrupt DPAPI pair did not fail closed");
        if (File.ReadAllBytes(issuedFile).Length!=3 || File.ReadAllText(freshMeta)!=oldMeta)
            throw new Exception("read-only damage classification modified state");
        Child("export-denied");
        File.WriteAllBytes(issuedFile,issuedBytes);
        File.WriteAllText(freshMeta,"not valid JSON");
        if (FullAccessTokenClient.GetActiveToken("local_http")!=null || !FullAccessTokenClient.EnsureAndLoadStatus(false).CredentialRecoveryRequired)
            throw new Exception("malformed metadata did not block export");
        File.Delete(freshMeta);
        if (FullAccessTokenClient.GetActiveToken("local_http")!=null || !FullAccessTokenClient.EnsureAndLoadStatus(false).CredentialRecoveryRequired)
            throw new Exception("partial pair did not block export");
        File.WriteAllText(freshMeta,oldMeta);
        double rotatedRequested=(DateTime.UtcNow-new DateTime(1970,1,1,0,0,0,DateTimeKind.Utc)).TotalSeconds;
        var rotated = FullAccessTokenClient.Rotate("local_http");
        var rotatedToken=FullAccessTokenClient.ReadConfirmedRotationToken(rotated,"local_http",rotatedRequested);
        if (String.IsNullOrEmpty(rotatedToken) || rotatedToken==active ||
            FullAccessTokenClient.ReadConfirmedRotationToken(rotated,"public_tunnel",rotatedRequested)!=null ||
            FullAccessTokenClient.ReadConfirmedRotationToken(new FullAccessTokensSnapshot{CredentialRecoveryRequired=true},"local_http",rotatedRequested)!=null)
            throw new Exception("rotation receipt proof failed");
        if(FullAccessTokenClient.ReadConfirmedRotationToken(rotated,"local_http",rotatedRequested+10)!=null)
            throw new Exception("stale rotation receipt accepted");
        if (rotated.LocalHttp.Preview == issued.LocalHttp.Preview) throw new Exception("fixture preview collision; rerun");
        File.WriteAllText(freshMeta,oldMeta);
        MustFail();
        if(FullAccessTokenClient.ReadConfirmedRotationToken(rotated,"local_http",rotatedRequested)!=null)
            throw new Exception("inconsistent current storage accepted rotation receipt");
        if (FullAccessTokenClient.GetActiveToken("local_http")!=null || FullAccessTokenClient.GetActiveToken("public_tunnel")!=null)
            throw new Exception("different mask/history did not block both scopes");
        string race = Path.Combine(dir, "confirmation-race"); Directory.CreateDirectory(race);
        Environment.SetEnvironmentVariable("OCU_TEST_STATE", race);
        FullAccessTokenClient.EnsureAndLoadStatus(true);
        var preConfirm=FullAccessTokenClient.GetActiveToken("local_http");
        if (String.IsNullOrEmpty(preConfirm)) throw new Exception("fixture failed to read pre-confirm token");
        double requested=(DateTime.UtcNow-new DateTime(1970,1,1,0,0,0,DateTimeKind.Utc)).TotalSeconds;
        Child("revoke-local");
        var status=FullAccessTokenClient.EnsureAndLoadStatus(false);
        if(!FullAccessTokenClient.RevocationConfirmed(status,"local_http",requested) ||
            FullAccessTokenClient.RevocationConfirmed(status,"public_tunnel",requested) ||
            FullAccessTokenClient.RevocationConfirmed(null,"local_http",requested) ||
            FullAccessTokenClient.RevocationConfirmed(new FullAccessTokensSnapshot{CredentialRecoveryRequired=true},"local_http",requested))
            throw new Exception("revocation proof incorrect");
        var postConfirm=FullAccessTokenClient.GetActiveToken("local_http");
        if (postConfirm!=null || String.Equals(preConfirm,postConfirm,StringComparison.Ordinal))
            throw new Exception("confirmed stale revoked token would pass UI recheck");
        if (FullAccessTokenClient.GetActiveToken("public_tunnel")==null)
            throw new Exception("valid unrevoked scope incorrectly disabled");
        string revoked = Path.Combine(dir, "revoked-close"); Directory.CreateDirectory(revoked);
        Environment.SetEnvironmentVariable("OCU_TEST_STATE", revoked);
        FullAccessTokenClient.EnsureAndLoadStatus(true);
        FullAccessTokenClient.Revoke("both"); File.Delete(Path.Combine(revoked,"full-access-tokens-meta.json"));
        FullAccessTokenClient.SetRemoteSwitchCas(false,8,false,null,false);
        MustFail();
        bool blocked=false;
        try { FullAccessTokenClient.EnsureAndLoadStatus(true); } catch(InvalidDataException) { blocked=true; }
        if (!blocked || FullAccessTokenClient.GetActiveToken("local_http") != null || FullAccessTokenClient.GetActiveToken("public_tunnel") != null)
            throw new Exception("missing-history close recreated revoked tokens");
        string interrupted = Path.Combine(dir,"interrupted-revoke"); Directory.CreateDirectory(interrupted);
        Environment.SetEnvironmentVariable("OCU_TEST_STATE", interrupted);
        FullAccessTokenClient.SetRemoteSwitchCas(false,8,false,null,false);
        string interruptedMeta=Path.Combine(interrupted,"full-access-tokens-meta.json");
        File.Delete(Path.Combine(interrupted,"full-access-tokens.dpapi"));
        var serializer=new JavaScriptSerializer();
        var damaged=serializer.Deserialize<Dictionary<string,object>>(File.ReadAllText(interruptedMeta));
        var client=typeof(FullAccessTokenClient);
        var flags=BindingFlags.Static|BindingFlags.NonPublic;
        using((FileStream)client.GetMethod("AcquireMetaLock",flags).Invoke(null,null)) {
            client.GetMethod("PreserveRecoveryVeto",flags).Invoke(null,new object[]{damaged,false});
            client.GetMethod("PersistRecoveryVetoBeforeSecretWrite",flags).Invoke(null,new object[]{damaged});
            client.GetMethod("WriteSecretsOffline",flags).Invoke(null,new object[]{new Dictionary<string,string>{{"local_http",null},{"public_tunnel",null}}});
            // Simulate process interruption before final scope metadata write.
        }
        var persisted=serializer.Deserialize<Dictionary<string,object>>(File.ReadAllText(interruptedMeta));
        if (!Equals(persisted["credential_recovery_required"],true) || !Equals(persisted["remote_enabled"],false)) throw new Exception("veto was not persisted before secret repair");
        persisted["remote_enabled"]=true;
        File.WriteAllText(interruptedMeta,serializer.Serialize(persisted));
        persisted.Remove("scopes"); File.WriteAllText(interruptedMeta,serializer.Serialize(persisted));
        var recoveryStatus=FullAccessTokenClient.EnsureAndLoadStatus(false);
        if (!recoveryStatus.CredentialRecoveryRequired || recoveryStatus.RemoteEnabled || recoveryStatus.RemoteAllowed) throw new Exception("recovery status displayed enabled");
        var fractional=serializer.Deserialize<Dictionary<string,object>>(valid);
        fractional["remote_expires_at"]=1000.25;
        var parseApi=client.GetMethod("ParseSnapshotFromApi",flags);
        var api=serializer.Deserialize<Dictionary<string,object>>(valid);
        api["remote_enabled"]=false; api["remote_allowed"]=false; api["remote_expires_at"]=null;
        var apiScopes=(Dictionary<string,object>)api["scopes"];
        foreach (var name in new[]{"local_http","public_tunnel"}) {
            var entry=(Dictionary<string,object>)apiScopes[name];
            entry["last_used_at"]=null;entry["last_source"]="";entry["last_tool"]="";
        }
        if(parseApi.Invoke(null,new object[]{serializer.Serialize(api)})==null) throw new Exception("valid API snapshot rejected");
        var local=(Dictionary<string,object>)apiScopes["local_http"];
        local["preview"]="garbage";
        if(parseApi.Invoke(null,new object[]{serializer.Serialize(api)})!=null) throw new Exception("invalid API preview accepted");
        local["preview"]="";local["revoked_at"]="bad";
        if(parseApi.Invoke(null,new object[]{serializer.Serialize(api)})!=null) throw new Exception("invalid API history accepted");
        local["revoked_at"]=null;
        api["credential_recovery_required"]=true;
        var masked=(FullAccessTokensSnapshot)parseApi.Invoke(null,new object[]{serializer.Serialize(api)});
        if(!masked.CredentialRecoveryRequired || FullAccessTokenClient.RevocationConfirmed(masked,"local_http",0)) throw new Exception("recovery API falsely confirmed");
        var parse=client.GetMethod("ParseSnapshot",flags);
        var before=(FullAccessTokensSnapshot)parse.Invoke(null,new object[]{fractional,null,(double?)1000.125});
        var after=(FullAccessTokensSnapshot)parse.Invoke(null,new object[]{fractional,null,(double?)1000.75});
        if (!before.RemoteAllowed || after.RemoteAllowed || after.RemoteEnabled) throw new Exception("fractional expiry was truncated");
        MustFail(); blocked=false;
        try { FullAccessTokenClient.EnsureAndLoadStatus(true); } catch(InvalidDataException) { blocked=true; }
        if (!blocked) throw new Exception("interrupted revoke reissued credentials");
        Console.WriteLine("PASS strict synthetic token snapshots and offline cross-process CAS");
    }
}
""", encoding="utf-8")
            built = subprocess.run([str(CSC), "/nologo", "/target:exe", "/langversion:5",
                "/reference:System.Security.dll", "/reference:System.Web.Extensions.dll",
                f"/out:{exe}", str(ROOT / "desktop/FullAccessTokenClient.cs"), str(fixture)],
                capture_output=True, text=True, errors="replace", timeout=30)
            self.assertEqual(built.returncode, 0, built.stdout + built.stderr)
            run = subprocess.run([str(exe)], env=dict(os.environ, OCU_TEST_STATE=directory, GEMINI_MCP_HUB_RUNTIME_PATH=str(folder / "fixture-no-hub.json")),
                capture_output=True, text=True, errors="replace", timeout=10)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertIn("PASS strict synthetic token snapshots", run.stdout)

    @unittest.skipUnless(os.name == "nt" and CSC.exists(), "Windows C# compiler")
    def test_strict_number_decimal_json_roundtrip_preserves_exact_double(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            fixture = folder / "StrictNumberFixture.cs"
            exe = folder / "StrictNumberFixture.exe"
            fixture.write_text(r'''
using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using System.Web.Script.Serialization;
using OpenComputerUseDesktop;
namespace OpenComputerUseDesktop {
    internal static class AppPaths {
        internal static string GetUserDataDir() { return Environment.GetEnvironmentVariable("OCU_TEST_STATE"); }
    }
}
class Fixture {
    static void MustReject(MethodInfo mi, object value, string label) {
        try { mi.Invoke(null, new object[] { value }); }
        catch (TargetInvocationException ex) {
            if (ex.InnerException is InvalidDataException) return;
            throw new Exception("wrong rejection exception for " + label + ": " + ex.InnerException.GetType().FullName);
        }
        throw new Exception("accepted non-finite or disallowed value: " + label);
    }
    [STAThread]
    static int Main() {
        try {
            var mi = typeof(FullAccessTokenClient).GetMethod("StrictNumber", BindingFlags.Static | BindingFlags.NonPublic);
            if (mi == null) throw new Exception("StrictNumber missing");
            var ser = new JavaScriptSerializer();
            var rng = new Random(20261224);
            bool sawDecimal = false;
            int checkedCount = 0;
            for (int i = 0; i < 4000; i++) {
                double baseVal = 1798000000.0 + rng.Next(0, 1000000) * 0.001 + rng.NextDouble() * 0.0009;
                long bits = BitConverter.DoubleToInt64Bits(baseVal) + (i % 5) - 2;
                double original = BitConverter.Int64BitsToDouble(bits);
                string json = ser.Serialize(new Dictionary<string, object> { { "rotated_at", original } });
                var dict = ser.DeserializeObject(json) as Dictionary<string, object>;
                object raw = dict["rotated_at"];
                if (raw is decimal) sawDecimal = true;
                double actual = (double)mi.Invoke(null, new object[] { raw });
                if (BitConverter.DoubleToInt64Bits(actual) != BitConverter.DoubleToInt64Bits(original)) {
                    throw new Exception("roundtrip mismatch at " + i + ": expected " + original.ToString("R") + " got " + actual.ToString("R") + " rawType=" + raw.GetType().Name);
                }
                checkedCount++;
            }
            if (!sawDecimal) throw new Exception("JavaScriptSerializer did not produce Decimal as expected");
            if (Math.Abs((double)mi.Invoke(null, new object[] { 3 }) - 3.0) > 0) throw new Exception("int failed");
            if (Math.Abs((double)mi.Invoke(null, new object[] { 4L }) - 4.0) > 0) throw new Exception("long failed");
            if (Math.Abs((double)mi.Invoke(null, new object[] { 2.5f }) - 2.5) > 0) throw new Exception("float failed");
            MustReject(mi, "1798097241.5", "string");
            MustReject(mi, true, "bool");
            MustReject(mi, null, "null");
            MustReject(mi, double.NaN, "NaN");
            MustReject(mi, double.PositiveInfinity, "Infinity");
            MustReject(mi, double.NegativeInfinity, "-Infinity");
            Console.WriteLine("PASS StrictNumber " + checkedCount + " exact decimal roundtrips + strict guards");
            return 0;
        } catch (Exception ex) { Console.Error.WriteLine(ex); return 1; }
    }
}
''', encoding="utf-8")
            built = subprocess.run([str(CSC), "/nologo", "/target:exe", "/langversion:5",
                "/reference:System.Security.dll", "/reference:System.Web.Extensions.dll",
                f"/out:{exe}", str(ROOT / "desktop/FullAccessTokenClient.cs"), str(fixture)],
                capture_output=True, text=True, errors="replace", timeout=30)
            self.assertEqual(built.returncode, 0, built.stdout + built.stderr)
            run = subprocess.run([str(exe)], env=dict(os.environ, OCU_TEST_STATE=str(folder), GEMINI_MCP_HUB_RUNTIME_PATH=str(folder / "fixture-no-hub.json")),
                capture_output=True, text=True, errors="replace", timeout=30)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertIn("PASS StrictNumber 4000 exact decimal roundtrips", run.stdout)

    def test_credential_export_and_exit_ui_fail_closed_wiring(self):
        app = (ROOT / "desktop/DesktopApp.cs").read_text(encoding="utf-8")
        client = (ROOT / "desktop/FullAccessTokenClient.cs").read_text(encoding="utf-8")
        read = client.split("internal static string GetActiveToken", 1)[1].split("private static void PreserveRecoveryVeto", 1)[0]
        self.assertIn("ReadMetaOffline(strict: true)", read)
        self.assertIn("ReadSecretsOffline(strict: true)", read)
        self.assertLess(read.index("ValidateReadSnapshot(meta, secrets)"), read.index("return secrets[scope]"))
        self.assertIn("catch (Exception) { return null; }", read)
        unknown = app.split("private void RenderUnknownTokens(bool allowRevoke = true)", 1)[1].split("private void ApplyTokensSnapshot", 1)[0]
        self.assertIn("SetTokenActionButtons(false, false, false, false, allowRevoke)", unknown)
        self.assertIn("localTokenCopyButton.IsEnabled = known && localActive", unknown)
        self.assertIn("localTokenRotateButton.IsEnabled = tunnelTokenRotateButton.IsEnabled = known && allowRotate", unknown)
        toggle = app.split("private void HandleAgentToggle", 1)[1].split("private async void HandleAgentTestConnection", 1)[0]
        self.assertNotIn("EnsureAndLoadStatus", toggle)
        self.assertIn("ReadAgentHttpToken(true)", toggle)
        self.assertLess(toggle.index("ReadAgentHttpToken(false)"), toggle.index("LocalAgentConnector.EnableAgent"))
        helper = app.split("private string ReadAgentHttpToken", 1)[1].split("private void CopyDoubaoConnection", 1)[0]
        self.assertIn("catch (Exception)", helper)
        self.assertIn("snapshot.CredentialRecoveryRequired", helper)
        close = app.split("if (retired) window.Dispatcher.BeginInvoke", 1)[1].split("var safeIdle", 1)[0]
        self.assertIn("explicitExitRequested = false;", close)
        self.assertIn("closeApproved = false;", close)
        self.assertLess(close.index("closeApproved = false;"), close.index("MessageBox.Show"))

    def test_display_only_wiring_and_locales(self):
        app = (ROOT / "desktop/DesktopApp.cs").read_text(encoding="utf-8-sig")
        ego = (ROOT / "desktop/EgoBackendSettings.cs").read_text(encoding="utf-8-sig")
        self.assertIn("tokenStatusRefresh.Refresh(() => FullAccessTokenClient.EnsureAndLoadStatus(false)", app)
        self.assertIn("FullAccessTokenClient.EnsureAndLoadStatus(true)", app)
        self.assertIn("if (tokenStatusRefresh != null) tokenStatusRefresh.Dispose()", app)
        self.assertIn("if (!TokenStatusFresh() && !explicitClose)", app)
        self.assertIn("remoteAccessSwitchToggle.IsEnabled = false", app)
        self.assertIn("egoStatusRefresh.Refresh(() =>", ego)
        self.assertIn("EgoBackendPreference.SaveWithGuard(path, enable, confirmed, preferenceGeneration", ego)
        self.assertIn("EgoBackendPreference.DetectRuntime() != \"available\"", ego)
        for locale in (ROOT / "desktop/locales").glob("*.json"):
            data = json.loads(locale.read_text(encoding="utf-8-sig"))
            self.assertTrue(data["tokens.status_unknown"])
            self.assertTrue(data["ego.status_unknown"])
            self.assertTrue(data["settings.reconfirm"])
            self.assertTrue(data["ego.exit_disable_failed"])
            self.assertTrue(data["tokens.storage_recovery_required"])
            self.assertTrue(data["tokens.storage_unissued"])
            self.assertTrue(data["tokens.revoke_unconfirmed"])


if __name__ == "__main__":
    unittest.main()
