using System;
using System.IO;
using System.Text;
using System.Windows.Automation;
using System.Windows.Automation.Text;
using System.Runtime.InteropServices;
using System.Diagnostics;
using System.Linq;

// A single foreground editor and a collapsed caret. Never send Enter or
// clipboard shortcuts. Replace only a verified suffix inserted by this session.
internal static class DraftEditor {
  [StructLayout(LayoutKind.Sequential)]
  struct Key { public ushort vk, scan; public uint flags, time; public IntPtr extra; }
  [StructLayout(LayoutKind.Sequential)]
  struct Mouse { public int x,y; public uint data,flags,time; public IntPtr extra; }
  [StructLayout(LayoutKind.Explicit)]
  struct Body { [FieldOffset(0)] public Key key; [FieldOffset(0)] public Mouse mouse; }
  [StructLayout(LayoutKind.Sequential)]
  struct Input { public uint type; public Body body; }
  [DllImport("user32.dll")] static extern uint SendInput(uint count,Input[] data,int size);
  [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll")] static extern short GetAsyncKeyState(int key);
  static void Check(bool ok) { if(!ok) throw new InvalidOperationException(); }
  static TextPatternRange Caret(TextPattern p) {
    var selection=p.GetSelection();
    Check(selection.Length==1 && selection[0].CompareEndpoints(TextPatternRangeEndpoint.Start,selection[0],TextPatternRangeEndpoint.End)==0);
    return selection[0];
  }
  static bool Editor(AutomationElement e) {
    if(e==null || e.Current.IsPassword || !e.Current.IsEnabled || !e.Current.HasKeyboardFocus) return false;
    var kind=e.Current.ControlType;
    if(kind!=ControlType.Edit && kind!=ControlType.Document) return false;
    object value;
    if(e.TryGetCurrentPattern(ValuePattern.Pattern,out value)) return !((ValuePattern)value).Current.IsReadOnly;
    var text=(TextPattern)e.GetCurrentPattern(TextPattern.Pattern);
    return Object.Equals(Caret(text).GetAttributeValue(TextPattern.IsReadOnlyAttribute),false);
  }
  static void Type(string s) {
    var inputs=new Input[2*Math.Max(s.Length,1)];
    for(int i=0;i<inputs.Length;i++){
      inputs[i].type=1;
      inputs[i].body.key=new Key { vk=(ushort)(s.Length==0?8:0),
        scan=(ushort)(s.Length==0?0:s[i/2]),flags=(uint)((s.Length==0?0:4)+(i%2)*2)};
    }
    Check(SendInput((uint)inputs.Length,inputs,Marshal.SizeOf(typeof(Input)))==inputs.Length);
  }
  [DllImport("user32.dll",CharSet=CharSet.Unicode,EntryPoint="SendMessageW")]
  static extern IntPtr SelectText(IntPtr w,int msg,IntPtr a,IntPtr b);
  [DllImport("user32.dll",CharSet=CharSet.Unicode,EntryPoint="SendMessageW")]
  static extern IntPtr ReplaceText(IntPtr w,int msg,IntPtr undo,string text);
  [DllImport("user32.dll",CharSet=CharSet.Unicode,EntryPoint="SendMessageW")]
  static extern IntPtr ReadText(IntPtr w,int msg,IntPtr size,StringBuilder text);
  [DllImport("user32.dll",EntryPoint="SendMessageW")]
  static extern IntPtr Selection(IntPtr w,int msg,out int begin,out int end);
  [DllImport("user32.dll")] static extern bool IsChild(IntPtr root,IntPtr child);
  static string Content(IntPtr edit) {
    int size=(int)SelectText(edit,14,IntPtr.Zero,IntPtr.Zero)+1;
    Check(size>0 && size<2000000);
    var text=new StringBuilder(size);
    ReadText(edit,13,(IntPtr)size,text);
    return text.ToString().Replace("\r\n","\n").Replace("\r","\n");
  }
  static int Notepad(IntPtr hwnd,AutomationElement field,IntPtr edit) {
    int anchor,end;
    Selection(edit,176,out anchor,out end);
    Check(anchor==end);
    string previous="", snapshot=Content(edit);
    Console.WriteLine("ready");
    string line;
    while((line=Console.ReadLine())!=null){
      string next=Encoding.UTF8.GetString(Convert.FromBase64String(line));
      Check(next.Length<=8000 && !next.Any(c=>Char.IsControl(c)&&c!='\n'));
      Check(hwnd==GetForegroundWindow() && IsChild(hwnd,edit) && field.Equals(AutomationElement.FocusedElement));
      int a,b; Selection(edit,176,out a,out b);
      Check(a==b && b==end && Content(edit)==snapshot);
      int prefix=0;
      while(prefix<previous.Length && prefix<next.Length && previous[prefix]==next[prefix])prefix++;
      // Rewind by UTF-16 offsets only in this Notepad edit control.
      int offset=anchor+prefix;
      if(field.Current.ClassName.Equals("Edit",StringComparison.OrdinalIgnoreCase))
        offset+=previous.Substring(0,prefix).Count(c=>c=='\n');
      Check(offset<=end);
      SelectText(edit,177,(IntPtr)offset,(IntPtr)end);
      Selection(edit,176,out a,out b);
      Check(a==offset && b==end);
      ReplaceText(edit,194,(IntPtr)1,next.Substring(prefix).Replace("\n","\r\n"));
      Selection(edit,176,out a,out end);
      snapshot=Content(edit);
      Check(a==end && end>=anchor && snapshot.Contains(next));
      previous=next;
      Console.WriteLine("ok");
    }
    return 0;
  }
  public static int Run() {
    try {
      var hwnd=GetForegroundWindow();
      var field=AutomationElement.FocusedElement;
      if(field!=null && !field.Current.IsPassword && field.Current.IsEnabled &&
         Process.GetProcessById(field.Current.ProcessId).ProcessName.Equals("notepad",StringComparison.OrdinalIgnoreCase)) {
        var edit=(IntPtr)field.Current.NativeWindowHandle;
        string kind=field.Current.ClassName.ToLowerInvariant();
        if(IsChild(hwnd,edit) && (kind=="edit" || kind.StartsWith("richedit")))
          return Notepad(hwnd,field,edit);
      }
      Check(Editor(field));
      var pattern=(TextPattern)field.GetCurrentPattern(TextPattern.Pattern);
      var origin=Caret(pattern);
      string previous="";
      Console.WriteLine("ready");
      string line;
      while((line=Console.ReadLine())!=null){
        string next=Encoding.UTF8.GetString(Convert.FromBase64String(line));
        Check(next.Length<=8000 && !next.Any(Char.IsControl));
        Check(GetForegroundWindow()==hwnd && field.Equals(AutomationElement.FocusedElement) && Editor(field));
        var range=Caret(pattern);
        if(previous.Length==0) Check(range.Compare(origin));
        else {
          range.MoveEndpointByUnit(TextPatternRangeEndpoint.Start,TextUnit.Character,-previous.Length);
          Check(range.GetText(-1)==previous);
        }
        int prefix=0;
        while(prefix<previous.Length && prefix<next.Length && previous[prefix]==next[prefix]) prefix++;
        Check(!new int[]{16,17,18,91,92}.Any(k=>GetAsyncKeyState(k)<0));
        if(prefix<previous.Length){
          range.MoveEndpointByUnit(TextPatternRangeEndpoint.Start,TextUnit.Character,prefix);
          Check(range.GetText(-1)==previous.Substring(prefix));
          range.Select();
          var selected=pattern.GetSelection();
          Check(selected.Length==1 && selected[0].GetText(-1)==previous.Substring(prefix));
        }
        Check(GetForegroundWindow()==hwnd && field.Equals(AutomationElement.FocusedElement));
        if(previous!=next) Type(next.Substring(prefix));
        previous=next;
        Console.WriteLine("ok");
      }
      return 0;
    } catch { Console.WriteLine("paused");return 1; }
  }
}
