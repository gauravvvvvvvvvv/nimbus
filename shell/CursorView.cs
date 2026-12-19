using System;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Windows.Forms;
using System.Runtime.InteropServices;
using System.Threading;
class CursorView:Form {
 [DllImport("user32.dll")] static extern bool SetProcessDpiAwarenessContext(IntPtr c);
 protected override bool ShowWithoutActivation {get{return true;}}
 protected override CreateParams CreateParams {
   get {var cp=base.CreateParams;cp.ExStyle|=0x80000|0x20|0x80|0x8000000;return cp;}
 }
 Point target;
 int age=8;
 readonly System.Windows.Forms.Timer clock=new System.Windows.Forms.Timer(){Interval=16};
 CursorView(){
  FormBorderStyle=FormBorderStyle.None;ShowInTaskbar=false;TopMost=true;
  StartPosition=FormStartPosition.Manual;Location=new Point(-400,-400);
  DoubleBuffered=true;BackColor=TransparencyKey=Color.Magenta;
  Size=new Size(16,20);
  Shown+=delegate{new Thread(Read){IsBackground=true}.Start();};
  clock.Tick+=delegate{
   age++;
   if(age>420){Hide();clock.Stop();return;}
   Location=new Point(target.X,target.Y);
   Invalidate();
  };
 }
 void Read(){
  string s;
  while((s=Console.ReadLine())!=null){
   if(s=="hide"){BeginInvoke(new Action(delegate{age=500;}));continue;}
   var a=s.Split(' ');int x,y;
   if(a.Length!=2||!Int32.TryParse(a[0],out x)||!Int32.TryParse(a[1],out y))continue;
   Invoke(new Action(delegate{target=new Point(x,y);age=0;Show();clock.Start();}));
  }
  BeginInvoke(new Action(Close));
 }
 protected override void OnPaint(PaintEventArgs e){
  var g=e.Graphics;g.SmoothingMode=SmoothingMode.AntiAlias;
  var tip=new[]{new Point(1,1),new Point(1,16),new Point(5,12),new Point(8,18),new Point(11,16),new Point(7,11),new Point(13,11)};
  using(var fill=new SolidBrush(Color.FromArgb(236,232,244)))g.FillPolygon(fill,tip);
  using(var edge=new Pen(Color.FromArgb(92,86,120),1.2f){LineJoin=LineJoin.Round})g.DrawPolygon(edge,tip);
 }
 [STAThread] static void Main(){SetProcessDpiAwarenessContext(new IntPtr(-4));Application.Run(new CursorView());}
}
