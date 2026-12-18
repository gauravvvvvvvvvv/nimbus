// NimbusVoice: local Windows speech recognition helper.
// Protocol on stdout, one per line, flushed immediately:
//   state recognizer=<name> culture=<culture> device=default
//   ready | level N | partial text | command text | unclear text
//   error message
using System;
using System.Globalization;
using System.IO;
using System.Speech.Recognition;
using System.Speech.Synthesis;
using System.Runtime.InteropServices;
using System.Threading;

class NimbusVoice {
  static void Out(string s) { Console.WriteLine(s); Console.Out.Flush(); }

  static SpeechRecognitionEngine MakeEngine() {
    // Default ctor throws when no recognizer matches current culture
    // (common: en-IN Windows, only en-US recognizer installed).
    string[] tries = { null, "en-IN", "en-US", "en-GB" };
    Exception last = null;
    foreach (var name in tries) {
      try {
        var e = name == null
          ? new SpeechRecognitionEngine()
          : new SpeechRecognitionEngine(new CultureInfo(name));
        Out("state recognizer=" + e.RecognizerInfo.Name +
            " culture=" + e.RecognizerInfo.Culture.Name +
            " device=default");
        return e;
      } catch (Exception ex) { last = ex; }
    }
    foreach (var info in SpeechRecognitionEngine.InstalledRecognizers()) {
      try {
        var e = new SpeechRecognitionEngine(info);
        Out("state recognizer=" + info.Name +
            " culture=" + info.Culture.Name + " device=default");
        return e;
      } catch (Exception ex) { last = ex; }
    }
    throw new InvalidOperationException(
      "No Windows speech recognizer installed. Settings > Time & language" +
      " > Speech: add English speech recognition. (" +
      (last == null ? "" : last.Message) + ")");
  }

  [DllImport("winmm.dll")] static extern int waveInOpen(out IntPtr h, uint dev, ref WaveFormat fmt, IntPtr cb, IntPtr inst, uint flags);
  [DllImport("winmm.dll")] static extern int waveInPrepareHeader(IntPtr h, ref WaveHdr hdr, int size);
  [DllImport("winmm.dll")] static extern int waveInAddBuffer(IntPtr h, ref WaveHdr hdr, int size);
  [DllImport("winmm.dll")] static extern int waveInStart(IntPtr h);
  [DllImport("winmm.dll")] static extern int waveInStop(IntPtr h);
  [DllImport("winmm.dll")] static extern int waveInClose(IntPtr h);
  [StructLayout(LayoutKind.Sequential, Pack=2)]
  struct WaveFormat { public ushort tag, channels; public uint rate, avgBytes;
    public ushort blockAlign, bits, extra; }
  [StructLayout(LayoutKind.Sequential)]
  struct WaveHdr { public IntPtr data; public int len, recorded; public IntPtr user;
    public int flags, loops; public IntPtr next, reserved; }

  static int PcmMain() {
    var fmt = new WaveFormat { tag=1, channels=1, rate=16000, avgBytes=32000,
      blockAlign=2, bits=16, extra=0 };
    IntPtr h;
    int rc = waveInOpen(out h, 0xFFFFFFFF, ref fmt, IntPtr.Zero, IntPtr.Zero, 0);
    if (rc != 0) { Console.Error.WriteLine(
      "error Microphone unavailable (waveIn " + rc + "). Check Windows" +
      " Settings > Privacy > Microphone, allow desktop apps."); return 2; }
    const int N = 4, SZ = 640; // 20ms frames
    var hdrs = new WaveHdr[N]; var bufs = new IntPtr[N];
    for (int i=0;i<N;i++){ bufs[i]=Marshal.AllocHGlobal(SZ);
      hdrs[i]=new WaveHdr{data=bufs[i],len=SZ};
      waveInPrepareHeader(h, ref hdrs[i], Marshal.SizeOf(typeof(WaveHdr)));
      waveInAddBuffer(h, ref hdrs[i], Marshal.SizeOf(typeof(WaveHdr))); }
    waveInStart(h);
    Console.Error.WriteLine("state recognizer=pcm-capture culture=en device=default");
    Console.Error.WriteLine("ready"); Console.Error.Flush();
    var outStream = Console.OpenStandardOutput();
    int lastLevel=-1;
    while (true) {
      bool any=false;
      for (int i=0;i<N;i++) if ((hdrs[i].flags & 1) != 0) { // WHDR_DONE
        any=true; int n=hdrs[i].recorded;
        if (n>0){ var b=new byte[n]; Marshal.Copy(bufs[i],b,0,n);
          outStream.Write(b,0,n); outStream.Flush();
          long sum=0; for(int j=0;j+1<n;j+=2){int v=(short)(b[j]|b[j+1]<<8);sum+=(long)v*v;}
          int level=(int)Math.Min(100, Math.Sqrt(sum/(n/2))/60);
          if (Math.Abs(level-lastLevel)>=2){lastLevel=level;
            Console.Error.WriteLine("level "+level); Console.Error.Flush();} }
        hdrs[i].flags=0; hdrs[i].recorded=0;
        waveInAddBuffer(h, ref hdrs[i], Marshal.SizeOf(typeof(WaveHdr))); }
      if (!any) Thread.Sleep(5);
    }
  }

  static void Main(string[] args) {
    if (args.Length>0 && args[0]=="--pcm") { Environment.ExitCode=PcmMain(); return; }
    if (args.Length>1 && args[0]=="--speak") {
      using (var synth=new SpeechSynthesizer()) {
        try { synth.SelectVoiceByHints(VoiceGender.Female); } catch {}
        synth.Rate=1; synth.Speak(args[1]); }
      return; }
    Console.SetOut(new StreamWriter(Console.OpenStandardOutput()) {
      AutoFlush = true });
    try {
      using (var rec = MakeEngine()) {
        rec.SetInputToDefaultAudioDevice();
        rec.LoadGrammar(new DictationGrammar());
        rec.InitialSilenceTimeout = TimeSpan.FromSeconds(30);
        rec.BabbleTimeout = TimeSpan.FromSeconds(10);
        rec.EndSilenceTimeout = TimeSpan.FromMilliseconds(700);
        rec.EndSilenceTimeoutAmbiguous = TimeSpan.FromMilliseconds(1200);
        int lastLevel = -1;
        rec.AudioLevelUpdated += (s, e) => {
          if (Math.Abs(e.AudioLevel - lastLevel) >= 2) {
            lastLevel = e.AudioLevel;
            Out("level " + e.AudioLevel);
          }
        };
        rec.AudioStateChanged += (s, e) =>
          Out("state audio=" + e.AudioState);
        rec.SpeechHypothesized += (s, e) => Out("partial " + e.Result.Text);
        rec.SpeechRecognized += (s, e) => Out(
          (e.Result.Confidence >= 0.35 ? "command " : "unclear ") +
          e.Result.Text);
        rec.SpeechRecognitionRejected += (s, e) => {
          if (e.Result != null && e.Result.Text.Length > 0)
            Out("unclear " + e.Result.Text);
        };
        rec.RecognizeCompleted += (s, e) => {
          if (e.Error != null) Out("error Microphone: " + e.Error.Message +
            ". Check Windows Settings > Privacy > Microphone (allow" +
            " desktop apps) and your default input device.");
        };
        rec.RecognizeAsync(RecognizeMode.Multiple);
        Out("ready");
        Console.ReadLine(); // parent closes stdin / kills us to stop
        rec.RecognizeAsyncStop();
      }
    } catch (Exception ex) {
      Out("error Microphone unavailable: " + ex.Message +
        " Check Windows Settings > Privacy > Microphone, allow desktop" +
        " apps, and pick a working default input device.");
      Environment.ExitCode = 2;
    }
  }
}

