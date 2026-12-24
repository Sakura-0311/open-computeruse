"""Tests for local offline Whisper wrapper, WAV decoding, and VoiceSettings validation."""

from __future__ import annotations

from io import BytesIO
import os
from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import types
import unittest
from unittest.mock import MagicMock, patch
import wave

import base64
from open_computeruse.voice_stt import (
    LocalWhisperEngine,
    decode_audio_request,
    wav_bytes_to_float32_16k,
    whisper_language_from_locale,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
CSC_PATH = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"


def _make_wav(frames: int = 1600, rate: int = 16000, channels: int = 1) -> bytes:
    buf = BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(struct.pack("<" + "h" * (frames * channels), *([0] * (frames * channels))))
    return buf.getvalue()


def _fixture_model(path: Path, *, missing=()):
    path.mkdir(parents=True, exist_ok=True)
    files = {
        "model.bin": b"0" * 1_100_000,
        "config.json": b'{"lang_ids":[1],"suppress_ids":[],"suppress_ids_begin":[]}',
        "tokenizer.json": b'{"model":{"type":"BPE","vocab":{"fixture":0}}}',
        "vocabulary.txt": b"fixture\n",
    }
    for name, payload in files.items():
        if name not in missing:
            (path / name).write_bytes(payload)


VOICE_CS_HARNESS = r"""
using System;
using System.Net;
using System.Net.Http;
using System.Threading;
using System.Threading.Tasks;
using OpenComputerUseDesktop;

namespace OpenComputerUseDesktop {
    internal static class AppPaths {
        public static string GetUserDataDir() { return Environment.CurrentDirectory; }
    }
    internal sealed class PlannerSettings {
        internal static bool IsLoopback(Uri uri){return uri.Host=="localhost"||uri.Host=="127.0.0.1";}
        public int Provider; public string Endpoint,Key,PlannerId,ResolvedSource,DshGeneration,DshProvider,DshModel,DshEffort,DshIdentity,DshConsentId;
        internal bool IsDsh {get{return Provider==7;}}
        internal bool IsAgent { get { return Provider==5; } }
        internal bool IsAcp { get { return Provider==8; } }
        internal bool Valid(){return true;}
        internal static PlannerSettings ResolveEffective(out string error){error="disconnected";return null;}
    }
    internal sealed class PlannerConnectionException:Exception {internal PlannerConnectionException(string key){ErrorKey=key;}internal string ErrorKey {get;private set;}}
    internal static class DshHostClient {internal static bool IsAllowed(PlannerSettings p){return false;}internal static Task ProbeAsr(PlannerSettings p,CancellationToken c){throw new InvalidOperationException("This fixture never invokes DSH");}internal static Task<string> Transcribe(PlannerSettings p,byte[] b,Func<bool> f,CancellationToken c){throw new InvalidOperationException("This fixture never invokes DSH");}}
    internal static class DesktopView {
        public static bool SyntheticHub;
        public static bool TryReadHubEndpoint(out int port, out string bearer) {
            port = 12345; bearer = "synthetic"; return SyntheticHub;
        }
    }
}

class Harness {
    sealed class FakeTransport:HttpMessageHandler {
      public int Count; public string Url,Body,Auth;
      protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage req,CancellationToken ct){
        Count++;Url=req.RequestUri.AbsoluteUri;Auth=req.Headers.Authorization.Parameter;
        Body=await req.Content.ReadAsStringAsync();
        return new HttpResponseMessage(HttpStatusCode.OK){Content=new StringContent("{\"text\":\"synthetic transcript\"}")};
      }
    }
    sealed class FakeWave : WaveRecorder.IWaveInApi {
        readonly object sync=new object(); readonly System.Collections.Generic.Queue<IntPtr> pending=new System.Collections.Generic.Queue<IntPtr>();
        AutoResetEvent signal; public int Adds,Prepared,Unprepared,Closed,ResetCount;public int FailPrepareAt,FailAddAt;public bool FailStart,FailStop,FailReset,FailUnprepare,FailClose;
        public short Tail;
        public int Open(out IntPtr dev,ref WaveRecorder.WAVEFORMATEX fmt,AutoResetEvent e){dev=new IntPtr(123);signal=e;return 0;}
        public int Prepare(IntPtr d,IntPtr h,int n){Prepared++;return Prepared==FailPrepareAt?1:0;}
        public int Add(IntPtr d,IntPtr h,int n){lock(sync){Adds++;if(Adds==FailAddAt)return 1;pending.Enqueue(h);return 0;}}
        public int Start(IntPtr d){return FailStart?1:0;}
        public int Stop(IntPtr d){return FailStop?1:0;}
        void Fill(IntPtr ptr,short sample,bool audio){var hdr=(WaveRecorder.WAVEHDR)System.Runtime.InteropServices.Marshal.PtrToStructure(ptr,typeof(WaveRecorder.WAVEHDR));hdr.dwFlags|=1;hdr.dwBytesRecorded=audio?2u:0u;if(audio)System.Runtime.InteropServices.Marshal.WriteInt16(hdr.lpData,sample);System.Runtime.InteropServices.Marshal.StructureToPtr(hdr,ptr,false);}
        public void Complete(short sample){lock(sync){if(pending.Count==0)throw new Exception("no fake pending header");Fill(pending.Dequeue(),sample,true);signal.Set();}}
        public int Reset(IntPtr d){lock(sync){ResetCount++;if(FailReset)return 1;bool first=true;while(pending.Count>0){Fill(pending.Dequeue(),Tail,first&&Tail!=0);first=false;}Tail=0;signal.Set();return 0;}}
        public int Unprepare(IntPtr d,IntPtr h,int n){lock(sync){Unprepared++;return FailUnprepare||pending.Contains(h)?33:0;}}
        public int Close(IntPtr d){if(FailClose)return 33;Closed++;return 0;}
        public void WaitAdds(int count){if(!SpinWait.SpinUntil(()=>{lock(sync)return Adds>=count;},2000))throw new Exception("fake capture worker stalled");}
    }
    static void TestWaveLifecycle(){
        var driver=new FakeWave();using(var recorder=new WaveRecorder(driver)){
            Check(recorder.Start(),"fake open starts");driver.Complete(1);driver.Complete(2);driver.WaitAdds(6);driver.Complete(3);driver.Complete(4);driver.Tail=5;
            byte[] final=recorder.StopAndBuildWav();Check(!recorder.CaptureFailed&&final.Length==54,"reset returns final partial buffer");
            for(int i=0;i<5;i++)Check(BitConverter.ToInt16(final,44+i*2)==i+1,"FIFO samples and tail exactly once");Check(driver.Closed==1&&driver.Unprepared==4,"all prepared buffers returned before close");
        }
        foreach(var stage in new[]{"prepare","queue","start"}){
            driver=new FakeWave{FailPrepareAt=stage=="prepare"?2:0,FailAddAt=stage=="queue"?2:0,FailStart=stage=="start"};using(var r=new WaveRecorder(driver)){Check(!r.Start()&&r.CaptureFailed,"startup failure "+stage);Check(driver.Closed==1&&!r.IsRecording,"startup cleanup "+stage);}
        }
        driver=new FakeWave{FailAddAt=5};using(var r=new WaveRecorder(driver)){Check(r.Start(),"requeue test start");driver.Complete(7);Check(SpinWait.SpinUntil(()=>r.CaptureFailed,2000),"requeue error detected");Check(r.StopAndBuildWav().Length==0,"requeue failure never returns partial audio");}
        driver=new FakeWave{FailStop=true};using(var r=new WaveRecorder(driver)){Check(r.Start(),"stop failure test start");driver.Complete(7);Check(r.StopAndBuildWav().Length==0&&r.CaptureFailed,"waveInStop error rejects partial audio");Check(driver.Closed==1,"stop error reset and close safely");}
        driver=new FakeWave{FailReset=true};using(var r=new WaveRecorder(driver)){Check(r.Start(),"reset failure test start");Check(r.StopAndBuildWav().Length==0&&r.CaptureFailed&&driver.Closed==0,"failed reset retains driver-owned buffers and handle");driver.FailReset=false;Check(r.Start(),"successful retry cleans failed reset before opening");Check(driver.Closed==1,"old driver closed on recovery");}
        driver=new FakeWave{FailUnprepare=true};using(var r=new WaveRecorder(driver)){Check(r.Start(),"unprepare failure test start");Check(r.StopAndBuildWav().Length==0&&r.CaptureFailed&&driver.Closed==0,"failed unprepare retains driver-owned buffers");driver.FailUnprepare=false;Check(r.Start()&&driver.Closed==1,"unprepare retry closes before reopening");}
        driver=new FakeWave{FailClose=true};using(var r=new WaveRecorder(driver)){Check(r.Start(),"close failure test start");Check(r.StopAndBuildWav().Length==0&&r.CaptureFailed&&driver.Closed==0,"close error rejects capture");driver.FailClose=false;Check(r.Start()&&driver.Closed==1,"close retry before reopening");}
        Console.WriteLine("PASS WinMM synthetic FIFO/tail/failure lifecycle");
    }
    static void Check(bool cond, string msg) {
        if (!cond) throw new Exception("FAIL: " + msg);
    }
    static int Main() {
        TestWaveLifecycle();
        var s = new VoiceSettings();
        Check(!s.Valid(), "Unconfigured voice settings must be invalid");

        s.Configured = true;
        s.Route = 1;
        s.LocalModel = "tiny";
        Check(s.Valid(), "Local Whisper tiny without API key must be valid");

        s.Route = 2;
        s.CloudEndpoint = "http://example.com/v1/audio/transcriptions";
        s.CloudKey = "sk-test";
        Check(!s.Valid(), "Non-loopback HTTP cloud STT must be rejected");

        s.CloudEndpoint = "https://api.openai.com/v1/audio/transcriptions";
        Check(s.Valid(), "HTTPS cloud STT with key must be valid");

        byte[] wav = WaveRecorder.WrapPcmAsWav(new byte[3200], 16000, 1, 16);
        Check(wav.Length == 3244 && wav[0] == (byte)'R' && wav[1] == (byte)'I', "WAV header invalid");

        // Verified provider routing and explicit consent, with a synthetic request handler only.
        string err;
        var planned=new VoiceSettings{Configured=true,Route=3};
        var ds=new PlannerSettings{Provider=2,Endpoint="https://api.deepseek.com/v1/chat/completions",Key="synthetic-ds",PlannerId="id1",ResolvedSource="default"};
        var offer=VoiceRoutePlan.Candidate(planned,ds,out err);
        Check(offer!=null&&offer.Endpoint=="https://api.deepseek.com/v1/tools/asr","official DeepSeek only");
        Check(VoiceRoutePlan.Resolve(planned,ds,out err)==null&&err=="voice_consent","unapproved blocked");
        var fake=new FakeTransport();var http=new HttpClient(fake);
        var denied=VoiceTranscriber.Transcribe(offer,wav,CancellationToken.None,"zh",http).Result;
        Check(!(bool)denied["ok"]&&fake.Count==0,"candidate cannot upload");
        planned.AudioConsent=offer.Fingerprint;
        var approved=VoiceRoutePlan.Resolve(planned,ds,out err);
        var result=VoiceTranscriber.Transcribe(approved,wav,CancellationToken.None,"zh",http).Result;
        Check((bool)result["ok"]&&fake.Count==1&&fake.Url=="https://api.deepseek.com/v1/tools/asr","DeepSeek synthetic transcript and exact endpoint");
        Check(fake.Auth=="synthetic-ds"&&fake.Body.Contains("speech.wav")&&!fake.Body.Contains("name=model")&&!fake.Body.Contains("name=language")&&!fake.Body.Contains("name=\"model\"")&&!fake.Body.Contains("name=\"language\""),"file only no model/language");
        ds.PlannerId="id2";Check(VoiceRoutePlan.Resolve(planned,ds,out err)==null,"provider identity change revokes consent");
        ds.Endpoint="https://api.deepseek.com.evil.invalid/v1/chat/completions";Check(VoiceRoutePlan.Candidate(planned,ds,out err)==null,"spoofed host denied");
        ds.Provider=5;Check(VoiceRoutePlan.Candidate(planned,ds,out err)==null,"Agent text-only no secret reuse");
        ds.Provider=8;ds.Endpoint="https://api.deepseek.com/v1/chat/completions";Check(VoiceRoutePlan.Candidate(planned,ds,out err)==null,"ACP text-only no secret reuse");
        var oa=new PlannerSettings{Provider=1,Endpoint="https://api.openai.com/v1/chat/completions",Key="synthetic-oa",PlannerId="id3",ResolvedSource="default"};
        offer=VoiceRoutePlan.Candidate(planned,oa,out err);
        Check(offer!=null&&offer.Model=="gpt-transcribe","current documented OpenAI ASR model");
        planned.AudioConsent=offer.Fingerprint;approved=VoiceRoutePlan.Resolve(planned,oa,out err);
        result=VoiceTranscriber.Transcribe(approved,wav,CancellationToken.None,"en",http).Result;
        Check((bool)result["ok"]&&fake.Count==2&&fake.Url=="https://api.openai.com/v1/audio/transcriptions"&&fake.Body.Contains("gpt-transcribe"),"OpenAI synthetic request");
        var stopped=new CancellationTokenSource();stopped.Cancel();
        try{VoiceTranscriber.Transcribe(approved,wav,stopped.Token,"en",http).GetAwaiter().GetResult();throw new Exception("not cancelled");}catch(OperationCanceledException){}
        Check(fake.Count==2,"cancelled route made no request");
        s.AudioConsent="";Check(VoiceRoutePlan.Resolve(s,out err)==null,"legacy separate cloud requires renewed consent");
        var manual=VoiceRoutePlan.CurrentCandidate(s,out err);s.AudioConsent=manual.Fingerprint;
        Check(VoiceRoutePlan.Resolve(s,out err)!=null,"manual explicit consent");
        s.CloudEndpoint="https://elsewhere.invalid/v1/audio/transcriptions";Check(VoiceRoutePlan.Resolve(s,out err)==null,"manual endpoint changed revoked");
        var local=new VoiceSettings{Configured=true,Route=1,LocalModel="tiny"};Check(VoiceRoutePlan.Resolve(local,out err)!=null,"offline optional and no cloud consent");
        var proposed=new VoiceSettings{Configured=true,Route=3,AudioConsent=approved.Fingerprint};
        VoiceSettings active;
        Check(!VoiceSettings.TryPersistRuntime(proposed,v=>{throw new System.IO.IOException("fixture");},out active),"persistence failure reported");
        Check(!active.Configured&&!active.HotkeyEnabled&&String.IsNullOrEmpty(active.AudioConsent),"old in-memory consent and hotkey revoked");
        Check(VoiceSettings.RuntimeBlocked&&VoiceRoutePlan.Resolve(planned,oa,out err)==null,"process latch blocks reloaded old authorized route");
        var blocked=VoiceTranscriber.Transcribe(approved,wav,CancellationToken.None,"en",http).Result;
        Check(!(bool)blocked["ok"]&&fake.Count==2,"old in-flight plan blocked before request");
        Check(VoiceSettings.TryPersistRuntime(proposed,v=>{},out active)&&!VoiceSettings.RuntimeBlocked,"successful explicit save releases process latch");
        var voiceCancelled=new CancellationTokenSource();
        var delayedAsr=new TaskCompletionSource<string>();
        bool taskRunning=true, routeUnchanged=true;
        int currentEpoch=14;
        int editRevision=20;
        var originalTask=new object();
        var otherTask=new object();
        var midTaskIntent=new VoiceCaptureIntent(taskRunning,editRevision,false,originalTask);
        Check(VoiceCaptureIntent.IsSameQuestionTask(midTaskIntent.QuestionTask, originalTask), "question survives same task step/resume");
        Check(!VoiceCaptureIntent.IsSameQuestionTask(midTaskIntent.QuestionTask, null), "ended task cannot receive a question");
        Check(!VoiceCaptureIntent.IsSameQuestionTask(midTaskIntent.QuestionTask, otherTask), "new task cannot receive old question");
        Func<Task<VoiceTranscriptTarget>> publish=async delegate {
            await delayedAsr.Task;
            return VoiceCaptureIntent.CanPublish(voiceCancelled.IsCancellationRequested, 14, currentEpoch, 2, 2, false, true, routeUnchanged)
                && !midTaskIntent.ProtectsDraft(editRevision,false)
                ? midTaskIntent.Target(taskRunning) : VoiceTranscriptTarget.Discard;
        };
        var pendingReply=publish();
        Check(!pendingReply.IsCompleted,"ASR still pending during task");
        taskRunning=false;
        delayedAsr.SetResult("What were you doing?");
        Check(pendingReply.GetAwaiter().GetResult()==VoiceTranscriptTarget.QuestionDraft,"completed task still produces question draft");
        editRevision++;
        Check(publish().GetAwaiter().GetResult()==VoiceTranscriptTarget.Discard,"editing mid-task preserves manual draft");
        editRevision--;
        var idleIntent=new VoiceCaptureIntent(false,editRevision,false);
        Check(!idleIntent.ProtectsDraft(editRevision,false),"an untouched empty field accepts the transcript");
        Check(idleIntent.ProtectsDraft(editRevision+1,false),"typing while capture is pending protects the new draft");
        Check(idleIntent.ProtectsDraft(editRevision+2,false),"editing back to the same text still protects the draft");
        Check(idleIntent.ProtectsDraft(editRevision,true),"an existing question draft stays a question");
        var withDraft=new VoiceCaptureIntent(false,editRevision,true);
        Check(withDraft.ProtectsDraft(editRevision,false),"idle capture preserves an existing unsent draft");
        var withQuestion=new VoiceCaptureIntent(true,editRevision,true);
        Check(withQuestion.ProtectsDraft(editRevision,true),"task capture preserves an existing unsent question");
        Check(idleIntent.Target(false)==VoiceTranscriptTarget.GoalDraft,"idle voice remains normal goal draft");
        Check(idleIntent.Target(true)==VoiceTranscriptTarget.Discard,"idle draft cannot enter a newly active task");
        routeUnchanged=false;
        Check(publish().GetAwaiter().GetResult()==VoiceTranscriptTarget.Discard,"changed ASR route drops draft");
        routeUnchanged=true;
        currentEpoch++;
        Check(publish().GetAwaiter().GetResult()==VoiceTranscriptTarget.Discard,"replaced voice operation drops draft");
        currentEpoch--;
        voiceCancelled.Cancel();
        Check(publish().GetAwaiter().GetResult()==VoiceTranscriptTarget.Discard,"cancelled voice operation drops draft");
        voiceCancelled.Dispose();
        var press=new VoicePressGate();
        Check(press.Begin()&&press.Cancel()&&!press.Release(),"lost capture cannot become upload");
        Check(press.Begin()&&press.Release()&&!press.Cancel()&&!press.Release(),"explicit release permits once only");
        DesktopView.SyntheticHub=true;
        var localPlan=VoiceRoutePlan.Candidate(new VoiceSettings{Configured=true,Route=1,LocalModel="tiny"},null,out err);
        byte[] maxWav=WaveRecorder.WrapPcmAsWav(new byte[16000*2*120],16000,1,16);
        int before=fake.Count;
        VoiceTranscriber.Transcribe(localPlan,maxWav,CancellationToken.None,"en",http).GetAwaiter().GetResult();
        Check(fake.Count==before+1&&fake.Body.Length>4194304,"120s local voice serialized");
        byte[] oversized=WaveRecorder.WrapPcmAsWav(new byte[16000*2*120+2],16000,1,16);
        var tooLong=VoiceTranscriber.Transcribe(localPlan,oversized,CancellationToken.None,"en",http).GetAwaiter().GetResult();
        Check((string)tooLong["error"]=="audio_too_long"&&fake.Count==before+1,"overlength audio rejected");
        http.Dispose();
        Check(VoiceTranscriber.ResolveLanguage(new VoiceSettings{Configured=true,Route=4,LanguageMode="de-DE"},"de-DE")==null,"DSH explicit language selects disclosed auto only");
        // UI locale -> Whisper language mapping (never hardcoded to zh)
        Check(VoiceTranscriber.WhisperLanguageFromLocale("zh-CN") == "zh", "zh-CN");
        Check(VoiceTranscriber.WhisperLanguageFromLocale("zh-TW") == "zh", "zh-TW");
        Check(VoiceTranscriber.WhisperLanguageFromLocale("en-US") == "en", "en-US");
        Check(VoiceTranscriber.WhisperLanguageFromLocale("ja-JP") == "ja", "ja-JP");
        Check(VoiceTranscriber.WhisperLanguageFromLocale("ko-KR") == "ko", "ko-KR");
        Check(VoiceTranscriber.WhisperLanguageFromLocale("fr-FR") == "fr", "fr-FR");
        Check(VoiceTranscriber.WhisperLanguageFromLocale("de-DE") == "de", "de-DE");
        Check(VoiceTranscriber.WhisperLanguageFromLocale("it-IT") == "it", "it-IT");
        Check(VoiceTranscriber.WhisperLanguageFromLocale("ru-RU") == "ru", "ru-RU");
        Check(VoiceTranscriber.WhisperLanguageFromLocale("es-ES") == "es", "es-ES");
        Check(VoiceTranscriber.WhisperLanguageFromLocale("") == null, "empty -> auto");
        Check(VoiceTranscriber.WhisperLanguageFromLocale("unknown-XX") == null, "unknown -> auto");

        Console.WriteLine("OK");
        return 0;
    }
}
"""


class VoiceSttTests(unittest.TestCase):
    def test_nine_languages_consent_and_actual_voice_entry_contract(self):
        import json
        keys={"bar."+k for k in ("voice_route_provider","voice_provider_unsupported","voice_provider_disclosure",
            "voice_consent_button","voice_consent_prompt","voice_consent_ready","voice_consent_missing","voice_audio_too_long","voice_route_changed",
            "voice_save_not_revoked","voice_capture_cancelled","voice_submit_question","voice_question_ready","voice_draft_preserved")}
        locales=list((REPO_ROOT/"desktop/locales").glob("*.json"))
        self.assertEqual(len(locales),9)
        for path in locales:
            self.assertTrue(keys <= json.loads(path.read_text(encoding="utf8")).keys(),path.name)
        page=(REPO_ROOT/"desktop/SidekickPage.cs").read_text(encoding="utf8")
        bar=(REPO_ROOT/"desktop/TextBar.cs").read_text(encoding="utf8")
        self.assertIn("MessageBoxResult.No",page)
        self.assertIn("VoiceRoutePlan.Same(route,current)",bar)
        self.assertIn("VoiceTranscriber.Transcribe(route, wav, operation.Token",bar)
        self.assertIn("voiceRouteWatch.Start()",bar)
        self.assertIn("CancelVoiceCapture();",bar)
        self.assertIn("VoiceSettings.SuspendRuntime()",bar)
        self.assertIn("VoiceSettings.SuspendRuntime()",page)
        self.assertIn('ShowFeedback(I18n.T("bar.voice_save_not_revoked"),true)',page)
        self.assertIn("voicePress.Release()",bar)
        self.assertIn("voicePress.Cancel()",bar)
        # Involuntary capture loss must never call the transcription transport.
        lost=bar.split("button.LostMouseCapture+=delegate",1)[1].split("};",1)[0]
        self.assertIn("CancelVoiceCapture()",lost)
        self.assertNotIn("StopVoiceCaptureAndTranscribe",lost)
        recognized=bar.split("private async void StopVoiceCaptureAndTranscribe()",1)[1].split("private static string VoiceFailure",1)[0]
        self.assertNotIn("AnswerMidTaskQuestion(text)",recognized)
        self.assertNotIn("Begin(false)",recognized)
        begin=bar.split("private async void StartVoiceCapture()",1)[1].split("private async void StopVoiceCaptureAndTranscribe()",1)[0]
        self.assertLess(begin.index("new VoiceCaptureIntent(cancel != null || taskPaused, questionDraftRevision,"), begin.index("await VoiceRoutePlan.ProbeCapture"))
        self.assertIn("pinnedVoiceIntent=intent",begin)
        self.assertLess(recognized.index("var intent=pinnedVoiceIntent"), recognized.index("await VoiceTranscriber.Transcribe"))
        self.assertLess(recognized.index("VoiceCaptureIntent.CanPublish("), recognized.index("intent.Target(cancel != null || taskPaused)"))
        self.assertLess(recognized.index("SubtitleSanitizer.IsStopPhrase(text)"), recognized.index("intent.Target(cancel != null || taskPaused)"))
        self.assertLess(recognized.index("SubtitleSanitizer.IsStopPhrase(text)"), recognized.index("intent.ProtectsDraft(questionDraftRevision, voiceQuestionPending)"))
        self.assertLess(recognized.index("intent.ProtectsDraft(questionDraftRevision, voiceQuestionPending)"), recognized.index("instruction.Text=text"))
        self.assertIn("if (target == VoiceTranscriptTarget.QuestionDraft)",recognized)
        self.assertIn("voiceQuestionPending=true",recognized)
        self.assertIn("voiceQuestionSubmit.Click+=delegate",bar)
        self.assertNotIn("VoiceTranscriber.Transcribe(voiceSettings, wav, CancellationToken.None",bar)

    def test_wav_decoding_mono_stereo_and_resample(self):
        arr = wav_bytes_to_float32_16k(_make_wav(1600, 16000, 1))
        self.assertEqual(arr.shape, (1600,))
        arr_st = wav_bytes_to_float32_16k(_make_wav(1600, 16000, 2))
        self.assertEqual(arr_st.shape, (1600,))
        arr_re = wav_bytes_to_float32_16k(_make_wav(800, 8000, 1))
        self.assertEqual(arr_re.shape, (1600,))
        for bad in (b"", b"not-a-wav" * 10):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                wav_bytes_to_float32_16k(bad)

    def test_language_follows_locale_and_never_hardcodes_zh(self):
        expected = {
            "zh-CN": "zh", "zh-TW": "zh", "en-US": "en", "ja-JP": "ja",
            "ko-KR": "ko", "fr-FR": "fr", "de-DE": "de", "it-IT": "it",
            "ru-RU": "ru", "es-ES": "es", "": None, None: None, "xx-YY": None,
        }
        for locale, lang in expected.items():
            with self.subTest(locale=locale):
                self.assertEqual(whisper_language_from_locale(locale), lang)
        b64 = base64.b64encode(_make_wav()).decode("ascii")
        _, _, lang_auto = decode_audio_request({"audio_b64": b64})
        self.assertIsNone(lang_auto)
        _, _, lang_fr = decode_audio_request({"audio_b64": b64, "language": "fr-FR"})
        self.assertEqual(lang_fr, "fr")

    def test_status_and_offline_guard(self):
        with TemporaryDirectory() as temp:
            model_dir = Path(temp) / "models"
            engine = LocalWhisperEngine(model_dir=model_dir)
            st = engine.status("tiny")
            self.assertTrue(st["ok"])
            self.assertFalse(st["model_ready"])
            with patch.object(engine, "_backend_installed", return_value=True):
                # Transcribe refuses to download when missing
                res = engine.transcribe(_make_wav(), model="tiny")
                self.assertFalse(res["ok"])
                self.assertEqual(res["error"], "model_not_downloaded")

                # A binary alone must never claim readiness or load the backend.
                _fixture_model(model_dir / "tiny", missing=("config.json", "tokenizer.json", "vocabulary.txt"))
                self.assertFalse(engine.status("tiny")["model_ready"])
                self.assertEqual(engine.transcribe(_make_wav(), model="tiny")["error"], "model_not_downloaded")
                _fixture_model(model_dir / "tiny")
                self.assertTrue(engine.status("tiny")["model_ready"])

                mock_seg = MagicMock(text="打开记事本")
                mock_info = MagicMock(language="zh")
                mock_model = MagicMock()
                mock_model.transcribe.return_value = ([mock_seg], mock_info)
                ctor = MagicMock(return_value=mock_model)
                fake_fw = types.SimpleNamespace(WhisperModel=ctor)
                had_fw = "faster_whisper" in sys.modules
                prev_fw = sys.modules.get("faster_whisper")
                sys.modules["faster_whisper"] = fake_fw
                try:
                    out = engine.transcribe(_make_wav(), model="tiny", language="zh")
                    self.assertTrue(out["ok"])
                    self.assertEqual(out["text"], "打开记事本")
                    self.assertTrue(out["offline"])
                    self.assertTrue(ctor.call_args.kwargs.get("local_files_only"))
                    self.assertEqual(Path(ctor.call_args.args[0]), model_dir / "tiny")
                finally:
                    if had_fw:
                        sys.modules["faster_whisper"] = prev_fw
                    else:
                        sys.modules.pop("faster_whisper", None)

    def test_whisper_incomplete_cache_and_concrete_snapshot_offline(self):
        with TemporaryDirectory() as temp:
            model_dir = Path(temp) / "models"
            engine = LocalWhisperEngine(model_dir=model_dir)
            hf = model_dir / "models--Systran--faster-whisper-tiny"
            snapshots = hf / "snapshots"
            partial = snapshots / ("a" * 40)
            complete = snapshots / ("b" * 40)
            # No combining metadata from different cache revisions.
            _fixture_model(partial, missing=("tokenizer.json",))
            _fixture_model(complete, missing=("model.bin",))
            (hf / "refs").mkdir()
            (hf / "refs" / "main").write_text(partial.name, encoding="ascii")
            self.assertFalse(engine.status("tiny")["model_ready"])
            ctor = MagicMock()
            fake_fw = types.SimpleNamespace(WhisperModel=ctor)
            with patch.object(engine, "_backend_installed", return_value=True), patch.dict(sys.modules, {"faster_whisper": fake_fw}):
                self.assertEqual(engine.transcribe(_make_wav())["error"], "model_not_downloaded")
                ctor.assert_not_called()
                _fixture_model(complete)
                # Sidecars plus a >1MB fragment still do not prove an official
                # snapshot is ready. Supply a synthetic sparse nominal size.
                self.assertFalse(engine.status("tiny")["model_ready"])
                with (complete / "model.bin").open("r+b") as weights:
                    weights.truncate(75_500_000)
                # Incomplete latest revision does not hide an older intact snapshot.
                self.assertTrue(engine.status("tiny")["model_ready"])
                model = MagicMock()
                model.transcribe.return_value = ([MagicMock(text="offline")], MagicMock(language="en"))
                ctor.return_value = model
                out = engine.transcribe(_make_wav())
                self.assertTrue(out["ok"])
                self.assertEqual(Path(ctor.call_args.args[0]), complete)
                self.assertIs(ctor.call_args.kwargs["local_files_only"], True)
                # A file deleted after the model was cached makes status and use unready.
                (complete / "tokenizer.json").unlink()
                self.assertFalse(engine.status("tiny")["model_ready"])
                self.assertEqual(engine.transcribe(_make_wav())["error"], "model_not_downloaded")
                self.assertEqual(ctor.call_count, 1)

    def test_whisper_sidecars_and_explicit_download_are_verified(self):
        with TemporaryDirectory() as temp:
            model_dir = Path(temp) / "models"
            model = model_dir / "tiny"
            engine = LocalWhisperEngine(model_dir=model_dir)
            for missing in ("model.bin", "config.json", "tokenizer.json", "vocabulary.txt"):
                _fixture_model(model)
                (model / missing).unlink()
                self.assertFalse(engine.status("tiny")["model_ready"], missing)
            _fixture_model(model)
            (model / "tokenizer.json").write_text('{"model":',encoding="utf-8")
            self.assertFalse(engine.status("tiny")["model_ready"])
            _fixture_model(model)
            (model / "config.json").write_text('{}',encoding="utf-8")
            self.assertFalse(engine.status("tiny")["model_ready"])
            # An explicit download may talk to its configured source, but the
            # returned directory still must contain all offline assets.
            ctor = MagicMock()
            downloader = MagicMock(return_value=str(model))
            with patch.object(engine, "_backend_installed", return_value=True), patch.dict(sys.modules, {
                "faster_whisper": types.SimpleNamespace(WhisperModel=ctor),
                "faster_whisper.utils": types.SimpleNamespace(download_model=downloader),
            }):
                rejected = engine.download_model("tiny")
                self.assertFalse(rejected["ok"])
                self.assertEqual(rejected["error"], "download_failed")
                ctor.assert_not_called()
                _fixture_model(model)
                self.assertFalse(engine.download_model("tiny")["ok"])
                ctor.assert_not_called()
                with (model / "model.bin").open("r+b") as weights:
                    weights.truncate(75_500_000)
                accepted = engine.download_model("tiny")
                self.assertTrue(accepted["ok"])
                self.assertTrue(accepted["model_ready"])
                self.assertTrue(engine.status("tiny")["model_ready"])
                self.assertEqual(Path(ctor.call_args.args[0]), model)
                self.assertIs(ctor.call_args.kwargs["local_files_only"], True)

    @unittest.skipUnless(os.name == "nt" and CSC_PATH.is_file(), "Requires Windows csc.exe")
    def test_csharp_voice_settings_and_wav_header(self):
        framework = CSC_PATH.parent
        wpf = framework / "WPF"
        with TemporaryDirectory() as temp:
            harness = Path(temp) / "Harness.cs"
            exe = Path(temp) / "Harness.exe"
            harness.write_text(VOICE_CS_HARNESS, encoding="utf-8")
            cmd = [
                str(CSC_PATH), "/nologo", "/target:exe", "/platform:x64", "/langversion:5",
                "/codepage:65001", "/utf8output", f"/out:{exe}",
                f"/reference:{wpf / 'WindowsBase.dll'}",
                f"/reference:{wpf / 'PresentationCore.dll'}",
                f"/reference:{wpf / 'PresentationFramework.dll'}",
                f"/reference:{framework / 'System.Xaml.dll'}",
                f"/reference:{framework / 'System.Net.Http.dll'}",
                f"/reference:{framework / 'System.Security.dll'}",
                f"/reference:{framework / 'System.Web.Extensions.dll'}",
                str(REPO_ROOT / "desktop" / "VoiceInput.cs"),
                str(harness),
            ]
            res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            run = subprocess.run([str(exe)], capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertIn("OK", run.stdout)
            self.assertIn("PASS WinMM synthetic FIFO/tail/failure lifecycle",run.stdout)
