// NimbusVoice: local Windows speech recognition helper.
// Protocol on stdout, one per line, flushed immediately:
//   state recognizer=<name> culture=<culture> device=default
//   ready | level N | partial text | command text | unclear text
//   error message
using System;
using System.Globalization;
using System.IO;
using System.Speech.Recognition;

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

  static void Main(string[] args) {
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
