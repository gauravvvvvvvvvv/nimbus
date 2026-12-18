// NimbusVoice: local Windows speech recognition helper.
// Protocol on stdout, one per line: ready | level N | partial text |
// command text | unclear text | error message
// Optional arg: microphone device name substring (else Windows default).
using System;
using System.Speech.Recognition;
class NimbusVoice {
  static void Main(string[] args) {
    try {
      using (var rec = new SpeechRecognitionEngine()) {
        rec.SetInputToDefaultAudioDevice();
        rec.LoadGrammar(new DictationGrammar());
        rec.AudioLevelUpdated += (s,e) => Console.WriteLine("level " + e.AudioLevel);
        rec.SpeechHypothesized += (s,e) => Console.WriteLine("partial " + e.Result.Text);
        rec.SpeechRecognized += (s,e) => Console.WriteLine(
          (e.Result.Confidence >= 0.35 ? "command " : "unclear ") + e.Result.Text);
        rec.RecognizeCompleted += (s,e) => {
          if (e.Error != null) Console.WriteLine("error Microphone: " + e.Error.Message +
            ". Check Windows Settings > Privacy > Microphone and your input device.");
        };
        Console.WriteLine("ready");
        rec.RecognizeAsync(RecognizeMode.Multiple);
        Console.ReadLine(); // parent closes stdin / kills us to stop
      }
    } catch (Exception ex) {
      Console.WriteLine("error Microphone unavailable: " + ex.Message +
        ". Check Windows Settings > Privacy > Microphone, allow desktop apps, and pick a working input device.");
    }
  }
}
