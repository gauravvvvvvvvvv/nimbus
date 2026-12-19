// Nimbus native UI. One file, WinForms, .NET Framework 4, C# 5.
// Replaces shell\NimbusNative.cs. No WebView, no Edge, no Tauri, no localhost UI.
// Capsule is the only live feedback. Small, draggable, starts above the clock.
// Click-through everywhere except the capsule and the settings pill.
// Dropdowns are custom drawn, no native ComboBox anywhere.
//
// Build:
//   csc /nologo /target:winexe /reference:System.Drawing.dll
//       /reference:System.Windows.Forms.dll /reference:System.Web.Extensions.dll
//       /out:Freefall\Nimbus.exe shell\NimbusNative.cs

using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.Drawing.Text;
using System.IO;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Win32;

static class Ui {
    public static float S = 1f;
    public static int Px(double v) { return (int)Math.Round(v * S); }
    [DllImport("user32.dll")] static extern bool SetProcessDPIAware();
    [DllImport("shcore.dll")] static extern int SetProcessDpiAwareness(int value);
    [DllImport("user32.dll")] static extern uint GetDpiForSystem();
    public static void InitDpi() {
        try { SetProcessDpiAwareness(2); }
        catch { try { SetProcessDPIAware(); } catch {} }
        try {
            uint dpi = GetDpiForSystem();
            if (dpi > 0) S = dpi / 96f;
        } catch {
            using (var g = Graphics.FromHwnd(IntPtr.Zero)) S = g.DpiX / 96f;
        }
        if (S < 0.75f || S > 3f) S = 1f;
    }
}

static class Program {
    [STAThread]
    static void Main() {
        Ui.InitDpi();
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        Application.Run(new CapsuleForm());
    }
}

sealed class Agent {
    public string Addr = "";
    public string Secret = Guid.NewGuid().ToString();
    Process proc;
    readonly object gate = new object();

    public void Start() {
        string root = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
        string ready = Path.Combine(Path.GetTempPath(), "nimbus-" + Guid.NewGuid().ToString("N") + ".ready");
        var psi = new ProcessStartInfo();
        psi.FileName = Path.Combine(root, @"brain\python\python.exe");
        psi.Arguments = "\"" + Path.Combine(root, @"agent\desktop.py") + "\"";
        psi.WorkingDirectory = root;
        psi.UseShellExecute = false;
        psi.CreateNoWindow = true;
        psi.RedirectStandardOutput = true;
        psi.RedirectStandardError = true;
        psi.EnvironmentVariables["NIMBUS_PORT"] = "0";
        psi.EnvironmentVariables["NIMBUS_READY_FILE"] = ready;
        psi.EnvironmentVariables["FREEFALL_ALLOWED_MODES"] = "drive";
        psi.EnvironmentVariables["FREEFALL_WINDOWS_BIN"] = Path.Combine(root, @"bin\freefall-windows.exe");
        psi.EnvironmentVariables["FREEFALL_OWNER_SECRET"] = Secret;
        psi.EnvironmentVariables["PYTHONUTF8"] = "1";
        string logDir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), @".freefall\logs");
        Directory.CreateDirectory(logDir);
        string log = Path.Combine(logDir, "agent.log");
        proc = Process.Start(psi);
        proc.OutputDataReceived += delegate(object s, DataReceivedEventArgs e) {
            if (e.Data != null) File.AppendAllText(log, e.Data + "\n");
        };
        proc.ErrorDataReceived += delegate(object s, DataReceivedEventArgs e) {
            if (e.Data != null) File.AppendAllText(log, e.Data + "\n");
        };
        proc.BeginOutputReadLine();
        proc.BeginErrorReadLine();
        for (int i = 0; i < 200; i++) {
            if (File.Exists(ready)) {
                string[] parts = File.ReadAllText(ready).Trim().Split(' ');
                try { File.Delete(ready); } catch {}
                if (parts.Length == 2 && parts[0] == proc.Id.ToString()) {
                    Addr = "127.0.0.1:" + parts[1];
                    return;
                }
            }
            if (proc.HasExited) break;
            Thread.Sleep(50);
        }
        throw new Exception("Nimbus could not start.");
    }

    public void Stop() {
        try { Call("/stop", "{}"); } catch {}
        try { if (proc != null && !proc.HasExited) proc.Kill(); } catch {}
    }

    public Dictionary<string, object> Local(Dictionary<string, object> body) {
        bool login = body.ContainsKey("action") && Convert.ToString(body["action"]) == "login";
        if (login) return SendLocal(body);
        lock (gate) { return SendLocal(body); }
    }

    Dictionary<string, object> SendLocal(Dictionary<string, object> body) {
        body["owner"] = Secret;
        string json = new JavaScriptSerializer().Serialize(body);
        string text = Call("/local", json);
        var data = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(text);
        if (data != null && data.ContainsKey("error")) throw new Exception(Convert.ToString(data["error"]));
        return data ?? new Dictionary<string, object>();
    }

    string Call(string path, string payload) {
        string[] hp = Addr.Split(':');
        using (var client = new TcpClient()) {
            client.ReceiveTimeout = path == "/local" ? 370000 : 4000;
            client.Connect(hp[0], int.Parse(hp[1]));
            using (var stream = client.GetStream()) {
                byte[] body = Encoding.UTF8.GetBytes(payload);
                string head = "POST " + path + " HTTP/1.0\r\nHost: localhost\r\nX-Owner: " + Secret + "\r\nContent-Type: application/json\r\nContent-Length: " + body.Length + "\r\n\r\n";
                byte[] hb = Encoding.ASCII.GetBytes(head);
                stream.Write(hb, 0, hb.Length);
                stream.Write(body, 0, body.Length);
                var ms = new MemoryStream();
                stream.CopyTo(ms);
                string raw = Encoding.UTF8.GetString(ms.ToArray());
                int cut = raw.IndexOf("\r\n\r\n");
                return cut < 0 ? "" : raw.Substring(cut + 4);
            }
        }
    }
}

struct BarPose {
    public double H, X, Y, W;
    public bool Dot;
    public Color Top, Mid, Bot;
}

static class Pose {
    public static double Clamp(double v, double lo, double hi) {
        return Math.Min(hi, Math.Max(lo, v));
    }
    static double Ease(double t) { t = Clamp(t, 0, 1); return t * t * (3 - 2 * t); }
    static double Grow(double t, double start, double dur) { return Ease((t - start) / dur); }
    static double Wave(double e, double f, double p) { return 0.5 + 0.5 * Math.Sin(e * f + p); }
    static double Tri(double p) { p = ((p % 1) + 1) % 1; return p < 0.5 ? p * 2 : 2 - 2 * p; }
    public static Color Hex(string s) {
        return Color.FromArgb(Convert.ToInt32(s.Substring(1, 2), 16),
            Convert.ToInt32(s.Substring(3, 2), 16),
            Convert.ToInt32(s.Substring(5, 2), 16));
    }
    public static Color Lerp(Color a, Color b, double t) {
        t = Clamp(t, 0, 1);
        return Color.FromArgb((int)Math.Round(a.R + (b.R - a.R) * t),
            (int)Math.Round(a.G + (b.G - a.G) * t),
            (int)Math.Round(a.B + (b.B - a.B) * t));
    }
    static Color Hsl(double h, double s, double l) {
        h = (((h % 360) + 360) % 360) / 360.0;
        Func<double, int> f = delegate(double n) {
            double k = (n + h * 12) % 12;
            double c = l - s * Math.Min(l, 1 - l) *
                Math.Max(-1, Math.Min(k - 3, Math.Min(9 - k, 1)));
            return (int)Math.Round(255 * c);
        };
        return Color.FromArgb(f(0), f(8), f(4));
    }

    public static readonly string[][] Basic = new string[][] {
        new[]{"#b7c8de","#8eabc8","#6f93b8"},
        new[]{"#c5d4bc","#9bb392","#7d9a74"},
        new[]{"#e4d3bc","#d0b48e","#b8956c"},
    };

    static readonly Dictionary<string, string[]> Family = new Dictionary<string, string[]> {
        { "listening", new[]{"#d5e7fb","#9ec4ef","#6aa6ea","#2f78c8"} },
        { "hearing",   new[]{"#c9f0ec","#86d8d1","#4ec9bf","#148f88"} },
        { "thinking",  new[]{"#e4dcf8","#c0b0ea","#a48ae8","#6840c4"} },
        { "building",  new[]{"#f6e6c8","#ebcf96","#efb84e","#d48912"} },
        { "working",   new[]{"#d3f0de","#96d8ae","#5dcc86","#1d944c"} },
        { "typing",    new[]{"#dce0f2","#aeb6dc","#8492e4","#3d4db4"} },
        { "opening",   new[]{"#f8e4d0","#f0c49a","#f0a85c","#d56e18"} },
        { "signal",    new[]{"#f8d8e8","#eca0c6","#ee78b4","#c93d82"} },
        { "breathe",   new[]{"#dcead6","#b4ccaa","#96c488","#5a944c"} },
        { "speaking",  new[]{"#f8ddd2","#f0b49c","#f08a64","#d44e28"} },
        { "approval",  new[]{"#f8ecc8","#edd48a","#f0c44a","#c99212"} },
        { "done",      new[]{"#d4f2dc","#96dcaa","#5cd67e","#1a9a42"} },
        { "error",     new[]{"#f8d4d4","#eca0a0","#ee6c6c","#c82424"} },
        { "off",       new[]{"#ddd9d3","#c2bdb6","#ddd9d3","#c2bdb6"} },
    };

    static BarPose Bar(double h, Color top, Color bot) {
        BarPose b; b.H = h; b.X = 0; b.Y = 0; b.W = 1; b.Dot = false;
        b.Top = top; b.Bot = bot; b.Mid = Lerp(top, bot, 0.5);
        return b;
    }
    static BarPose Fam(string fam, double h) {
        string[] f = Family[fam];
        double t = Clamp((h - 0.3) / 0.7, 0, 1);
        return Bar(h, Lerp(Hex(f[0]), Hex(f[2]), t), Lerp(Hex(f[1]), Hex(f[3]), t));
    }
    static BarPose IdleBar(int i, double h) {
        BarPose b = Bar(h, Hex(Basic[i][0]), Hex(Basic[i][2]));
        b.Mid = Hex(Basic[i][1]);
        return b;
    }
    static BarPose[] All(BarPose b) { return new BarPose[] { b, b, b }; }

    public static BarPose[] For(string phase, double e, bool reduce, out double opacity) {
        return For(phase, e, reduce, 0, out opacity);
    }
    public static BarPose[] For(string phase, double e, bool reduce, double level, out double opacity) {
        opacity = 1;
        if (reduce) {
            if (phase == "off") return For("off", 0, false, 0, out opacity);
            if (phase == "done") return All(Fam("done", 1));
            if (phase == "error") { BarPose x = Fam("error", 0.7); x.H = 0.4; return All(x); }
            if (Family.ContainsKey(phase)) { BarPose x = Fam(phase, 0.55); x.H = 0.5; return All(x); }
            return new BarPose[] { IdleBar(0, 0.5), IdleBar(1, 0.5), IdleBar(2, 0.5) };
        }
        BarPose[] bars = new BarPose[3];
        switch (phase) {
            case "idle": {
                double h = 0.5 + 0.08 * Math.Sin(e * 1.4);
                for (int i = 0; i < 3; i++) bars[i] = IdleBar(i, h);
                return bars;
            }
            case "off": {
                opacity = 0.55;
                BarPose d = Fam("off", 0); d.H = 0.16; d.Dot = true;
                return All(d);
            }
            case "done": {
                double h = 0.5 + 0.5 * Ease(e / 0.5);
                return All(Fam("done", h));
            }
            case "error": {
                double s = Math.Pow(0.5 + 0.5 * Math.Sin(e / 0.5 * 2 * Math.PI), 1.6);
                BarPose b = Fam("error", 0.35 + 0.65 * s); b.H = 0.34 + 0.56 * s;
                return All(b);
            }
            case "listening":
                for (int i = 0; i < 3; i++) {
                    double h = 0.32 + 0.68 * Wave(e, 5.4, -i * 1.05);
                    h = Clamp(h + Clamp(level, 0, 1) * (i == 1 ? 0.22 : 0.12), 0.2, 1);
                    bars[i] = Fam(phase, h);
                }
                return bars;
            case "hearing":
                for (int i = 0; i < 3; i++)
                    bars[i] = Fam(phase, 0.38 + 0.62 * Wave(e, 9.2, -i * 0.35));
                return bars;
            case "speaking": {
                double env = 0.62 + 0.38 * Math.Sin(e * 2.1) * Math.Sin(e * 0.83 + 1.3);
                for (int i = 0; i < 3; i++) {
                    double v = Wave(e, 10.5 + i * 2.9, i * 1.7) * 0.65
                             + Wave(e, 17.3 - i * 3.1, i * 0.6) * 0.35;
                    bars[i] = Fam(phase, Clamp(0.3 + 0.72 * env * v, 0.3, 1));
                }
                return bars;
            }
            case "thinking":
                for (int i = 0; i < 3; i++)
                    bars[i] = Fam(phase, 0.3 + 0.7 * Math.Pow(Wave(e, 2.1, -i * 2.09), 1.5));
                return bars;
            case "building": {
                double loop = e % 2.6;
                for (int i = 0; i < 3; i++) {
                    double grown = 0.22 + 0.78 * Grow(loop, 0.08 + i * 0.42, 0.5);
                    bars[i] = Fam(phase, loop < 2.0 ? grown
                        : grown + (0.22 - grown) * Ease((loop - 2.0) / 0.45));
                }
                return bars;
            }
            case "working":
                for (int i = 0; i < 3; i++)
                    bars[i] = Fam(phase, 0.3 + 0.7 * Wave(e, 4.6, -i * 0.9));
                return bars;
            case "long": {
                double u = (e % 8) / 8;
                double angle = 2 * Math.PI * (2 * u + 3 * u * u * u);
                double hue = 212 + u * 175;
                for (int i = 0; i < 3; i++) {
                    double h = 0.34 + 0.66 * (0.5 + 0.5 * Math.Sin(angle - i * 0.3));
                    double t = Clamp((h - 0.3) / 0.7, 0, 1);
                    bars[i] = Bar(h,
                        Hsl(hue, 0.45 + 0.35 * t, 0.82 - 0.14 * t),
                        Hsl(hue, 0.5 + 0.3 * t, 0.68 - 0.18 * t));
                }
                return bars;
            }
            case "cascade": {
                double head = 1 - Math.Cos((e / 2.8) * 2 * Math.PI);
                for (int i = 0; i < 3; i++) {
                    double d = Math.Abs(i - head);
                    double h = 0.26 + 0.74 * Math.Exp(-d * d * 2.2);
                    double hue = 190 + i * 55 + e * 12;
                    double t = Clamp((h - 0.3) / 0.7, 0, 1);
                    bars[i] = Bar(h,
                        Hsl(hue, 0.4 + 0.4 * t, 0.84 - 0.16 * t),
                        Hsl(hue, 0.45 + 0.35 * t, 0.7 - 0.2 * t));
                }
                return bars;
            }
            case "opening": {
                double loop = e % 2.6;
                for (int i = 0; i < 3; i++) {
                    double risen = 0.3 + 0.7 * Grow(loop, i * 0.1, 0.7);
                    bars[i] = Fam(phase, loop < 1.7 ? risen
                        : risen + (0.3 - risen) * Ease((loop - 1.7) / 0.55));
                }
                return bars;
            }
            case "approval": {
                double loop = e % 2.6;
                for (int i = 0; i < 3; i++) {
                    double risen = 0.34 + 0.52 * Grow(loop, i * 0.35, 0.45);
                    double pulse = loop > 1.2 && loop < 1.9
                        ? 0.05 * Math.Sin((loop - 1.2) * 6) * Math.Sin((loop - 1.2) / 0.7 * Math.PI) : 0;
                    double held = risen + pulse;
                    bars[i] = Fam(phase, loop < 1.9 ? held
                        : held + (0.34 - held) * Ease((loop - 1.9) / 0.45));
                }
                return bars;
            }
            case "typing": {
                double pos = (e / 0.22) % 3;
                int hot = (int)Math.Floor(pos);
                double f = pos - hot;
                double tap = f < 0.35 ? Ease(f / 0.35) : 1 - Ease((f - 0.35) / 0.65);
                for (int i = 0; i < 3; i++) bars[i] = Fam(phase, i == hot ? 0.34 + 0.66 * tap : 0.34);
                return bars;
            }
            case "signal": {
                double beat = e % 1.4;
                Func<double, double> tapAt = delegate(double c) {
                    return Math.Exp(-Math.Pow((beat - c) / 0.07, 2));
                };
                return All(Fam(phase, 0.42 + 0.58 * Math.Min(1, tapAt(0.18) + tapAt(0.48))));
            }
            case "breathe":
                return All(Fam(phase, 0.38 + 0.47 * (0.5 + 0.5 * Math.Cos(e / 3.6 * 2 * Math.PI))));
            case "play": {
                double T = 2.4;
                double ballX = -0.82 + 1.64 * Tri(e / T);
                double ballY = 0.2 + 0.6 * Tri(e / (T / 2) + 0.18);
                double paddleH = 0.5;
                Func<double, double> track = delegate(double lag) {
                    double y = 0.2 + 0.6 * Tri((e + lag) / (T / 2) + 0.18);
                    double center = 0.5 + (y - 0.5) * 0.72;
                    return Clamp(center - paddleH / 2, 0, 1 - paddleH);
                };
                bars[0] = Bar(paddleH, Hex("#a9c6e8"), Hex("#6f9fd8"));
                bars[0].Y = track(-0.14); bars[0].W = 0.55;
                bars[1] = Bar(0.17, Hex("#f79d7c"), Hex("#e05f36"));
                bars[1].Dot = true; bars[1].X = ballX; bars[1].Y = ballY - 0.085;
                bars[2] = Bar(paddleH, Hex("#e6cf9f"), Hex("#dd9426"));
                bars[2].Y = track(0.14); bars[2].W = 0.55;
                return bars;
            }
            default:
                return For("idle", e, false, 0, out opacity);
        }
    }

    public static BarPose[] Blend(BarPose[] a, BarPose[] b, double t) {
        BarPose[] r = new BarPose[3];
        for (int i = 0; i < 3; i++) {
            BarPose x = a[i], y = b[i], o;
            o.H = x.H + (y.H - x.H) * t;
            o.X = x.X + (y.X - x.X) * t;
            o.Y = x.Y + (y.Y - x.Y) * t;
            o.W = x.W + (y.W - x.W) * t;
            o.Dot = t > 0.5 ? y.Dot : x.Dot;
            o.Top = Lerp(x.Top, y.Top, t);
            o.Mid = Lerp(x.Mid, y.Mid, t);
            o.Bot = Lerp(x.Bot, y.Bot, t);
            r[i] = o;
        }
        return r;
    }
}

// Per-pixel alpha so rounded corners stay smooth. Window regions clip
// with hard pixels, which is what made the edges look jagged.
sealed class LayerPainter {
    [StructLayout(LayoutKind.Sequential)] struct POINT { public int X, Y; public POINT(int x, int y) { X = x; Y = y; } }
    [StructLayout(LayoutKind.Sequential)] struct SIZE { public int CX, CY; public SIZE(int x, int y) { CX = x; CY = y; } }
    [StructLayout(LayoutKind.Sequential, Pack = 1)] struct BLENDFUNCTION {
        public byte BlendOp, BlendFlags, SourceConstantAlpha, AlphaFormat;
    }
    [DllImport("user32.dll")] static extern IntPtr GetDC(IntPtr h);
    [DllImport("user32.dll")] static extern int ReleaseDC(IntPtr h, IntPtr dc);
    [DllImport("gdi32.dll")] static extern IntPtr CreateCompatibleDC(IntPtr dc);
    [DllImport("gdi32.dll")] static extern bool DeleteDC(IntPtr dc);
    [DllImport("gdi32.dll")] static extern IntPtr SelectObject(IntPtr dc, IntPtr obj);
    [DllImport("gdi32.dll")] static extern bool DeleteObject(IntPtr obj);
    [DllImport("user32.dll")] static extern bool UpdateLayeredWindow(IntPtr hwnd, IntPtr dst, ref POINT pdst, ref SIZE size, IntPtr src, ref POINT psrc, int key, ref BLENDFUNCTION blend, int flags);

    public Bitmap Frame;
    public void Push(Form form) {
        if (!form.IsHandleCreated || form.Width < 2 || form.Height < 2) return;
        Bitmap bmp = new Bitmap(form.Width, form.Height, PixelFormat.Format32bppArgb);
        form.DrawToBitmap(bmp, new Rectangle(0, 0, form.Width, form.Height));
        SoftKey(bmp);
        if (Frame != null) Frame.Dispose();
        Frame = bmp;
        IntPtr screen = GetDC(IntPtr.Zero);
        IntPtr mem = CreateCompatibleDC(screen);
        IntPtr hbmp = bmp.GetHbitmap(Color.FromArgb(0));
        IntPtr old = SelectObject(mem, hbmp);
        POINT dst = new POINT(form.Left, form.Top);
        POINT src = new POINT(0, 0);
        SIZE size = new SIZE(bmp.Width, bmp.Height);
        BLENDFUNCTION blend = new BLENDFUNCTION();
        blend.BlendOp = 0;
        blend.SourceConstantAlpha = 255;
        blend.AlphaFormat = 1;
        UpdateLayeredWindow(form.Handle, screen, ref dst, ref size, mem, ref src, 0, ref blend, 2);
        SelectObject(mem, old);
        DeleteObject(hbmp);
        DeleteDC(mem);
        ReleaseDC(IntPtr.Zero, screen);
    }

    static void SoftKey(Bitmap bmp) {
        Rectangle rect = new Rectangle(0, 0, bmp.Width, bmp.Height);
        BitmapData data = bmp.LockBits(rect, ImageLockMode.ReadWrite, PixelFormat.Format32bppArgb);
        int bytes = Math.Abs(data.Stride) * bmp.Height;
        byte[] px = new byte[bytes];
        Marshal.Copy(data.Scan0, px, 0, bytes);
        for (int y = 0; y < bmp.Height; y++) {
            int row = y * data.Stride;
            for (int x = 0; x < bmp.Width; x++) {
                int i = row + x * 4;
                int b = px[i], g = px[i + 1], r = px[i + 2];
                int mag = Math.Min(r, b) - g;
                if (r > 220 && b > 220 && g < 40) {
                    px[i] = px[i + 1] = px[i + 2] = px[i + 3] = 0;
                } else if (mag > 28 && r > 160 && b > 160) {
                    int alpha = Math.Max(0, 255 - mag * 2);
                    px[i + 3] = (byte)alpha;
                    if (alpha < 250) {
                        px[i] = (byte)Math.Min(255, b * 255 / Math.Max(1, alpha));
                        px[i + 1] = (byte)Math.Min(255, g * 255 / Math.Max(1, alpha));
                        px[i + 2] = (byte)Math.Min(255, r * 255 / Math.Max(1, alpha));
                    }
                } else {
                    px[i + 3] = 255;
                }
            }
        }
        Marshal.Copy(px, 0, data.Scan0, bytes);
        bmp.UnlockBits(data);
    }

    public bool Hit(int x, int y) {
        if (Frame == null || x < 0 || y < 0 || x >= Frame.Width || y >= Frame.Height) return false;
        return Frame.GetPixel(x, y).A > 24;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct BITMAPINFOHEADER {
        public int biSize, biWidth, biHeight;
        public short biPlanes, biBitCount;
        public int biCompression, biSizeImage, biXPelsPerMeter, biYPelsPerMeter, biClrUsed, biClrImportant;
    }
    [DllImport("gdi32.dll")]
    static extern IntPtr CreateDIBSection(IntPtr hdc, ref BITMAPINFOHEADER bmi, uint usage, out IntPtr bits, IntPtr section, uint offset);

    public static void Premultiply(Bitmap bmp) {
        Rectangle rect = new Rectangle(0, 0, bmp.Width, bmp.Height);
        BitmapData data = bmp.LockBits(rect, ImageLockMode.ReadWrite, PixelFormat.Format32bppArgb);
        int bytes = Math.Abs(data.Stride) * bmp.Height;
        byte[] px = new byte[bytes];
        Marshal.Copy(data.Scan0, px, 0, bytes);
        for (int i = 0; i < bytes; i += 4) {
            int a = px[i + 3];
            if (a == 255) continue;
            px[i] = (byte)(px[i] * a / 255);
            px[i + 1] = (byte)(px[i + 1] * a / 255);
            px[i + 2] = (byte)(px[i + 2] * a / 255);
        }
        Marshal.Copy(px, 0, data.Scan0, bytes);
        bmp.UnlockBits(data);
    }

    public void PushBitmap(Form form, Bitmap bmp) {
        if (!form.IsHandleCreated || bmp.Width < 2 || bmp.Height < 2) return;
        Premultiply(bmp);
        if (Frame != null) Frame.Dispose();
        Frame = (Bitmap)bmp.Clone();
        BITMAPINFOHEADER bi = new BITMAPINFOHEADER();
        bi.biSize = Marshal.SizeOf(typeof(BITMAPINFOHEADER));
        bi.biWidth = bmp.Width;
        bi.biHeight = -bmp.Height;
        bi.biPlanes = 1;
        bi.biBitCount = 32;
        IntPtr bits;
        IntPtr screen = GetDC(IntPtr.Zero);
        IntPtr mem = CreateCompatibleDC(screen);
        IntPtr dib = CreateDIBSection(screen, ref bi, 0, out bits, IntPtr.Zero, 0);
        BitmapData data = bmp.LockBits(new Rectangle(0, 0, bmp.Width, bmp.Height),
            ImageLockMode.ReadOnly, PixelFormat.Format32bppArgb);
        int stride = bmp.Width * 4;
        byte[] row = new byte[stride];
        for (int y = 0; y < bmp.Height; y++) {
            Marshal.Copy(new IntPtr(data.Scan0.ToInt64() + y * data.Stride), row, 0, stride);
            Marshal.Copy(row, 0, new IntPtr(bits.ToInt64() + y * stride), stride);
        }
        bmp.UnlockBits(data);
        IntPtr old = SelectObject(mem, dib);
        POINT dst = new POINT(form.Left, form.Top);
        POINT src = new POINT(0, 0);
        SIZE size = new SIZE(bmp.Width, bmp.Height);
        BLENDFUNCTION blend = new BLENDFUNCTION();
        blend.BlendOp = 0;
        blend.SourceConstantAlpha = 255;
        blend.AlphaFormat = 1;
        UpdateLayeredWindow(form.Handle, screen, ref dst, ref size, mem, ref src, 0, ref blend, 2);
        SelectObject(mem, old);
        DeleteObject(dib);
        DeleteDC(mem);
        ReleaseDC(IntPtr.Zero, screen);
    }
}

sealed class BufPanel : Panel {
    public BufPanel() {
        SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint |
                 ControlStyles.OptimizedDoubleBuffer | ControlStyles.ResizeRedraw |
                 ControlStyles.Opaque, true);
        UpdateStyles();
    }
}

sealed class CapsuleForm : Form {
    [DllImport("user32.dll")] static extern bool SystemParametersInfo(uint a, uint b, ref bool c, uint d);
    [DllImport("user32.dll")] static extern bool SetWindowPos(IntPtr h, IntPtr insert, int x, int y, int cx, int cy, uint flags);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern IntPtr SendMessage(IntPtr h, int msg, IntPtr w, string l);
    static readonly IntPtr TopMostInsert = new IntPtr(-1);
    public static void SetCue(Control box, string text) {
        if (box == null || !box.IsHandleCreated) return;
        SendMessage(box.Handle, 0x1501, (IntPtr)1, text ?? "");
    }

    public readonly Agent Agent = new Agent();
    readonly BufPanel capsule = new BufPanel();
    readonly BufPanel mark = new BufPanel();
    readonly RoundButton mute = new RoundButton();
    readonly RoundButton stop = new RoundButton();
    readonly RoundButton gear = new RoundButton();
    readonly BufPanel textPill = new BufPanel();
    readonly Label status = new Label();
    readonly Label response = new Label();
    readonly BufPanel approval = new BufPanel();
    readonly Label question = new Label();
    readonly RoundButton yes = new RoundButton();
    readonly RoundButton no = new RoundButton();
    readonly System.Windows.Forms.Timer tick = new System.Windows.Forms.Timer();
    readonly System.Windows.Forms.Timer anim = new System.Windows.Forms.Timer();
    readonly NotifyIcon tray = new NotifyIcon();
    readonly LayerPainter layer = new LayerPainter();
    SettingsPill settings;

    BarPose[] shown;
    string phase = "idle";
    string prevPhase = "idle";
    DateTime phaseAt = DateTime.UtcNow;
    DateTime prevAt = DateTime.UtcNow;
    double blend = 1;
    double colorBlend = 0;
    DateTime lastFrame = DateTime.UtcNow;
    double shownOpacity = 1;

    DateTime doneUntil = DateTime.MinValue;
    DateTime speakingUntil = DateTime.MinValue;
    string lastHistory = "";
    string lastNote = "";
    string pendingId = "";
    string responseText = "";
    string flash = "";
    DateTime flashUntil = DateTime.MinValue;
    bool muted = true;
    bool ended = true;
    bool polling;
    bool ready;
    bool dark;
    bool reduce;
    string colorMode = "hybrid";
    string themeMode = "auto";
    string animPref = "auto";
    string micDevice = "";
    public string MicDevice { get { return micDevice ?? ""; } }
    public void RememberMic(string name) {
        micDevice = name ?? "";
        WritePrefs();
    }
    public bool AnimationsOn { get { return !reduce; } }
    public void SetAnimations(bool on) {
        animPref = on ? "on" : "off";
        reduce = !on;
        WritePrefs();
        ApplyTheme();
        RefreshSettings();
    }
    double level;
    bool taskActed;
    int speechPolls;

    public const int CapsuleW = 112;
    public const int CapsuleH = 36;

    public CapsuleForm() {
        Text = "Nimbus";
        FormBorderStyle = FormBorderStyle.None;
        ShowInTaskbar = false;
        TopMost = true;
        BackColor = Color.Black;
        StartPosition = FormStartPosition.Manual;
        AutoScaleMode = AutoScaleMode.None;
        DoubleBuffered = true;
        Font = new Font("Segoe UI", 10f);
        Width = Ui.Px(220);
        Height = Ui.Px(112);
        LoadLook();
        PlaceHome();

        capsule.Paint += PaintCapsule;
        stop.Enabled = false;
        mark.Paint += PaintMark;
        mute.Kind = "mic";
        stop.Kind = "stop";
        gear.Kind = "gear";
        mute.Bare = stop.Bare = gear.Bare = false;
        mute.Click += delegate { ToggleMic(); };
        stop.Click += delegate { CancelTask(); };
        gear.Click += delegate { ToggleSettings(); };
        capsule.Click += delegate {
            if (!dragMoved && phase == "error")
                SetPhase(muted ? "off" : "listening", "");
        };
        capsule.MouseDown += BeginDrag;
        capsule.MouseMove += MoveDrag;
        capsule.MouseUp += EndDrag;
        mark.MouseDown += BeginDrag;
        mark.MouseMove += MoveDrag;
        mark.MouseUp += EndDrag;
        textPill.MouseDown += BeginDrag;
        textPill.MouseMove += MoveDrag;
        textPill.MouseUp += EndDrag;
        status.MouseDown += BeginDrag;
        status.MouseMove += MoveDrag;
        status.MouseUp += EndDrag;
        response.MouseDown += BeginDrag;
        response.MouseMove += MoveDrag;
        response.MouseUp += EndDrag;
        capsule.Cursor = Cursors.SizeAll;
        mark.Cursor = Cursors.SizeAll;
        textPill.Cursor = Cursors.SizeAll;
        status.AutoSize = false;
        status.TextAlign = ContentAlignment.MiddleCenter;
        status.Font = new Font("Segoe UI Semibold", 10f);
        status.UseCompatibleTextRendering = false;
        textPill.Paint += PaintTextPill;
        response.AutoSize = false;
        response.TextAlign = ContentAlignment.MiddleCenter;
        response.Font = new Font("Segoe UI", 9f);
        response.UseCompatibleTextRendering = false;
        textPill.Controls.Add(status);
        textPill.Controls.Add(response);
        approval.Visible = false;
        approval.Paint += PaintApproval;
        question.AutoSize = false;
        question.Font = new Font("Segoe UI Semibold", 9f);
        question.UseCompatibleTextRendering = false;
        yes.Kind = "yes";
        no.Kind = "no";
        yes.Click += delegate { Answer(true); };
        no.Click += delegate { Answer(false); };
        approval.Controls.Add(question);
        mute.Redraw = PushLayer;
        stop.Redraw = PushLayer;
        gear.Redraw = PushLayer;
        yes.Redraw = PushLayer;
        no.Redraw = PushLayer;
        MouseDown += BeginDrag;
        MouseMove += MoveDrag;
        MouseUp += EndDrag;
        Click += delegate {
            if (!dragMoved && phase == "error")
                SetPhase(muted ? "off" : "listening", "");
        };
        Cursor = Cursors.SizeAll;
        MouseLeave += delegate { Hover(null); Cursor = Cursors.SizeAll; };
        LayoutBits();
        ApplyTheme();

        tray.Text = "Nimbus";
        tray.Icon = TrayIcon();
        tray.Visible = true;
        var menu = new ContextMenu();
        menu.MenuItems.Add("Settings", delegate { if (!settingsVisible()) ToggleSettings(); });
        menu.MenuItems.Add("Mute / unmute", delegate { ToggleMic(); });
        menu.MenuItems.Add("Quit", delegate { Close(); });
        tray.ContextMenu = menu;
        tray.DoubleClick += delegate { ToggleSettings(); };
        FormClosed += delegate { tray.Visible = false; Agent.Stop(); };

        tick.Interval = 140;
        tick.Tick += delegate { Poll(); };
        anim.Interval = 16;
        anim.Tick += delegate {
            StepBars();
            RememberBars();
            PushLayer();
        };
        Shown += delegate { Boot(); anim.Start(); PushLayer(); };
    }

    protected override CreateParams CreateParams {
        get {
            CreateParams cp = base.CreateParams;
            cp.ExStyle |= 0x00080000;
            return cp;
        }
    }

    protected override void WndProc(ref Message m) {
        if (m.Msg == 0x0020) {
            Point local = PointToClient(Control.MousePosition);
            Cursor.Current = ButtonAt(local) != null ? Cursors.Hand : Cursors.SizeAll;
            m.Result = (IntPtr)1;
            return;
        }
        base.WndProc(ref m);
    }

    protected override void OnPaint(PaintEventArgs e) {
        PushLayer();
    }

    protected override void OnPaintBackground(PaintEventArgs e) {
    }

    bool settingsVisible() {
        return settings != null && !settings.IsDisposed && settings.Visible;
    }

    static Icon TrayIcon() {
        using (var bmp = new Bitmap(32, 32))
        using (var g = Graphics.FromImage(bmp)) {
            g.SmoothingMode = SmoothingMode.AntiAlias;
            string[][] deep = new string[][] {
                new[]{"#b9c9dc","#7e97b5"}, new[]{"#c2cfbc","#8aa17f"},
                new[]{"#ddd0bf","#ab987c"},
            };
            for (int i = 0; i < 3; i++) {
                int x = 3 + i * 10;
                var rect = new Rectangle(x, 5, 7, 22);
                using (var br = new LinearGradientBrush(rect,
                        Pose.Hex(deep[i][0]), Pose.Hex(deep[i][1]), 90f))
                using (var path = RoundPath(rect, 7))
                    g.FillPath(br, path);
            }
            return Icon.FromHandle(bmp.GetHicon());
        }
    }

    public Color CapsuleBg() { return dark ? Color.FromArgb(46, 48, 58) : Color.FromArgb(255, 252, 247); }
    public Color ControlBg() { return dark ? Color.FromArgb(68, 70, 84) : Color.FromArgb(236, 228, 214); }
    public Color Ink() { return dark ? Color.FromArgb(244, 241, 234) : Color.FromArgb(42, 38, 32); }
    public Color Soft() { return dark ? Color.FromArgb(186, 182, 192) : Color.FromArgb(96, 90, 82); }
    public Color Faint() { return dark ? Color.FromArgb(168, 166, 174) : Color.FromArgb(112, 106, 98); }
    public Color Line() { return dark ? Color.FromArgb(36, 255, 255, 255) : Color.FromArgb(214, 204, 190); }
    public bool Dark { get { return dark; } }
    public string ColorMode { get { return colorMode; } }
    public string ThemeMode { get { return themeMode; } }

    void LoadLook() {
        bool systemDark = false;
        try {
            object v = Registry.GetValue(@"HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize", "AppsUseLightTheme", 1);
            systemDark = Convert.ToInt32(v) == 0;
        } catch { systemDark = false; }
        bool animOn = true;
        SystemParametersInfo(0x1042, 0, ref animOn, 0);
        reduce = !animOn;
        string pref = PrefPath();
        if (File.Exists(pref)) {
            foreach (string line in File.ReadAllLines(pref)) {
                if (line.StartsWith("theme=")) themeMode = line.Substring(6).Trim();
                if (line.StartsWith("color=")) colorMode = line.Substring(6).Trim();
                if (line.StartsWith("anim=")) animPref = line.Substring(5).Trim();
                if (line.StartsWith("device=")) micDevice = line.Substring(7).Trim();
                if (line.StartsWith("pos=")) {
                    string[] xy = line.Substring(4).Trim().Split(',');
                    int px, py;
                    if (xy.Length == 2 && int.TryParse(xy[0], out px) &&
                        int.TryParse(xy[1], out py)) { savedX = px; savedY = py; }
                }
            }
        }
        ResolveLook(systemDark);
    }

    void ResolveLook(bool systemDark) {
        dark = themeMode == "dark" || (themeMode == "auto" && systemDark);
        if (animPref == "on") reduce = false;
        if (animPref == "off") reduce = true;
    }

    bool SystemDark() {
        try {
            object v = Registry.GetValue(
                @"HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
                "AppsUseLightTheme", 1);
            return Convert.ToInt32(v) == 0;
        } catch { return false; }
    }

    public void SaveLook(string theme, string colors) {
        themeMode = theme;
        colorMode = colors;
        WritePrefs();
        ResolveLook(SystemDark());
        double colorTarget = colorMode == "phase" ? 1
            : colorMode == "basic" ? 0
            : (phase == "idle" || phase == "off") ? 0 : 1;
        colorBlend = colorTarget * (dark ? 0.82 : 0.9);
        ApplyTheme();
        RefreshSettings();
    }

    void RefreshSettings() {
        if (settings == null || settings.IsDisposed || !settings.IsHandleCreated) return;
        settings.BeginInvoke(new Action(delegate {
            if (settings != null && !settings.IsDisposed) settings.ApplyTheme();
        }));
    }

    void WritePrefs() {
        Directory.CreateDirectory(Path.GetDirectoryName(PrefPath()));
        string text = "theme=" + themeMode + "\ncolor=" + colorMode + "\nanim=" + animPref + "\n";
        if (!string.IsNullOrEmpty(micDevice)) text += "device=" + micDevice + "\n";
        if (savedX >= 0 && savedY >= 0) text += "pos=" + savedX + "," + savedY + "\n";
        File.WriteAllText(PrefPath(), text);
    }

    string PrefPath() {
        return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), @"Nimbus\look.txt");
    }

    int savedX = -1, savedY = -1;
    void PlaceHome() {
        Rectangle a = Screen.PrimaryScreen.WorkingArea;
        if (savedX >= a.Left && savedY >= a.Top &&
            savedX + Width <= a.Right + Ui.Px(80) &&
            savedY + Height <= a.Bottom - Ui.Px(8)) {
            Left = savedX;
            Top = savedY;
        } else {
            Left = a.Right - Width - Ui.Px(12);
            Top = a.Bottom - Height - Ui.Px(16);
        }
        ClampToWork();
    }

    Point dragOffset;
    bool dragging;
    bool dragMoved;
    int setDx, setDy;
    RoundButton pressed;
    static bool Hits(RoundButton button, Point p) {
        Rectangle hit = button.Bounds;
        hit.Inflate(Ui.Px(6), Ui.Px(6));
        return hit.Contains(p);
    }
    RoundButton ButtonAt(Point p) {
        if (approval.Visible && Hits(yes, p)) return yes;
        if (approval.Visible && Hits(no, p)) return no;
        if (Hits(mute, p)) return mute;
        if (Hits(stop, p)) return stop;
        if (Hits(gear, p)) return gear;
        return null;
    }
    void Hover(RoundButton hit) {
        bool changed = false;
        RoundButton[] all = new RoundButton[] { mute, stop, gear, yes, no };
        for (int i = 0; i < all.Length; i++) {
            bool on = all[i] == hit;
            if (all[i].Hovering != on) { all[i].SetHover(on); changed = true; }
        }
        if (changed) PushLayer();
    }
    void BeginDrag(object s, MouseEventArgs e) {
        if (e.Button != MouseButtons.Left) return;
        Point local = PointToClient(((Control)s).PointToScreen(e.Location));
        pressed = ButtonAt(local);
        if (pressed != null) { Capture = true; return; }
        dragging = true;
        dragMoved = false;
        NoteSettingsOffset();
        dragOffset = local;
        ((Control)s).Capture = true;
    }
    void MoveDrag(object s, MouseEventArgs e) {
        Point local = PointToClient(((Control)s).PointToScreen(e.Location));
        if (!dragging) {
            RoundButton over = ButtonAt(local);
            Hover(over);
            Cursor = over != null ? Cursors.Hand : Cursors.SizeAll;
        }
        if (!dragging) return;
        Point screen = ((Control)s).PointToScreen(e.Location);
        int nx = screen.X - dragOffset.X;
        int ny = screen.Y - dragOffset.Y;
        if (Math.Abs(nx - Left) + Math.Abs(ny - Top) > 3) dragMoved = true;
        MovePair(nx, ny);
    }
    void EndDrag(object s, MouseEventArgs e) {
        Point local = PointToClient(((Control)s).PointToScreen(e.Location));
        if (pressed != null) {
            RoundButton hit = pressed;
            pressed = null;
            Capture = false;
            if (hit.Enabled && hit.Bounds.Contains(local)) hit.PerformClick();
            Hover(ButtonAt(local));
            return;
        }
        if (!dragging) return;
        dragging = false;
        ((Control)s).Capture = false;
        if (settingsVisible()) {
            settings.PlaceAround();
            NoteSettingsOffset();
        }
        if (dragMoved) SavePosition();
    }

    void DrawButton(Graphics g, RoundButton button) {
        var state = g.Save();
        g.TranslateTransform(button.Left, button.Top);
        button.PaintGlyph(g);
        g.Restore(state);
    }
    public void SavePosition() {
        savedX = Left;
        savedY = Top;
        try { WritePrefs(); } catch {}
    }

    public int CapsuleTop() { return capsule.Top; }

    public void ClampToWork() {
        int x = Left, y = Top;
        ClampVisible(ref x, ref y);
        if (Left != x || Top != y) Location = new Point(x, y);
    }

    public void NoteSettingsOffset() {
        if (!settingsVisible()) return;
        setDx = settings.Left - Left;
        setDy = settings.Top - Top;
    }

    Rectangle VisibleLocal() {
        Rectangle box = capsule.Bounds;
        box = Rectangle.Union(box, textPill.Bounds);
        if (approval.Visible) box = Rectangle.Union(box, approval.Bounds);
        return box;
    }

    void ClampVisible(ref int x, ref int y) {
        Rectangle vis = VisibleLocal();
        Rectangle work = Screen.FromPoint(new Point(x + vis.Left + vis.Width / 2,
            y + vis.Top + vis.Height / 2)).WorkingArea;
        int minX = work.Left - vis.Left;
        int maxX = work.Right - vis.Right;
        int minY = work.Top - vis.Top;
        int maxY = work.Bottom - vis.Bottom;
        if (minX <= maxX) x = Math.Max(minX, Math.Min(maxX, x));
        if (minY <= maxY) y = Math.Max(minY, Math.Min(maxY, y));
    }

    bool pairing;
    public void MovePair(int x, int y) {
        if (pairing) return;
        pairing = true;
        PlaceCapsule(x, y);
        FollowSettings();
        pairing = false;
        PushLayer();
    }

    public void MovePairFromSettings(int x, int y, int dx, int dy) {
        if (pairing || settings == null || settings.IsDisposed) return;
        pairing = true;
        int capX = x + dx, capY = y + dy;
        ClampVisible(ref capX, ref capY);
        PlaceCapsule(capX, capY);
        int sx = Left - dx, sy = Top - dy;
        Rectangle work = Screen.FromControl(settings).WorkingArea;
        if (settings.Width <= work.Width)
            sx = Math.Max(work.Left, Math.Min(work.Right - settings.Width, sx));
        if (settings.Height <= work.Height)
            sy = Math.Max(work.Top, Math.Min(work.Bottom - settings.Height, sy));
        if (settings.Left != sx || settings.Top != sy)
            settings.Location = new Point(sx, sy);
        pairing = false;
        PushLayer();
    }

    void FollowSettings() {
        if (!settingsVisible()) return;
        int sx = Left + setDx, sy = Top + setDy;
        Rectangle work = Screen.FromControl(settings).WorkingArea;
        if (settings.Width <= work.Width)
            sx = Math.Max(work.Left, Math.Min(work.Right - settings.Width, sx));
        if (settings.Height <= work.Height)
            sy = Math.Max(work.Top, Math.Min(work.Bottom - settings.Height, sy));
        if (settings.Left != sx || settings.Top != sy)
            settings.Location = new Point(sx, sy);
    }

    void PlaceCapsule(int x, int y) {
        ClampVisible(ref x, ref y);
        if (Left != x || Top != y) Location = new Point(x, y);
    }

    void LayoutBits() {
        int barW = Ui.Px(10), gap = Ui.Px(5), maxH = Ui.Px(28);
        int barsW = barW * 3 + gap * 2;
        int animH = Ui.Px(CapsuleH);
        int animW = Math.Max(Ui.Px(CapsuleW), barsW + Ui.Px(28));
        int pillH = Ui.Px(32);
        int btn = Ui.Px(22);
        int btns = btn * 3 + Ui.Px(6);
        int wordW = 0;
        string[] words = new string[] {
            "Listening", "Hearing", "Thinking", "Working", "Speaking",
            "Waiting", "Muted", "Ready", "Error", "Done" };
        for (int i = 0; i < words.Length; i++)
            wordW = Math.Max(wordW, TextRenderer.MeasureText(words[i], status.Font).Width);
        int pillW = Ui.Px(14) + wordW + Ui.Px(8) + btns + Ui.Px(8);
        int pillY = Height - Ui.Px(6) - pillH;
        int capX = (Width - animW) / 2;
        int capY = pillY - Ui.Px(6) - animH;
        int groupX = (Width - pillW) / 2;
        capsule.SetBounds(capX, capY, animW, animH);
        mark.SetBounds(Ui.Px(18), Ui.Px(8), Ui.Px(46), Ui.Px(32));
        int by = pillY + (pillH - btn) / 2;
        gear.SetBounds(groupX + pillW - Ui.Px(6) - btn, by, btn, btn);
        stop.SetBounds(gear.Left - Ui.Px(2) - btn, by, btn, btn);
        mute.SetBounds(stop.Left - Ui.Px(2) - btn, by, btn, btn);
        approval.SetBounds(groupX, Math.Max(Ui.Px(4), capY - Ui.Px(36)), pillW, Ui.Px(32));
        question.SetBounds(Ui.Px(8), Ui.Px(4), Ui.Px(120), Ui.Px(24));
        yes.SetBounds(groupX + pillW - Ui.Px(76), approval.Top + Ui.Px(4), Ui.Px(36), Ui.Px(24));
        no.SetBounds(groupX + pillW - Ui.Px(36), approval.Top + Ui.Px(4), Ui.Px(32), Ui.Px(24));
        yes.Visible = approval.Visible;
        no.Visible = approval.Visible;
        textPill.SetBounds(groupX, pillY, pillW, pillH);
        PushLayer();
    }

    void PaintTextPill(object s, PaintEventArgs e) {
        DrawKeyed(e.Graphics, textPill, CapsuleBg(), delegate(Graphics g) {
            g.ScaleTransform(Ui.S, Ui.S);
            int pw = (int)(textPill.Width / Ui.S), ph = (int)(textPill.Height / Ui.S);
            using (var path = RoundPath(new Rectangle(0, 0, pw - 1, ph - 1), ph))
            using (var fill = new SolidBrush(CapsuleBg()))
            using (var line = new Pen(Line(), 1.2f)) {
                g.FillPath(fill, path);
                g.DrawPath(line, path);
            }
        });
    }

    void ApplyTheme() {
        BackColor = CapsuleBg();
        capsule.BackColor = Color.Magenta;
        textPill.BackColor = Color.Magenta;
        status.BackColor = CapsuleBg();
        response.BackColor = CapsuleBg();
        textPill.Invalidate();
        mark.BackColor = CapsuleBg();
        approval.BackColor = Color.Magenta;
        status.ForeColor = dark ? Color.FromArgb(236, 232, 224) : Color.FromArgb(48, 44, 38);
        response.ForeColor = Faint();
        question.ForeColor = Ink();
        question.BackColor = CapsuleBg();
        mute.Dark = stop.Dark = gear.Dark = yes.Dark = no.Dark = dark;
        mute.BackColor = stop.BackColor = gear.BackColor = CapsuleBg();
        yes.BackColor = no.BackColor = CapsuleBg();
        ForgetKeyed(capsule);
        ForgetKeyed(textPill);
        ForgetKeyed(approval);
        capsule.Invalidate();
        mute.Invalidate(); stop.Invalidate(); gear.Invalidate();
        yes.Invalidate(); no.Invalidate();
        approval.Invalidate();
        PushLayer();
    }

    void PushLayer() {
        if (!IsHandleCreated || Width < 2 || Height < 2) return;
        using (var bmp = new Bitmap(Width, Height, PixelFormat.Format32bppArgb))
        using (var g = Graphics.FromImage(bmp)) {
            g.Clear(Color.Transparent);
            g.SmoothingMode = SmoothingMode.AntiAlias;
            g.PixelOffsetMode = PixelOffsetMode.HighQuality;
            g.CompositingQuality = CompositingQuality.HighQuality;
            g.TextRenderingHint = TextRenderingHint.AntiAliasGridFit;
            DrawFace(g);
            layer.PushBitmap(this, bmp);
        }
        if (settingsVisible() && settings.IsHandleCreated)
            SetWindowPos(settings.Handle, TopMostInsert, 0, 0, 0, 0, 0x0013);
    }

    void DrawFace(Graphics g) {
        if (approval.Visible) {
            Rectangle ar = approval.Bounds;
            using (var path = RoundPath(new Rectangle(ar.X, ar.Y, ar.Width - 1, ar.Height - 1), ar.Height))
            using (var fill = new SolidBrush(CapsuleBg()))
            using (var line = new Pen(Line(), 1.2f)) {
                g.FillPath(fill, path);
                g.DrawPath(line, path);
            }
            TextRenderer.DrawText(g, question.Text, question.Font,
                new Rectangle(ar.X + Ui.Px(10), ar.Y, Ui.Px(88), ar.Height), Ink(),
                TextFormatFlags.VerticalCenter | TextFormatFlags.EndEllipsis);
        }
        Rectangle cr = capsule.Bounds;
        using (var path = RoundPath(new Rectangle(cr.X, cr.Y, cr.Width - 1, cr.Height - 1), cr.Height))
        using (var fill = new SolidBrush(CapsuleBg()))
        using (var line = new Pen(Line(), 1.2f)) {
            g.FillPath(fill, path);
            g.DrawPath(line, path);
        }
        int barW = Ui.Px(10), gap = Ui.Px(5), maxH = Ui.Px(28);
        int barsW = barW * 3 + gap * 2;
        DrawBars(g, cr.X + (cr.Width - barsW) / 2, cr.Y + (cr.Height - maxH) / 2, barW, gap, maxH);
        if (approval.Visible) {
            DrawButton(g, yes);
            DrawButton(g, no);
        }
        Rectangle pr = textPill.Bounds;
        pr.Inflate(-1, -1);
        FillCapsule(g, pr, CapsuleBg(), Line());
        int textRight = mute.Left - Ui.Px(6);
        RectangleF sr = new RectangleF(pr.X + Ui.Px(14), pr.Y,
            Math.Max(Ui.Px(40), textRight - pr.X - Ui.Px(14)), pr.Height);
        DrawPillText(g, status.Text, status.Font, sr, Ink());
        DrawButton(g, mute);
        DrawButton(g, stop);
        DrawButton(g, gear);
    }

    void FillCapsule(Graphics g, Rectangle r, Color fill, Color line) {
        int d = Math.Max(2, Math.Min(r.Width, r.Height));
        using (var b = new SolidBrush(fill)) {
            g.FillEllipse(b, r.X, r.Y, d, d);
            g.FillEllipse(b, r.Right - d, r.Y, d, d);
            if (r.Width > d)
                g.FillRectangle(b, r.X + d / 2, r.Y, r.Width - d, r.Height);
        }
        using (var p = new Pen(line, 1.15f)) {
            p.StartCap = LineCap.Round;
            p.EndCap = LineCap.Round;
            g.DrawArc(p, r.X, r.Y, d - 1, d - 1, 90, 180);
            g.DrawArc(p, r.Right - d, r.Y, d - 1, d - 1, 270, 180);
            int midL = r.X + d / 2;
            int midR = r.Right - d / 2;
            if (midR > midL) {
                g.DrawLine(p, midL, r.Y, midR, r.Y);
                g.DrawLine(p, midL, r.Bottom - 1, midR, r.Bottom - 1);
            }
        }
    }

    static void DrawPillText(Graphics g, string text, Font font, RectangleF box, Color color) {
        using (var sf = new StringFormat())
        using (var br = new SolidBrush(color)) {
            sf.Alignment = StringAlignment.Near;
            sf.LineAlignment = StringAlignment.Center;
            sf.FormatFlags = StringFormatFlags.NoWrap;
            sf.Trimming = StringTrimming.EllipsisCharacter;
            g.DrawString(text ?? "", font, br, box, sf);
        }
    }

    void DrawBars(Graphics g, int ox, int oy) {
        DrawBars(g, ox, oy, Ui.Px(10), Ui.Px(5), Ui.Px(32));
    }
    void DrawBars(Graphics g, int ox, int oy, int barW, int gap, int maxH) {
        if (shown == null) return;
        for (int i = 0; i < 3; i++) {
            BarPose b = shown[i];
            double hFrac = Pose.Clamp(b.H, 0.05, 1);
            int h = Math.Max(Ui.Px(6), (int)(hFrac * maxH));
            double wFactor = b.Dot ? 1 : b.W * (0.78 + 0.22 * hFrac);
            int w = b.Dot ? h : Math.Max(Ui.Px(5), (int)(barW * wFactor));
            int slotX = i * (barW + gap);
            int x = ox + slotX + (barW - w) / 2 + (int)(b.X * barW);
            int y = oy + maxH - h - (int)(b.Y * maxH);
            if (y < oy) y = oy;
            var rect = new Rectangle(x, y, w, h);
            int alpha = (int)(255 * shownOpacity);
            using (var br = new LinearGradientBrush(rect,
                    Color.FromArgb(alpha, b.Top), Color.FromArgb(alpha, b.Bot), 90f)) {
                var blendStops = new ColorBlend(3);
                blendStops.Colors = new Color[] {
                    Color.FromArgb(alpha, b.Top),
                    Color.FromArgb(alpha, b.Mid),
                    Color.FromArgb(alpha, b.Bot) };
                blendStops.Positions = new float[] { 0f, 0.48f, 1f };
                br.InterpolationColors = blendStops;
                using (var path = RoundPath(rect, Math.Min(w, h)))
                    g.FillPath(br, path);
            }
        }
    }

    void Boot() {
        ThreadPool.QueueUserWorkItem(delegate {
            try {
                Agent.Start();
                var cur = Agent.Local(Dict("action", "current"));
                bool hasModel = cur.ContainsKey("model") && Convert.ToString(cur["model"]).Length > 0;
                if (hasModel) Agent.Local(StartBody());
                BeginInvoke(new Action(delegate {
                    ready = true;
                    muted = !hasModel;
                    SetPhase(hasModel ? "listening" : "idle",
                        hasModel ? "" : "Choose a model");
                    if (!hasModel) ToggleSettings();
                    tick.Start();
                }));
            } catch (Exception ex) {
                string msg = Clip(ex.Message);
                BeginInvoke(new Action(delegate { SetPhase("error", msg); }));
            }
        });
    }

    Dictionary<string, object> StartBody() {
        var body = Dict("action", "start");
        body["device"] = MicDevice;
        return body;
    }

    void Poll() {
        if (!ready || polling) return;
        polling = true;
        ThreadPool.QueueUserWorkItem(delegate {
            try {
                var v = Agent.Local(Dict("action", "poll"));
                BeginInvoke(new Action(delegate { Apply(v); polling = false; }));
            } catch {
                BeginInvoke(new Action(delegate { polling = false; }));
            }
        });
    }

    void Apply(Dictionary<string, object> v) {
        ended = Flag(v, "ended");
        muted = ended || Flag(v, "muted");
        level = Num(v, "level") / 100.0;
        string micKind = muted ? "micoff" : "mic";
        if (mute.Hot != muted || mute.Kind != micKind) {
            mute.Hot = muted;
            mute.Kind = micKind;
            mute.Invalidate();
        }

        if (muted) {
            approval.Visible = false;
            SetPhase("off", "");
            SetStop(false);
            LayoutBits();
            return;
        }

        var pending = v.ContainsKey("pending") ? v["pending"] as Dictionary<string, object> : null;
        if (pending != null) {
            pendingId = Convert.ToString(pending["id"]);
            question.Text = Clip(Convert.ToString(pending["summary"]));
            approval.Visible = true;
            SetPhase("approval", "Waiting for your answer");
            LayoutBits();
            return;
        }
        if (approval.Visible) {
            approval.Visible = false;
            pendingId = "";
        }

        var tasks = v.ContainsKey("tasks") ? v["tasks"] as ArrayList : null;
        if (tasks != null && tasks.Count > 0) {
            var t = tasks[0] as Dictionary<string, object>;
            string step = t != null && t.ContainsKey("step") ? Convert.ToString(t["step"]) : "";
            string name = t != null && t.ContainsKey("name") ? Convert.ToString(t["name"]) : "";
            string next = PhaseForStep(step);
            if (next == "working" && (DateTime.UtcNow - phaseAt).TotalSeconds > 8)
                next = "long";
            if (next == "working" || next == "opening" || next == "typing"
                    || next == "building" || next == "cascade" || next == "play" || next == "long")
                taskActed = true;
            SetPhase(next, ResponseFor(next, name, step));
            SetStop(true, true);
            LayoutBits();
            return;
        }

        SetStop(true, false);

        string histId = "";
        string histStep = "";
        var rows = v.ContainsKey("history") ? v["history"] as ArrayList : null;
        if (rows != null && rows.Count > 0) {
            var item = rows[0] as Dictionary<string, object>;
            if (item != null) {
                histId = Convert.ToString(item["id"]);
                histStep = Convert.ToString(item["step"]);
            }
        }
        if (histId.Length > 0 && histId != lastHistory) {
            lastHistory = histId;
            if (IsError(histStep)) {
                SetPhase("error", Clip(histStep));
                LayoutBits();
                return;
            }
            if (histStep == "Stopped") {
                SetPhase(taskActed ? "done" : "idle", taskActed ? "Stopped" : "");
                doneUntil = DateTime.UtcNow.AddSeconds(taskActed ? 1.2 : 0);
                taskActed = false;
                LayoutBits();
                return;
            }
            SetPhase("done", Past(histStep));
            doneUntil = DateTime.UtcNow.AddSeconds(1.2);
            taskActed = false;
            LayoutBits();
            return;
        }

        if (phase == "error" && !Flag(v, "speech")) { LayoutBits(); return; }
        if (phase == "done" && DateTime.UtcNow < doneUntil) { LayoutBits(); return; }

        string note = v.ContainsKey("note") ? Convert.ToString(v["note"]) : "";
        if (note.Length > 0 && note != lastNote) {
            lastNote = note;
            speakingUntil = DateTime.UtcNow.AddSeconds(
                Math.Min(6, Math.Max(1.2, note.Length / 14.0)));
            responseText = Clip(note);
        }
        if (DateTime.UtcNow < speakingUntil && !Flag(v, "speech")) {
            SetPhase("speaking", responseText);
            LayoutBits();
            return;
        }

        if (Flag(v, "speech")) speechPolls++; else speechPolls = 0;
        bool hearing = speechPolls >= 2 || (phase == "hearing" && speechPolls > 0);
        if (hearing) SetPhase("hearing", "");
        else if (Flag(v, "listening")) SetPhase("listening", "");
        else SetPhase("idle", "");
        LayoutBits();
    }

    string PhaseForStep(string step) {
        string s = (step ?? "").ToLowerInvariant();
        if (s.IndexOf("think") >= 0 || s.IndexOf("start") >= 0 || s.IndexOf("model") >= 0)
            return "thinking";
        if (s.IndexOf("play") >= 0 || s.IndexOf("music") >= 0 || s.IndexOf("video") >= 0
                || s.IndexOf("song") >= 0) return "play";
        if (s.IndexOf("download") >= 0 || s.IndexOf("scan") >= 0 || s.IndexOf("search") >= 0)
            return "cascade";
        if (s.IndexOf("creat") >= 0 || s.IndexOf("build") >= 0 || s.IndexOf("file") >= 0)
            return "building";
        if (s.IndexOf("open") >= 0) return "opening";
        if (s.IndexOf("typ") >= 0 || s.IndexOf("writ") >= 0) return "typing";
        if (s.IndexOf("signal") >= 0 || s.IndexOf("network") >= 0) return "signal";
        if (s.IndexOf("pointer") >= 0 || s.IndexOf("click") >= 0) return "working";
        if (s.IndexOf("read") >= 0 || s.IndexOf("check") >= 0 ||
            s.IndexOf("start") >= 0 || s.IndexOf("think") >= 0) return "thinking";
        return "working";
    }

    string ResponseFor(string next, string name, string step) {
        return "";
    }

    bool IsError(string step) {
        string s = (step ?? "").ToLowerInvariant();
        return s.IndexOf("fail") >= 0 || s.IndexOf("could not") >= 0 ||
               s.IndexOf("refus") >= 0 || s.IndexOf("unavailable") >= 0 ||
               s.IndexOf("didn't") >= 0 || s.IndexOf("error") >= 0;
    }

    string Past(string step) {
        if (step == "Opened") return "Opened the page";
        if (step == "Done") return "Done";
        if (step == "Stopped") return "Stopped";
        return Clip(step);
    }

    void SetPhase(string next, string resp) {
        if (phase != next) {
            prevPhase = phase;
            prevAt = phaseAt;
            bool continuous =
                (phase == "listening" || phase == "hearing") &&
                (next == "listening" || next == "hearing");
            phase = next;
            if (!continuous) {
                phaseAt = DateTime.UtcNow;
                blend = 0;
            }
        }
        string word = DateTime.UtcNow < flashUntil ? flash : StatusWord(phase);
        if (status.Text != word) status.Text = word;
        if (resp != null) responseText = Clip(resp);
        if (response.Text != responseText) response.Text = responseText;
        PushLayer();
    }

    void SetStop(bool on) { SetStop(on, on); }
    void SetStop(bool enabled, bool hot) {
        if (stop.Enabled == enabled && stop.Hot == hot) return;
        stop.Enabled = enabled;
        stop.Hot = hot;
        stop.Invalidate();
        PushLayer();
    }

    string StatusWord(string p) {
        if (p == "off") return "Muted";
        if (p == "idle") return "Ready";
        if (p == "listening") return "Listening";
        if (p == "hearing") return "Hearing";
        if (p == "thinking") return "Thinking";
        if (p == "working" || p == "opening" || p == "typing" || p == "building"
                || p == "cascade" || p == "long" || p == "play") return "Working";
        if (p == "speaking") return "Speaking";
        if (p == "approval") return "Waiting";
        if (p == "done") return "Done";
        if (p == "error") return "Error";
        return "Ready";
    }

    public void Flash(string text) {
        flash = Clip(text);
        flashUntil = DateTime.UtcNow.AddSeconds(1);
        status.Text = flash;
        PushLayer();
    }

    void StepBars() {
        DateTime now = DateTime.UtcNow;
        double dt = Math.Min(0.05, (now - lastFrame).TotalSeconds);
        lastFrame = now;
        double elapsed = (now - phaseAt).TotalSeconds;
        double opacity;
        BarPose[] target = Pose.For(phase, elapsed, reduce, level, out opacity);

        if (blend < 1) {
            blend = Math.Min(1, blend + dt / 0.18);
            double prevOpacity;
            BarPose[] prev = Pose.For(prevPhase,
                (now - prevAt).TotalSeconds, reduce, level, out prevOpacity);
            double t = blend * blend * (3 - 2 * blend);
            target = Pose.Blend(prev, target, t);
            opacity = prevOpacity + (opacity - prevOpacity) * t;
        }

        double colorTarget = colorMode == "basic" ? 0
            : colorMode == "phase" ? 1
            : (phase == "idle" || phase == "off") ? 0 : 1;
        colorBlend += (colorTarget - colorBlend) * Math.Min(1, dt * 8);
        if (colorBlend < 0.99) {
            for (int i = 0; i < 3; i++) {
                target[i].Top = Pose.Lerp(Pose.Hex(Pose.Basic[i][0]), target[i].Top, colorBlend);
                target[i].Mid = Pose.Lerp(Pose.Hex(Pose.Basic[i][1]), target[i].Mid, colorBlend);
                target[i].Bot = Pose.Lerp(Pose.Hex(Pose.Basic[i][2]), target[i].Bot, colorBlend);
            }
        }
        shown = target;
        shownOpacity = opacity;
    }

    BarPose[] painted;
    double paintedOpacity = -1;
    bool BarsMoved() {
        if (shown == null) return false;
        if (painted == null || Math.Abs(paintedOpacity - shownOpacity) > 0.004) return true;
        for (int i = 0; i < 3; i++) {
            if (Math.Abs(painted[i].H - shown[i].H) > 0.004) return true;
            if (Math.Abs(painted[i].W - shown[i].W) > 0.004) return true;
            if (Math.Abs(painted[i].X - shown[i].X) > 0.004) return true;
            if (Math.Abs(painted[i].Y - shown[i].Y) > 0.004) return true;
            if (painted[i].Dot != shown[i].Dot) return true;
            if (painted[i].Top.ToArgb() != shown[i].Top.ToArgb()) return true;
            if (painted[i].Bot.ToArgb() != shown[i].Bot.ToArgb()) return true;
        }
        return false;
    }
    void RememberBars() {
        painted = new BarPose[3];
        for (int i = 0; i < 3; i++) painted[i] = shown[i];
        paintedOpacity = shownOpacity;
    }

    void PaintCapsule(object s, PaintEventArgs e) {
        DrawKeyed(e.Graphics, capsule, CapsuleBg(), delegate(Graphics g) {
            g.ScaleTransform(Ui.S, Ui.S);
            using (var path = RoundPath(new Rectangle(0, 0, CapsuleW - 1, CapsuleH - 1), CapsuleH))
            using (var fill = new SolidBrush(CapsuleBg()))
            using (var line = new Pen(Line(), 1.2f)) {
                g.FillPath(fill, path);
                g.DrawPath(line, path);
            }
        });
    }

    void PaintApproval(object s, PaintEventArgs e) {
        DrawKeyed(e.Graphics, approval, CapsuleBg(), delegate(Graphics g) {
            g.ScaleTransform(Ui.S, Ui.S);
            using (var path = RoundPath(new Rectangle(0, 0, CapsuleW - 1, 31), 16))
            using (var fill = new SolidBrush(CapsuleBg()))
            using (var line = new Pen(Line(), 1.2f)) {
                g.FillPath(fill, path);
                g.DrawPath(line, path);
            }
        });
    }

    void PaintMark(object s, PaintEventArgs e) {
        e.Graphics.ScaleTransform(Ui.S, Ui.S);
        e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
        e.Graphics.PixelOffsetMode = PixelOffsetMode.HighQuality;
        e.Graphics.Clear(CapsuleBg());
        if (shown == null) return;
        int maxH = 32, barW = 10, gap = 5;
        for (int i = 0; i < 3; i++) {
            BarPose b = shown[i];
            double hFrac = Pose.Clamp(b.H, 0.05, 1);
            int h = Math.Max(6, (int)(hFrac * maxH));
            double wFactor = b.Dot ? 1 : b.W * (0.78 + 0.22 * hFrac);
            int w = b.Dot ? h : Math.Max(5, (int)(barW * wFactor));
            int slotX = i * (barW + gap);
            int x = slotX + (barW - w) / 2 + (int)(b.X * barW);
            int y = 32 - h - (int)(b.Y * maxH);
            if (y < 0) y = 0;
            var rect = new Rectangle(x, y, w, h);
            int alpha = (int)(255 * shownOpacity);
            using (var br = new LinearGradientBrush(rect,
                    Color.FromArgb(alpha, b.Top), Color.FromArgb(alpha, b.Bot), 90f)) {
                var blendStops = new ColorBlend(3);
                blendStops.Colors = new Color[] {
                    Color.FromArgb(alpha, b.Top),
                    Color.FromArgb(alpha, b.Mid),
                    Color.FromArgb(alpha, b.Bot) };
                blendStops.Positions = new float[] { 0f, 0.48f, 1f };
                br.InterpolationColors = blendStops;
                using (var path = RoundPath(rect, Math.Min(w, h)))
                    e.Graphics.FillPath(br, path);
            }
        }
    }

    public static GraphicsPath RoundPath(Rectangle r, int radius) {
        var path = new GraphicsPath();
        int d = Math.Max(2, Math.Min(radius, Math.Min(r.Width, r.Height)));
        path.AddArc(r.X, r.Y, d, d, 180, 90);
        path.AddArc(r.Right - d, r.Y, d, d, 270, 90);
        path.AddArc(r.Right - d, r.Bottom - d, d, d, 0, 90);
        path.AddArc(r.X, r.Bottom - d, d, d, 90, 90);
        path.CloseFigure();
        return path;
    }

    // Anti-aliased edges blend with the magenta key and leave a pink fringe.
    // Snap those fringe pixels to the key or to the fill so the corner stays clean.
    static readonly Dictionary<Control, Bitmap> keyedFaces = new Dictionary<Control, Bitmap>();
    static readonly Dictionary<Control, int> keyedStamps = new Dictionary<Control, int>();

    public static void DrawKeyed(Graphics dest, Control c, Color fill, Action<Graphics> draw) {
        int w = Math.Max(1, c.Width), h = Math.Max(1, c.Height);
        int stamp = w * 397 ^ h * 17 ^ fill.ToArgb() ^ Ui.S.GetHashCode();
        Bitmap face;
        int old;
        if (!keyedFaces.TryGetValue(c, out face) || face == null ||
            !keyedStamps.TryGetValue(c, out old) || old != stamp ||
            face.Width != w || face.Height != h) {
            if (face != null) face.Dispose();
            face = new Bitmap(w, h, PixelFormat.Format32bppArgb);
            using (var g = Graphics.FromImage(face)) {
                g.Clear(Color.Magenta);
                g.SmoothingMode = SmoothingMode.AntiAlias;
                g.PixelOffsetMode = PixelOffsetMode.HighQuality;
                draw(g);
            }
            SnapFringe(face, fill);
            keyedFaces[c] = face;
            keyedStamps[c] = stamp;
        }
        dest.DrawImageUnscaled(face, 0, 0);
    }

    public static void ForgetKeyed(Control c) {
        Bitmap face;
        if (c != null && keyedFaces.TryGetValue(c, out face)) {
            if (face != null) face.Dispose();
            keyedFaces.Remove(c);
            keyedStamps.Remove(c);
        }
    }

    public static void SnapFringe(Bitmap bmp, Color fill) {
        Rectangle rect = new Rectangle(0, 0, bmp.Width, bmp.Height);
        BitmapData data = bmp.LockBits(rect, ImageLockMode.ReadWrite, PixelFormat.Format32bppArgb);
        int bytes = Math.Abs(data.Stride) * bmp.Height;
        byte[] px = new byte[bytes];
        Marshal.Copy(data.Scan0, px, 0, bytes);
        for (int y = 0; y < bmp.Height; y++) {
            int row = y * data.Stride;
            for (int x = 0; x < bmp.Width; x++) {
                int i = row + x * 4;
                int b = px[i], gch = px[i + 1], r = px[i + 2];
                int mag = Math.Min(r, b) - gch;
                if (r > 210 && b > 210 && gch < 50) {
                    px[i] = 255; px[i + 1] = 0; px[i + 2] = 255;
                } else if (mag > 18 && r > 150 && b > 150) {
                    if (mag > 70) {
                        px[i] = 255; px[i + 1] = 0; px[i + 2] = 255;
                    } else {
                        px[i] = fill.B; px[i + 1] = fill.G; px[i + 2] = fill.R;
                    }
                }
            }
        }
        Marshal.Copy(px, 0, data.Scan0, bytes);
        bmp.UnlockBits(data);
    }

    void ToggleMic() {
        if (phase == "error") SetPhase(muted ? "off" : "listening", "");
        ThreadPool.QueueUserWorkItem(delegate {
            try {
                if (ended) Agent.Local(StartBody());
                else {
                    var body = Dict("action", "mute");
                    body["muted"] = !muted;
                    Agent.Local(body);
                }
            } catch (Exception ex) {
                string msg = Clip(ex.Message);
                BeginInvoke(new Action(delegate { SetPhase("error", msg); }));
            }
        });
    }

    void CancelTask() {
        ThreadPool.QueueUserWorkItem(delegate {
            try {
                Agent.Local(Dict("action", "stop"));
                BeginInvoke(new Action(delegate {
                    muted = true;
                    ended = false;
                    taskActed = false;
                    SetPhase("off", "");
                    SetStop(false);
                }));
            } catch (Exception ex) {
                string msg = Clip(ex.Message);
                BeginInvoke(new Action(delegate { SetPhase("error", msg); }));
            }
        });
    }

    void Answer(bool ok) {
        if (pendingId.Length == 0) return;
        string id = pendingId;
        ThreadPool.QueueUserWorkItem(delegate {
            try {
                var body = Dict("action", "answer");
                body["id"] = id;
                body["yes"] = ok;
                Agent.Local(body);
            } catch {}
        });
    }

    void ToggleSettings() {
        if (settings == null || settings.IsDisposed) settings = new SettingsPill(this);
        if (settings.Visible) settings.Hide();
        else {
            settings.Show();
            settings.ResetSide();
            settings.PlaceAround();
            NoteSettingsOffset();
            settings.Activate();
            settings.BringToFront();
        }
        gear.SetHot(settings.Visible);
    }

    public void SettingsClosed() {
        gear.SetHot(false);
    }

    public static Dictionary<string, object> Dict(string key, object value) {
        var d = new Dictionary<string, object>();
        d[key] = value;
        return d;
    }
    public static bool Flag(Dictionary<string, object> v, string key) {
        if (!v.ContainsKey(key) || v[key] == null) return false;
        if (v[key] is bool) return (bool)v[key];
        return Convert.ToString(v[key]) == "True";
    }
    static int Num(Dictionary<string, object> v, string key) {
        if (!v.ContainsKey(key) || v[key] == null) return 0;
        int n;
        if (int.TryParse(Convert.ToString(v[key]), out n)) return n;
        double d;
        return double.TryParse(Convert.ToString(v[key]), out d) ? (int)(d * 100) : 0;
    }
    public static string Clip(string text) {
        text = (text ?? "").Trim();
        if (text.Length <= 40) return text;
        return text.Substring(0, 39).Trim() + "…";
    }
}

static class Glyphs {
    static readonly Dictionary<string, Image> cache = new Dictionary<string, Image>();
    public static string NameFor(string kind) {
        if (kind == "mic" || kind == "voice") return "mic";
        if (kind == "micoff") return "mic_off";
        if (kind == "stop") return "stop";
        if (kind == "gear") return "settings";
        if (kind == "close") return "close";
        if (kind == "models") return "dns";
        if (kind == "safety") return "verified";
        if (kind == "appearance") return "palette";
        if (kind == "doctor") return "build";
        if (kind == "about") return "info";
        if (kind == "eye") return "visibility";
        if (kind == "eyeoff") return "visibility_off";
        return null;
    }
    public static Image Get(string name) {
        Image img;
        if (cache.TryGetValue(name, out img)) return img;
        img = Load(name);
        cache[name] = img;
        return img;
    }
    static Image Load(string name) {
        string file = name + ".png";
        try {
            var stream = typeof(Glyphs).Assembly.GetManifestResourceStream(file);
            if (stream != null)
                using (stream)
                    return new Bitmap(stream);
        } catch {}
        string[] roots = new string[] {
            AppDomain.CurrentDomain.BaseDirectory,
            Path.Combine(AppDomain.CurrentDomain.BaseDirectory, ".."),
            Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "..", "..")
        };
        for (int i = 0; i < roots.Length; i++) {
            string path = Path.GetFullPath(Path.Combine(roots[i], "icons", file));
            if (File.Exists(path)) {
                try { return Image.FromFile(path); } catch {}
            }
            path = Path.GetFullPath(Path.Combine(roots[i], "shell", "icons", file));
            if (File.Exists(path)) {
                try { return Image.FromFile(path); } catch {}
            }
        }
        return null;
    }
    public static bool Draw(Graphics g, string kind, int width, int height, Color ink, double angle) {
        string name = NameFor(kind);
        if (name == null) return false;
        Image img = Get(name);
        if (img == null) return false;
        int pad = Math.Max(2, (int)Math.Round(Math.Min(width, height) * 0.14));
        var dest = new Rectangle(pad, pad, Math.Max(1, width - pad * 2), Math.Max(1, height - pad * 2));
        int srcPad = Math.Max(1, (int)Math.Round(img.Width * 0.08));
        var state = g.Save();
        if (kind == "gear" && Math.Abs(angle) > 0.4) {
            g.TranslateTransform(width / 2f, height / 2f);
            g.RotateTransform((float)angle);
            g.TranslateTransform(-width / 2f, -height / 2f);
        }
        using (var ia = new ImageAttributes()) {
            float r = ink.R / 255f, gv = ink.G / 255f, b = ink.B / 255f;
            ia.SetColorMatrix(new ColorMatrix(new float[][] {
                new float[] { 0, 0, 0, 0, 0 },
                new float[] { 0, 0, 0, 0, 0 },
                new float[] { 0, 0, 0, 0, 0 },
                new float[] { 0, 0, 0, 1, 0 },
                new float[] { r, gv, b, 0, 1 }
            }));
            g.InterpolationMode = InterpolationMode.HighQualityBicubic;
            g.PixelOffsetMode = PixelOffsetMode.HighQuality;
            g.DrawImage(img, dest, srcPad, srcPad, img.Width - srcPad * 2, img.Height - srcPad * 2,
                GraphicsUnit.Pixel, ia);
        }
        g.Restore(state);
        return true;
    }
}

sealed class RoundButton : Button {
    public string Kind = "mic";
    public bool Dark;
    public bool Hot;
    public bool Chosen;
    public bool Bare;
    public bool Hovering;
    public Action Redraw;
    bool hover;
    double angle;
    readonly System.Windows.Forms.Timer spin = new System.Windows.Forms.Timer();
    public RoundButton() {
        FlatStyle = FlatStyle.Flat;
        FlatAppearance.BorderSize = 0;
        FlatAppearance.MouseOverBackColor = Color.Transparent;
        FlatAppearance.MouseDownBackColor = Color.Transparent;
        SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint |
                 ControlStyles.OptimizedDoubleBuffer, true);
        Cursor = Cursors.Hand;
        TabStop = false;
        spin.Interval = 16;
        spin.Tick += delegate {
            double target = Kind == "gear" ? (Hot ? 90 : hover ? 40 : 0) : 0;
            double diff = target - angle;
            if (Math.Abs(diff) < 0.6) { angle = target; spin.Stop(); }
            else angle += diff * 0.16;
            Invalidate();
            if (Redraw != null) Redraw();
        };
    }
    void KickSpin() { if (Kind == "gear" && !spin.Enabled) spin.Start(); }
    public void SetHover(bool on) { hover = on; Hovering = on; KickSpin(); }
    public void SetHot(bool hot) { Hot = hot; KickSpin(); Invalidate(); if (Redraw != null) Redraw(); }
    public void PaintGlyph(Graphics g) {
        var state = g.Save();
        g.SmoothingMode = SmoothingMode.AntiAlias;
        g.PixelOffsetMode = PixelOffsetMode.HighQuality;
        int Width = Math.Max(1, base.Width);
        int Height = Math.Max(1, base.Height);
        Color bg = Dark ? Color.FromArgb(76, 78, 92) : Color.FromArgb(240, 235, 224);
        if (Chosen) bg = Dark ? Color.FromArgb(92, 94, 110) : Color.White;
        if (Hot && Kind == "micoff") bg = Dark ? Color.FromArgb(84, 48, 46) : Color.FromArgb(247, 227, 224);
        if (Hot && Kind == "stop") bg = Dark ? Color.FromArgb(87, 58, 42) : Color.FromArgb(248, 233, 221);
        if (Hot && Kind == "gear") bg = Dark ? Color.FromArgb(88, 90, 104) : Color.FromArgb(238, 232, 220);
        if (hover && Enabled) bg = Pose.Lerp(bg, Dark ? Color.White : Color.FromArgb(120, 110, 95), 0.08);
        if (!Enabled) bg = Color.FromArgb(120, bg);
        using (var b = new SolidBrush(bg)) g.FillEllipse(b, 1, 1, Width - 3, Height - 3);
        using (var rim = new Pen(Color.FromArgb(90, 255, 255, 255), 1.2f))
            g.DrawArc(rim, 2, 2, Width - 5, Height - 5, 200, 140);
        Color ink = Dark ? Color.FromArgb(216, 216, 216) : Color.FromArgb(92, 92, 92);
        if (Hot && Kind == "stop") ink = Color.FromArgb(224, 95, 54);
        if (!Enabled) ink = Color.FromArgb(110, ink);
        if (Kind == "yes" || Kind == "no") {
            TextRenderer.DrawText(g, Kind == "yes" ? "Yes" : "No",
                new Font("Segoe UI Semibold", 9f),
                new Rectangle(0, 0, Width, Height), ink,
                TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter);
        } else {
            Glyphs.Draw(g, Kind, Width, Height, ink, angle);
        }
        g.Restore(state);
    }
    protected override void OnMouseEnter(EventArgs e) { hover = true; KickSpin(); Invalidate(); }
    protected override void OnMouseLeave(EventArgs e) { hover = false; KickSpin(); Invalidate(); }
    protected override void OnPaint(PaintEventArgs e) {
        var g = e.Graphics;
        g.SmoothingMode = SmoothingMode.AntiAlias;
        g.PixelOffsetMode = PixelOffsetMode.HighQuality;
        Color under = Parent == null ? BackColor : Parent.BackColor;
        if (under.R > 250 && under.G < 8 && under.B > 250)
            under = BackColor.R > 250 && BackColor.G < 8 && BackColor.B > 250
                ? (Dark ? Color.FromArgb(46, 48, 58) : Color.FromArgb(255, 252, 247))
                : BackColor;
        g.ResetTransform();
        g.Clear(under);
        PaintGlyph(g);
    }
}

sealed class PillButton : Button {
    public bool Dark;
    public bool Active;
    public string Role = "choice";
    public PillButton() {
        FlatStyle = FlatStyle.Flat;
        FlatAppearance.BorderSize = 0;
        FlatAppearance.MouseOverBackColor = Color.Transparent;
        FlatAppearance.MouseDownBackColor = Color.Transparent;
        SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint |
                 ControlStyles.OptimizedDoubleBuffer, true);
        Cursor = Cursors.Hand;
        TabStop = false;
        Font = new Font("Segoe UI", 9.5f);
    }
    protected override void OnMouseDown(MouseEventArgs e) {
        if (e.Button == MouseButtons.Left) {
            PerformClick();
            return;
        }
        base.OnMouseDown(e);
    }
    protected override void OnPaint(PaintEventArgs e) {
        var g = e.Graphics;
        g.SmoothingMode = SmoothingMode.AntiAlias;
        g.PixelOffsetMode = PixelOffsetMode.HighQuality;
        int Width = Math.Max(1, base.Width);
        int Height = Math.Max(1, base.Height);
        Color under = Parent == null ? BackColor : Parent.BackColor;
        if (under.R > 250 && under.G < 8 && under.B > 250)
            under = BackColor.R > 250 && BackColor.G < 8 && BackColor.B > 250
                ? (Dark ? Color.FromArgb(46, 48, 58) : Color.FromArgb(255, 252, 247))
                : BackColor;
        g.Clear(under);
        bool primary = Role == "primary";
        bool chosen = Role == "choice" && Active;
        Color bg = primary
            ? (Dark ? Color.FromArgb(232, 228, 220) : Color.FromArgb(42, 38, 32))
            : chosen
                ? (Dark ? Color.FromArgb(78, 82, 96) : Color.White)
                : (Dark ? Color.FromArgb(62, 64, 76) : Color.FromArgb(236, 228, 214));
        using (var path = CapsuleForm.RoundPath(new Rectangle(1, 1, Width - 3, Height - 3), Height))
        using (var b = new SolidBrush(bg)) {
            g.FillPath(b, path);
            if (chosen)
                using (var line = new Pen(Dark ? Color.FromArgb(50, 255, 255, 255)
                        : Color.FromArgb(206, 194, 176)))
                    g.DrawPath(line, path);
        }
        Color ink = primary
            ? (Dark ? Color.FromArgb(36, 32, 28) : Color.FromArgb(255, 252, 247))
            : chosen
                ? (Dark ? Color.FromArgb(246, 243, 236) : Color.FromArgb(36, 32, 28))
                : (Dark ? Color.FromArgb(196, 192, 200) : Color.FromArgb(78, 72, 64));
        using (var f = new Font("Segoe UI Semibold", 9f))
            TextRenderer.DrawText(g, Text, f, new Rectangle(0, 0, Width, Height), ink,
                TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter);
    }
}

sealed class PillDropDown : Control {
    public bool Dark;
    public bool SheetOpen;
    public readonly List<string> Items = new List<string>();
    public string Selected = "";
    public event EventHandler Changed;
    public Action OnOpen;
    public PillDropDown() {
        SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint |
                 ControlStyles.OptimizedDoubleBuffer, true);
        Cursor = Cursors.Hand;
        Font = new Font("Segoe UI Semibold", 10f);
    }
    public void RaiseChanged() {
        if (Changed != null) Changed(this, EventArgs.Empty);
    }
    protected override void OnMouseDown(MouseEventArgs e) {
        base.OnMouseDown(e);
        if (e.Button == MouseButtons.Left && OnOpen != null) OnOpen();
    }
    protected override void OnPaint(PaintEventArgs e) {
        var g = e.Graphics;
        g.SmoothingMode = SmoothingMode.AntiAlias;
        g.PixelOffsetMode = PixelOffsetMode.HighQuality;
        int Width = Math.Max(1, base.Width);
        int Height = Math.Max(1, base.Height);
        Color under = Parent == null ? BackColor : Parent.BackColor;
        if (under.R > 250 && under.G < 8 && under.B > 250)
            under = BackColor.R > 250 && BackColor.G < 8 && BackColor.B > 250
                ? (Dark ? Color.FromArgb(46, 48, 58) : Color.FromArgb(255, 252, 247))
                : BackColor;
        g.Clear(under);
        Color bg = Dark ? Color.FromArgb(62, 64, 76) : Color.White;
        using (var path = CapsuleForm.RoundPath(new Rectangle(1, 1, Width - 3, Height - 3), Height))
        using (var b = new SolidBrush(bg)) {
            g.FillPath(b, path);
            using (var line = new Pen(Dark ? Color.FromArgb(70, 255, 255, 255)
                    : Color.FromArgb(214, 204, 190)))
                g.DrawPath(line, path);
        }
        Color ink = Dark ? Color.FromArgb(244, 241, 234) : Color.FromArgb(42, 38, 32);
        TextRenderer.DrawText(g, Selected.Length > 0 ? Selected : "Select", Font,
            new Rectangle(Ui.Px(12), 0, Width - Ui.Px(40), Height), ink,
            TextFormatFlags.VerticalCenter | TextFormatFlags.EndEllipsis);
        int cx = Width - Ui.Px(18), cy = Height / 2;
        using (var fill = new SolidBrush(ink)) {
            Point[] tri = SheetOpen
                ? new Point[] { new Point(cx - 5, cy + 3), new Point(cx + 5, cy + 3), new Point(cx, cy - 4) }
                : new Point[] { new Point(cx - 5, cy - 3), new Point(cx + 5, cy - 3), new Point(cx, cy + 4) };
            g.FillPolygon(fill, tri);
        }
    }
}

sealed class MenuRow : Control {
    public bool Dark;
    public bool Active;
    bool hover;
    public MenuRow() {
        SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint |
                 ControlStyles.OptimizedDoubleBuffer, true);
        Cursor = Cursors.Hand;
        Font = new Font("Segoe UI", 10f);
    }
    public void Fire() { OnClick(EventArgs.Empty); }
    protected override void OnMouseEnter(EventArgs e) { hover = true; Invalidate(); }
    protected override void OnMouseLeave(EventArgs e) { hover = false; Invalidate(); }
    protected override void OnPaint(PaintEventArgs e) {
        var g = e.Graphics;
        g.SmoothingMode = SmoothingMode.AntiAlias;
        g.PixelOffsetMode = PixelOffsetMode.HighQuality;
        int Width = Math.Max(1, base.Width);
        int Height = Math.Max(1, base.Height);
        Color under = Parent == null ? BackColor : Parent.BackColor;
        if (under.R > 250 && under.G < 8 && under.B > 250)
            under = BackColor.R > 250 && BackColor.G < 8 && BackColor.B > 250
                ? (Dark ? Color.FromArgb(46, 48, 58) : Color.FromArgb(255, 252, 247))
                : BackColor;
        Color list = Dark ? Color.FromArgb(54, 56, 68) : Color.White;
        g.Clear(list);
        if (Active || hover) {
            Color bg = Active
                ? (Dark ? Color.FromArgb(70, 72, 86) : Color.FromArgb(245, 238, 226))
                : (Dark ? Color.FromArgb(62, 64, 76) : Color.FromArgb(250, 246, 238));
            using (var path = CapsuleForm.RoundPath(new Rectangle(4, 2, Width - 8, Height - 4), Ui.Px(8)))
            using (var b = new SolidBrush(bg))
                g.FillPath(b, path);
        }
        Color ink = Dark ? Color.FromArgb(244, 241, 234) : Color.FromArgb(42, 38, 32);
        using (var f = new Font("Segoe UI Semibold", 9.5f))
            TextRenderer.DrawText(g, Text, f, new Rectangle(Ui.Px(12), 0, Width - Ui.Px(36), Height), ink,
                TextFormatFlags.VerticalCenter | TextFormatFlags.EndEllipsis);
        if (Active) {
            using (var p = new Pen(ink, 1.6f)) {
                p.StartCap = LineCap.Round; p.EndCap = LineCap.Round;
                int cx = Width - Ui.Px(14), cy = Height / 2;
                g.DrawLine(p, cx - 4, cy, cx - 1, cy + 3);
                g.DrawLine(p, cx - 1, cy + 3, cx + 4, cy - 3);
            }
        }
    }
}

sealed class DropList : Panel {
    public bool Dark;
    public DropList() {
        SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint |
                 ControlStyles.OptimizedDoubleBuffer | ControlStyles.ResizeRedraw, true);
        TabStop = false;
    }
    protected override void OnPaintBackground(PaintEventArgs e) { }
    protected override void OnPaint(PaintEventArgs e) {
        var g = e.Graphics;
        g.SmoothingMode = SmoothingMode.AntiAlias;
        g.PixelOffsetMode = PixelOffsetMode.HighQuality;
        Color cream = Parent == null ? BackColor : Parent.BackColor;
        g.Clear(cream);
        Color fill = Dark ? Color.FromArgb(54, 56, 68) : Color.White;
        using (var path = CapsuleForm.RoundPath(new Rectangle(0, 0, Width - 1, Height - 1), Ui.Px(16)))
        using (var b = new SolidBrush(fill))
        using (var line = new Pen(Dark ? Color.FromArgb(70, 255, 255, 255)
                : Color.FromArgb(214, 204, 190))) {
            g.FillPath(b, path);
            g.DrawPath(line, path);
        }
    }
}

sealed class SettingsPill : Form {
    readonly CapsuleForm owner;
    readonly Panel body = new Panel();
    readonly Panel inner = new Panel();
    readonly Label title = new Label();
    readonly Panel brand = new Panel();
    readonly RoundButton close = new RoundButton();
    readonly PillDropDown provider = new PillDropDown();
    readonly PillDropDown model = new PillDropDown();
    readonly PillDropDown mic = new PillDropDown();
    readonly TextBox key = new TextBox();
    readonly TextBox code = new TextBox();
    readonly TextBox server = new TextBox();
    readonly RoundButton eye = new RoundButton();
    readonly PillButton signIn = new PillButton();
    readonly Label notice = new Label();
    bool keyVisible;
    bool hasKey;
    bool codeWaiting;
    string chatgptEmail = "";
    string claudeEmail = "";
    readonly DropList sheetList = new DropList();
    readonly List<RoundButton> navs = new List<RoundButton>();
    string section = "Models";
    readonly string[] tabs = new string[] { "Models", "Voice", "Safety", "Appearance", "Doctor" };
    readonly string[] tabKinds = new string[] { "models", "voice", "safety", "appearance", "doctor" };
    PillDropDown sheetField;
    int sheetScroll;

    protected override CreateParams CreateParams {
        get {
            CreateParams cp = base.CreateParams;
            cp.Style |= 0x02000000;
            return cp;
        }
    }

    public SettingsPill(CapsuleForm owner) {
        this.owner = owner;
        FormBorderStyle = FormBorderStyle.None;
        ShowInTaskbar = false;
        TopMost = true;
        StartPosition = FormStartPosition.Manual;
        AutoScaleMode = AutoScaleMode.None;
        AutoScroll = false;
        BackColor = owner.CapsuleBg();
        Width = Ui.Px(328);
        Height = Ui.Px(360);
        Font = new Font("Segoe UI", 10f);

        int pad = Ui.Px(18);
        int nav = Ui.Px(34);
        brand.SetBounds(pad, pad, Ui.Px(36), Ui.Px(22));
        brand.Paint += PaintBrand;
        title.Text = "Settings";
        title.Font = new Font("Segoe UI Semibold", 13f);
        title.UseCompatibleTextRendering = false;
        title.AutoSize = false;
        title.SetBounds(pad + Ui.Px(44), pad, Ui.Px(160), Ui.Px(22));
        close.Kind = "close";
        close.SetBounds(Width - pad - Ui.Px(24), pad, Ui.Px(24), Ui.Px(24));
        close.Click += delegate { Hide(); owner.SettingsClosed(); };
        eye.Kind = "eye";
        eye.Click += delegate {
            keyVisible = !keyVisible;
            key.UseSystemPasswordChar = !keyVisible;
            eye.Kind = keyVisible ? "eyeoff" : "eye";
            eye.Invalidate();
        };

        int navY = pad + Ui.Px(40);
        for (int i = 0; i < tabs.Length; i++) {
            var b = new RoundButton();
            b.Kind = tabKinds[i];
            b.Tag = tabs[i];
            b.SetBounds(pad, navY + i * (nav + Ui.Px(8)), nav, nav);
            b.MouseDown += NavDown;
            navs.Add(b);
            Controls.Add(b);
        }

        int contentX = pad + nav + Ui.Px(12);
        body.SetBounds(contentX, navY, Width - contentX - pad, Height - navY - pad);
        body.AutoScroll = false;
        inner.SetBounds(0, 0, body.Width, body.Height);
        body.Controls.Add(inner);
        sheetList.MouseWheel += ScrollList;

        sheetList.Visible = false;
        Controls.Add(brand);
        Controls.Add(title);
        Controls.Add(close);
        Controls.Add(body);
        Controls.Add(sheetList);
        body.BringToFront();
        foreach (RoundButton b in navs) b.BringToFront();
        close.BringToFront();
        brand.BringToFront();
        title.BringToFront();
        sheetList.BringToFront();
        close.MouseDown += delegate(object s, MouseEventArgs e) {
            if (e.Button == MouseButtons.Left) {
                Hide();
                owner.SettingsClosed();
            }
        };
        ApplyShape();
        Resize += delegate { ApplyShape(); };
        MouseDown += BeginMove;
        MouseMove += MoveSelf;
        MouseUp += EndMove;
        brand.MouseDown += BeginMove;
        brand.MouseMove += MoveSelf;
        brand.MouseUp += EndMove;
        title.MouseDown += BeginMove;
        title.MouseMove += MoveSelf;
        title.MouseUp += EndMove;
        body.MouseDown += BeginMove;
        inner.MouseDown += BeginMove;

        signIn.Role = "primary";
        signIn.Click += delegate { SignIn(); };
        provider.OnOpen = delegate { ToggleList(provider); };
        provider.Changed += delegate {
            codeWaiting = false;
            if (section == "Models") Build();
        };
        model.OnOpen = delegate {
            if (model.Items.Count == 0) Fetch();
            ToggleList(model);
        };
        mic.OnOpen = delegate { ToggleList(mic); };
        mic.Changed += delegate { PickMic(); };
        Paint += PaintCard;
        KeyPreview = true;
        KeyDown += delegate(object s, KeyEventArgs e) {
            if (e.KeyCode == Keys.Escape) {
                if (sheetField != null) CloseList();
                else { Hide(); owner.SettingsClosed(); }
            }
        };
        provider.Items.AddRange(new string[] {
            "chatgpt", "claude", "openai", "anthropic",
            "gemini", "openrouter", "local", "custom" });
        ApplyTheme();
        Build();
        Shown += delegate { LoadCurrent(); };
    }

    void PaintBrand(object s, PaintEventArgs e) {
        e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
        e.Graphics.Clear(owner.CapsuleBg());
        int barW = Math.Max(5, brand.Width / 5);
        int gap = Math.Max(2, brand.Width / 12);
        int barH = Math.Max(10, brand.Height - 2);
        for (int i = 0; i < 3; i++) {
            var rect = new Rectangle(i * (barW + gap), 1, barW, barH);
            using (var br = new LinearGradientBrush(rect,
                    Pose.Hex(Pose.Basic[i][0]), Pose.Hex(Pose.Basic[i][2]), 90f))
            using (var path = CapsuleForm.RoundPath(rect, barW))
                e.Graphics.FillPath(br, path);
        }
    }

    public void PlaceAbove(CapsuleForm host) { PlaceAround(); }

    bool preferBelow;
    public void ResetSide() { preferBelow = false; }

    public void PlaceAround() {
        Rectangle work = Screen.FromControl(owner).WorkingArea;
        int gap = Ui.Px(10);
        int pillTop = owner.Top + owner.CapsuleTop();
        int pillBottom = owner.Bottom;
        int x = owner.Left + owner.Width - Width - Ui.Px(6);
        if (Width <= work.Width)
            x = Math.Max(work.Left, Math.Min(work.Right - Width, x));
        int aboveY = pillTop - Height - gap;
        int belowY = pillBottom + gap;
        bool canAbove = aboveY >= work.Top;
        bool canBelow = belowY + Height <= work.Bottom;
        if (preferBelow) {
            if (canAbove && (pillTop - work.Top) > Height + gap + Ui.Px(24))
                preferBelow = false;
        } else if (!canAbove && canBelow) {
            preferBelow = true;
        }
        int y;
        if (!preferBelow && canAbove) y = aboveY;
        else if (canBelow) y = belowY;
        else if (canAbove) y = aboveY;
        else {
            int spaceAbove = pillTop - work.Top;
            int spaceBelow = work.Bottom - pillBottom;
            preferBelow = spaceBelow >= spaceAbove;
            y = preferBelow ? belowY : aboveY;
            if (Height <= work.Height)
                y = Math.Max(work.Top, Math.Min(work.Bottom - Height, y));
        }
        if (Left != x || Top != y) Location = new Point(x, y);
        owner.NoteSettingsOffset();
    }

    public void ClampToWork() {
        Rectangle a = Screen.FromControl(owner).WorkingArea;
        int w = Math.Min(Width, a.Width);
        int h = Math.Min(Height, a.Height);
        int x = Math.Max(a.Left, Math.Min(a.Right - w, Left));
        int y = Math.Max(a.Top, Math.Min(a.Bottom - h, Top));
        if (Left != x || Top != y) Location = new Point(x, y);
    }

    bool moving;
    Point moveAt;
    int pairDx, pairDy;
    void BeginMove(object s, MouseEventArgs e) {
        if (e.Button != MouseButtons.Left) return;
        Control src = (Control)s;
        Point screen = src.PointToScreen(e.Location);
        Control hit = DeepHit(this, screen);
        if (hit is RoundButton || hit is PillButton || hit is PillDropDown
                || hit is MenuRow || hit is TextBox)
            return;
        if (IsUnder(hit, sheetList)) return;
        if (sheetField != null) CloseList();
        moving = true;
        pairDx = owner.Left - Left;
        pairDy = owner.Top - Top;
        moveAt = new Point(screen.X - Left, screen.Y - Top);
        Capture = true;
        Cursor = Cursors.SizeAll;
    }
    void MoveSelf(object s, MouseEventArgs e) {
        if (!moving) return;
        Point screen = ((Control)s).PointToScreen(e.Location);
        owner.MovePairFromSettings(screen.X - moveAt.X, screen.Y - moveAt.Y, pairDx, pairDy);
    }
    void EndMove(object s, MouseEventArgs e) {
        if (!moving) return;
        moving = false;
        Capture = false;
        Cursor = Cursors.Default;
        PlaceAround();
        owner.NoteSettingsOffset();
        owner.SavePosition();
    }

    public void ApplyTheme() {
        BackColor = owner.CapsuleBg();
        Color cream = owner.CapsuleBg();
        body.BackColor = cream;
        inner.BackColor = cream;
        brand.BackColor = cream;
        title.ForeColor = owner.Ink();
        title.BackColor = cream;
        close.Dark = owner.Dark;
        close.BackColor = cream;
        eye.Dark = owner.Dark;
        eye.BackColor = cream;
        signIn.Dark = owner.Dark;
        signIn.BackColor = cream;
        provider.Dark = model.Dark = mic.Dark = owner.Dark;
        provider.BackColor = cream;
        model.BackColor = cream;
        mic.BackColor = cream;
        foreach (RoundButton b in navs) {
            b.Dark = owner.Dark;
            b.Chosen = Convert.ToString(b.Tag) == section;
            b.BackColor = cream;
            b.Invalidate();
        }
        CapsuleForm.ForgetKeyed(this);
        Invalidate();
        Build();
    }

    void ApplyShape() {
        using (var path = CapsuleForm.RoundPath(new Rectangle(0, 0, Width, Height), Ui.Px(22))) {
            Region = new Region(path);
        }
    }

    void NavDown(object s, MouseEventArgs e) {
        if (e.Button != MouseButtons.Left) return;
        section = Convert.ToString(((RoundButton)s).Tag);
        CloseList();
        Build();
    }

    Control DeepHit(Control root, Point screen) {
        if (root == null || !root.Visible || !root.Enabled) return null;
        if (root == this && sheetList.Visible) {
            Control onList = DeepHit(sheetList, screen);
            if (onList != null) return onList;
        }
        Point local = root.PointToClient(screen);
        if (!root.ClientRectangle.Contains(local)) return null;
        for (int i = root.Controls.Count - 1; i >= 0; i--) {
            if (root.Controls[i] == sheetList) continue;
            Control child = DeepHit(root.Controls[i], screen);
            if (child != null) return child;
        }
        return root;
    }

    void PaintCard(object s, PaintEventArgs e) {
        var g = e.Graphics;
        g.SmoothingMode = SmoothingMode.AntiAlias;
        g.PixelOffsetMode = PixelOffsetMode.HighQuality;
        g.Clear(owner.CapsuleBg());
        using (var path = CapsuleForm.RoundPath(
                new Rectangle(1, 1, Width - 3, Height - 3), Ui.Px(22)))
        using (var fill = new SolidBrush(owner.CapsuleBg()))
        using (var line = new Pen(owner.Dark ? Color.FromArgb(50, 255, 255, 255)
                : Color.FromArgb(206, 194, 176), 1.2f)) {
            g.FillPath(fill, path);
            g.DrawPath(line, path);
        }
    }

    Label Make(string text, Font font, Color color, int x, int y, int w, int h) {
        var label = new Label();
        label.Text = text;
        label.Font = font;
        label.UseCompatibleTextRendering = false;
        label.ForeColor = color;
        label.BackColor = owner.CapsuleBg();
        label.AutoSize = false;
        label.SetBounds(x, y, w, h);
        label.Enabled = false;
        inner.Controls.Add(label);
        return label;
    }

    int Heading() {
        Make(section, new Font("Segoe UI Semibold", 12f), owner.Ink(),
            0, 0, inner.Width, Ui.Px(22));
        return Ui.Px(28);
    }

    static bool IsUnder(Control hit, Control root) {
        for (Control c = hit; c != null; c = c.Parent)
            if (c == root) return true;
        return false;
    }

    int FieldLabel(string text, int y) {
        Make(text, new Font("Segoe UI Semibold", 9.5f), owner.Ink(),
            0, y, inner.Width, Ui.Px(18));
        return y + Ui.Px(20);
    }

    void ToggleList(PillDropDown field) {
        if (sheetField == field) { CloseList(); return; }
        sheetField = field;
        MarkSheets();
        FillList();
    }

    void MarkSheets() {
        provider.SheetOpen = sheetField == provider;
        model.SheetOpen = sheetField == model;
        mic.SheetOpen = sheetField == mic;
        provider.Invalidate();
        model.Invalidate();
        mic.Invalidate();
    }

    void CloseList() {
        sheetField = null;
        MarkSheets();
        sheetList.Visible = false;
        sheetList.Controls.Clear();
    }

    void FillList() {
        sheetList.Controls.Clear();
        sheetScroll = 0;
        if (sheetField == null) { sheetList.Visible = false; return; }
        Color rowBg = owner.Dark ? Color.FromArgb(54, 56, 68) : Color.White;
        sheetList.Dark = owner.Dark;
        sheetList.BackColor = rowBg;
        sheetList.AutoScroll = false;
        int rowH = Ui.Px(28);
        int pad = Ui.Px(4);
        int n = sheetField.Items.Count;
        int floor = Height - Ui.Px(22);
        int ceil = Ui.Px(56);
        Point below = PointToClient(sheetField.PointToScreen(new Point(0, sheetField.Height + Ui.Px(4))));
        Point above = PointToClient(sheetField.PointToScreen(Point.Empty));
        int shown = Math.Min(5, Math.Max(1, n));
        int listH = pad * 2 + shown * rowH;
        int spaceBelow = floor - below.Y;
        int spaceAbove = above.Y - Ui.Px(4) - ceil;
        int atY;
        if (spaceBelow >= listH || spaceBelow >= spaceAbove) {
            atY = below.Y;
            if (atY + listH > floor) {
                shown = Math.Max(1, (floor - atY - pad * 2) / rowH);
                listH = pad * 2 + shown * rowH;
            }
        } else {
            shown = Math.Min(5, Math.Max(1, Math.Min(n, Math.Max(1, spaceAbove / rowH))));
            listH = pad * 2 + shown * rowH;
            atY = above.Y - Ui.Px(4) - listH;
        }
        sheetList.SetBounds(below.X, atY, sheetField.Width, listH);
        if (sheetList.Region != null) {
            sheetList.Region.Dispose();
            sheetList.Region = null;
        }
        if (n == 0) {
            var empty = new MenuRow();
            empty.Dark = owner.Dark;
            empty.Text = sheetField == model ? "Refresh to load" : "Nothing here";
            empty.BackColor = rowBg;
            empty.SetBounds(pad, pad, sheetField.Width - pad * 2, rowH);
            empty.Enabled = false;
            empty.Cursor = Cursors.Default;
            sheetList.Controls.Add(empty);
        } else {
            for (int i = 0; i < n; i++)
                AddRow(sheetField, sheetField.Items[i], i, sheetField.Width - pad * 2, rowH, pad, rowBg);
        }
        sheetList.Visible = true;
        sheetList.BringToFront();
        sheetList.Invalidate();
    }

    void AddRow(PillDropDown field, string item, int index, int width, int rowH, int pad, Color rowBg) {
        var row = new MenuRow();
        row.Dark = owner.Dark;
        row.Active = item == field.Selected;
        row.Text = item;
        row.BackColor = rowBg;
        row.SetBounds(pad, pad + index * rowH, width, rowH - Ui.Px(2));
        BindRow(row, field, item);
        row.MouseWheel += ScrollList;
        sheetList.Controls.Add(row);
    }

    void BindRow(MenuRow row, PillDropDown field, string item) {
        row.Click += delegate {
            field.Selected = item;
            field.Invalidate();
            CloseList();
            field.RaiseChanged();
        };
    }

    void ScrollList(object s, MouseEventArgs e) {
        if (sheetField == null) return;
        int rowH = Ui.Px(28);
        int pad = Ui.Px(4);
        int total = pad * 2 + sheetField.Items.Count * rowH;
        int minTop = Math.Min(0, sheetList.Height - total);
        sheetScroll = Math.Max(minTop, Math.Min(0,
            sheetScroll + (e.Delta > 0 ? rowH : -rowH)));
        for (int i = 0; i < sheetList.Controls.Count; i++)
            sheetList.Controls[i].Top = sheetScroll + pad + i * rowH;
    }

    void Build() {
        CloseList();
        inner.SuspendLayout();
        inner.Top = 0;
        inner.Left = 0;
        inner.Width = body.Width;
        foreach (RoundButton b in navs) {
            b.Chosen = Convert.ToString(b.Tag) == section;
            b.Invalidate();
        }
        inner.Controls.Clear();
        if (section == "Models") BuildModels();
        else if (section == "Voice") BuildVoice();
        else if (section == "Safety") BuildSafety();
        else if (section == "Appearance") BuildAppearance();
        else BuildDoctor();
        inner.ResumeLayout();
        FitCard();
        inner.Invalidate();
        body.Invalidate();
    }

    void FitCard() {
        body.AutoScroll = false;
        int pad = Ui.Px(18);
        int navY = pad + Ui.Px(40);
        int content = Height - navY - pad;
        body.SetBounds(body.Left, navY, Width - body.Left - pad, content);
        inner.SetBounds(0, 0, body.Width, content);
    }

    void Host(Control c) {
        c.BackColor = owner.CapsuleBg();
        inner.Controls.Add(c);
    }

    bool UsesLogin() {
        string p = provider.Selected;
        return p == "chatgpt" || p == "claude";
    }

    bool UsesBase() {
        string p = provider.Selected;
        return p == "local" || p == "custom";
    }

    string SignedEmail() {
        if (provider.Selected == "chatgpt") return chatgptEmail;
        if (provider.Selected == "claude") return claudeEmail;
        return "";
    }

    void HostKey(int y, int w) {
        var keyWrap = new Panel();
        keyWrap.SetBounds(0, y, w, Ui.Px(34));
        keyWrap.BackColor = owner.CapsuleBg();
        keyWrap.Paint += delegate(object s2, PaintEventArgs e2) {
            var g = e2.Graphics;
            g.SmoothingMode = SmoothingMode.AntiAlias;
            using (var path = CapsuleForm.RoundPath(
                    new Rectangle(1, 1, keyWrap.Width - 3, keyWrap.Height - 3), keyWrap.Height))
            using (var fill = new SolidBrush(owner.Dark ? owner.ControlBg() : Color.White))
            using (var pen = new Pen(owner.Dark ? Color.FromArgb(70, 255, 255, 255)
                    : Color.FromArgb(214, 204, 190))) {
                g.FillPath(fill, path);
                g.DrawPath(pen, path);
            }
        };
        if (key.Parent != null) key.Parent.Controls.Remove(key);
        if (eye.Parent != null) eye.Parent.Controls.Remove(eye);
        key.SetBounds(Ui.Px(12), Ui.Px(7), w - Ui.Px(48), Ui.Px(20));
        key.UseSystemPasswordChar = !keyVisible;
        key.BorderStyle = BorderStyle.None;
        key.BackColor = owner.Dark ? owner.ControlBg() : Color.White;
        key.ForeColor = owner.Ink();
        key.Font = new Font("Segoe UI", 10f);
        eye.Kind = keyVisible ? "eyeoff" : "eye";
        eye.Dark = owner.Dark;
        eye.BackColor = owner.Dark ? owner.ControlBg() : Color.White;
        eye.SetBounds(w - Ui.Px(32), Ui.Px(5), Ui.Px(24), Ui.Px(24));
        keyWrap.Controls.Add(key);
        keyWrap.Controls.Add(eye);
        Host(keyWrap);
    }

    void HostCode(int y, int w) {
        var wrap = new Panel();
        wrap.SetBounds(0, y, w, Ui.Px(34));
        wrap.BackColor = owner.CapsuleBg();
        wrap.Paint += delegate(object s2, PaintEventArgs e2) {
            var g = e2.Graphics;
            g.SmoothingMode = SmoothingMode.AntiAlias;
            using (var path = CapsuleForm.RoundPath(
                    new Rectangle(1, 1, wrap.Width - 3, wrap.Height - 3), wrap.Height))
            using (var fill = new SolidBrush(owner.Dark ? owner.ControlBg() : Color.White))
            using (var pen = new Pen(owner.Dark ? Color.FromArgb(70, 255, 255, 255)
                    : Color.FromArgb(214, 204, 190))) {
                g.FillPath(fill, path);
                g.DrawPath(pen, path);
            }
        };
        if (code.Parent != null) code.Parent.Controls.Remove(code);
        code.SetBounds(Ui.Px(12), Ui.Px(7), w - Ui.Px(24), Ui.Px(20));
        code.BorderStyle = BorderStyle.None;
        code.BackColor = owner.Dark ? owner.ControlBg() : Color.White;
        code.ForeColor = owner.Ink();
        code.Font = new Font("Segoe UI", 10f);
        CapsuleForm.SetCue(code, "Paste sign-in code");
        wrap.Controls.Add(code);
        Host(wrap);
    }

    void HostUrl(int y, int w) {
        var wrap = new Panel();
        wrap.SetBounds(0, y, w, Ui.Px(34));
        wrap.BackColor = owner.CapsuleBg();
        wrap.Paint += delegate(object s2, PaintEventArgs e2) {
            var g = e2.Graphics;
            g.SmoothingMode = SmoothingMode.AntiAlias;
            using (var path = CapsuleForm.RoundPath(
                    new Rectangle(1, 1, wrap.Width - 3, wrap.Height - 3), wrap.Height))
            using (var fill = new SolidBrush(owner.Dark ? owner.ControlBg() : Color.White))
            using (var pen = new Pen(owner.Dark ? Color.FromArgb(70, 255, 255, 255)
                    : Color.FromArgb(214, 204, 190))) {
                g.FillPath(fill, path);
                g.DrawPath(pen, path);
            }
        };
        if (server.Parent != null) server.Parent.Controls.Remove(server);
        server.SetBounds(Ui.Px(12), Ui.Px(7), w - Ui.Px(24), Ui.Px(20));
        server.BorderStyle = BorderStyle.None;
        server.BackColor = owner.Dark ? owner.ControlBg() : Color.White;
        server.ForeColor = owner.Ink();
        server.Font = new Font("Segoe UI", 10f);
        CapsuleForm.SetCue(server, "http://127.0.0.1:11434/v1");
        wrap.Controls.Add(server);
        Host(wrap);
    }

    void BuildModels() {
        int y = Heading();
        int w = inner.Width;
        y = FieldLabel("Provider", y);
        if (provider.Parent != null) provider.Parent.Controls.Remove(provider);
        provider.SetBounds(0, y, w, Ui.Px(34));
        Host(provider);
        provider.BringToFront();
        y += Ui.Px(42);
        if (UsesLogin()) {
            y = FieldLabel("Account", y);
            if (signIn.Parent != null) signIn.Parent.Controls.Remove(signIn);
            signIn.Dark = owner.Dark;
            signIn.BackColor = owner.CapsuleBg();
            bool claudeCode = provider.Selected == "claude" && codeWaiting;
            signIn.Text = claudeCode ? "Submit code"
                : (provider.Selected == "chatgpt" ? "Sign in with ChatGPT" : "Sign in with Claude");
            signIn.SetBounds(0, y, w, Ui.Px(34));
            Host(signIn);
            y += Ui.Px(42);
            if (claudeCode) {
                y = FieldLabel("Sign-in code", y);
                HostCode(y, w);
                y += Ui.Px(42);
            }
        } else {
            if (UsesBase()) {
                y = FieldLabel("Server URL", y);
                HostUrl(y, w);
                y += Ui.Px(42);
            }
            if (provider.Selected != "local") {
                y = FieldLabel("API key", y);
                HostKey(y, w);
                y += Ui.Px(42);
            }
        }
        y = FieldLabel("Model", y);
        if (model.Parent != null) model.Parent.Controls.Remove(model);
        model.SetBounds(0, y, w, Ui.Px(34));
        Host(model);
        model.BringToFront();
        y += Ui.Px(42);
        int gap = Ui.Px(8);
        int half = (w - gap) / 2;
        var fetch = Action("Refresh");
        fetch.Role = "action";
        fetch.SetBounds(0, y, half, Ui.Px(34));
        fetch.Click += delegate { Fetch(); };
        var save = Action("Use model");
        save.Role = "primary";
        save.SetBounds(half + gap, y, w - half - gap, Ui.Px(34));
        save.Click += delegate { Save(); };
        Host(fetch);
        Host(save);
        y += Ui.Px(42);
        if (notice.Parent != null) notice.Parent.Controls.Remove(notice);
        notice.SetBounds(0, y, w, Ui.Px(20));
        notice.ForeColor = owner.Soft();
        notice.BackColor = owner.CapsuleBg();
        notice.Font = new Font("Segoe UI", 8.5f);
        notice.UseCompatibleTextRendering = false;
        notice.AutoEllipsis = true;
        Host(notice);
    }

    void BuildAppearance() {
        int y = Heading();
        y = FieldLabel("Theme", y);
        y = Segment(y, new string[] { "light", "dark", "auto" }, owner.ThemeMode,
            delegate(string t) { owner.SaveLook(t, owner.ColorMode); });
        y += Ui.Px(8);
        y = FieldLabel("Bar colors", y);
        y = Segment(y, new string[] { "basic", "phase", "hybrid" }, owner.ColorMode,
            delegate(string m) { owner.SaveLook(owner.ThemeMode, m); });
        y += Ui.Px(8);
        y = FieldLabel("Motion", y);
        y = Segment(y, new string[] { "on", "off" }, owner.AnimationsOn ? "on" : "off",
            delegate(string v) { owner.SetAnimations(v == "on"); });
    }

    void BuildVoice() {
        int y = Heading();
        int w = inner.Width;
        y = FieldLabel("Microphone", y);
        if (mic.Parent != null) mic.Parent.Controls.Remove(mic);
        mic.SetBounds(0, y, w, Ui.Px(34));
        Host(mic);
        mic.BringToFront();
        y += Ui.Px(42);
        if (notice.Parent != null) notice.Parent.Controls.Remove(notice);
        notice.SetBounds(0, y, w, Ui.Px(48));
        notice.ForeColor = owner.Soft();
        notice.BackColor = owner.CapsuleBg();
        notice.Font = new Font("Segoe UI", 8.5f);
        notice.UseCompatibleTextRendering = false;
        notice.AutoSize = false;
        notice.Text = "Speech stays on this PC. Stop mutes. Esc twice stops.";
        Host(notice);
        LoadMics();
    }

    void BuildSafety() {
        int y = Heading();
        int w = inner.Width;
        var copy = new Label();
        copy.Font = new Font("Segoe UI", 9f);
        copy.UseCompatibleTextRendering = false;
        copy.ForeColor = owner.Ink();
        copy.BackColor = owner.CapsuleBg();
        copy.AutoSize = false;
        copy.SetBounds(0, y, w, Ui.Px(72));
        copy.Text = "Open, type, and click run. Send, pay, delete, or credentials still ask. Esc twice stops everything.";
        Host(copy);
        y += Ui.Px(80);
        var forget = Action("Forget approvals");
        forget.Role = "action";
        forget.SetBounds(0, y, w, Ui.Px(34));
        forget.Click += delegate { ForgetApprovals(); };
        Host(forget);
        y += Ui.Px(42);
        if (notice.Parent != null) notice.Parent.Controls.Remove(notice);
        notice.SetBounds(0, y, w, Ui.Px(36));
        notice.ForeColor = owner.Soft();
        notice.BackColor = owner.CapsuleBg();
        notice.Font = new Font("Segoe UI", 8.5f);
        notice.UseCompatibleTextRendering = false;
        notice.AutoSize = false;
        notice.Text = "";
        Host(notice);
    }

    int Segment(int y, string[] options, string current, Action<string> pick) {
        int gap = Ui.Px(6);
        int w = inner.Width;
        int h = Ui.Px(32);
        int n = options.Length;
        for (int i = 0; i < n; i++) {
            string opt = options[i];
            int x = i * w / n;
            int next = (i + 1) * w / n;
            int bw = next - x - (i < n - 1 ? gap : 0);
            var b = Action(char.ToUpper(opt[0]) + opt.Substring(1));
            b.SetBounds(x, y, bw, h);
            b.Active = current == opt;
            BindSegment(b, opt, pick);
            Host(b);
        }
        return y + h + Ui.Px(8);
    }

    void BuildDoctor() {
        int y = Heading();
        notice.Text = "";
        var status = new Label();
        status.Name = "doctorStatus";
        status.Font = new Font("Segoe UI", 9.5f);
        status.UseCompatibleTextRendering = false;
        status.ForeColor = owner.Ink();
        status.BackColor = owner.CapsuleBg();
        status.AutoSize = false;
        status.SetBounds(0, y, inner.Width, Ui.Px(72));
        status.Text = "Checking…";
        Host(status);
        y += Ui.Px(80);
        var run = Action("Run checks");
        run.Role = "action";
        run.SetBounds(0, y, inner.Width, Ui.Px(34));
        run.Click += delegate { RunDoctor(status); };
        Host(run);
        RunDoctor(status);
    }

    void BindSegment(PillButton b, string value, Action<string> pick) {
        b.Click += delegate { pick(value); };
    }

    PillButton Action(string text) {
        var b = new PillButton();
        b.Text = text;
        b.Dark = owner.Dark;
        b.BackColor = owner.CapsuleBg();
        b.Role = "choice";
        return b;
    }

    void CallAgent(Dictionary<string, object> bodyMap,
                   Action<Dictionary<string, object>> done) {
        ThreadPool.QueueUserWorkItem(delegate {
            try {
                var r = owner.Agent.Local(bodyMap);
                BeginInvoke(new Action(delegate { done(r); }));
            } catch (Exception ex) {
                string msg = ex.Message;
                BeginInvoke(new Action(delegate { notice.Text = msg; }));
            }
        });
    }

    void SignIn() {
        string p = provider.Selected;
        if (p == "claude" && codeWaiting) {
            notice.Text = "Finishing Claude sign-in…";
            var done = CapsuleForm.Dict("action", "login");
            done["route"] = "/login/claude/complete";
            done["code"] = code.Text;
            CallAgent(done, AfterLogin);
            return;
        }
        notice.Text = "Opening browser…";
        var bodyMap = CapsuleForm.Dict("action", "login");
        bodyMap["route"] = "/login/" + p + "/start";
        CallAgent(bodyMap, delegate(Dictionary<string, object> r) {
            if (p == "claude") {
                codeWaiting = true;
                Build();
                notice.Text = "Paste the code from the browser, then submit.";
                return;
            }
            notice.Text = "Finish signing in in your browser";
            var wait = CapsuleForm.Dict("action", "login");
            wait["route"] = "/login/chatgpt/wait";
            CallAgent(wait, AfterLogin);
        });
    }

    void AfterLogin(Dictionary<string, object> r) {
        string email = r.ContainsKey("email") ? Convert.ToString(r["email"]) : "";
        if (provider.Selected == "chatgpt") chatgptEmail = email;
        if (provider.Selected == "claude") claudeEmail = email;
        codeWaiting = false;
        hasKey = true;
        notice.Text = email.Length > 0 ? "Signed in as " + email : "Signed in";
        Build();
        Fetch();
    }

    void LoadCurrent() {
        CallAgent(CapsuleForm.Dict("action", "current"), delegate(Dictionary<string, object> cur) {
            string p = cur.ContainsKey("provider") ? Convert.ToString(cur["provider"]) : "";
            chatgptEmail = cur.ContainsKey("chatgptEmail") ? Convert.ToString(cur["chatgptEmail"]) : "";
            claudeEmail = cur.ContainsKey("claudeEmail") ? Convert.ToString(cur["claudeEmail"]) : "";
            if (provider.Items.Contains(p)) provider.Selected = p;
            provider.Invalidate();
            string m = cur.ContainsKey("model") ? Convert.ToString(cur["model"]) : "";
            string url = cur.ContainsKey("baseUrl") ? Convert.ToString(cur["baseUrl"]) : "";
            if (url.Length > 0) server.Text = url;
            hasKey = CapsuleForm.Flag(cur, "hasKey");
            if (m.Length > 0) {
                if (!model.Items.Contains(m)) {
                    model.Items.Clear();
                    model.Items.Add(m);
                }
                model.Selected = m;
                model.Invalidate();
            }
            Build();
            string signed = SignedEmail();
            if (UsesLogin()) {
                notice.Text = signed.Length > 0 ? "Signed in as " + signed : "Sign in to use this plan.";
            } else if (hasKey && key.Text.Length == 0) {
                notice.Text = "Already saved";
                CapsuleForm.SetCue(key, "Already saved");
            } else if (m.Length > 0) {
                notice.Text = "Using " + m;
            } else {
                notice.Text = "Choose a provider, then refresh.";
            }
        });
    }

    void Fetch() {
        notice.Text = "Loading models…";
        var bodyMap = CapsuleForm.Dict("action", "list");
        bodyMap["provider"] = provider.Selected;
        bodyMap["key"] = key.Text;
        bodyMap["baseUrl"] = UsesBase() ? server.Text : "";
        bodyMap["model"] = model.Selected;
        CallAgent(bodyMap, delegate(Dictionary<string, object> r) {
            model.Items.Clear();
            var choices = r.ContainsKey("choices") ? r["choices"] as ArrayList : null;
            if (choices != null) foreach (var c in choices) {
                var item = c as Dictionary<string, object>;
                if (item != null) model.Items.Add(Convert.ToString(item["id"]));
                else model.Items.Add(Convert.ToString(c));
            }
            if (model.Items.Count > 0 && (model.Selected.Length == 0 || !model.Items.Contains(model.Selected)))
                model.Selected = model.Items[0];
            model.Invalidate();
            int hidden = 0;
            var skip = r.ContainsKey("excluded") ? r["excluded"] as ArrayList : null;
            if (skip != null) hidden = skip.Count;
            notice.Text = model.Items.Count + " models"
                + (hidden > 0 ? " · " + hidden + " hidden" : "");
            if (sheetField == model) FillList();
        });
    }

    void Save() {
        notice.Text = "Switching model…";
        var bodyMap = CapsuleForm.Dict("action", "save");
        bodyMap["provider"] = provider.Selected;
        bodyMap["key"] = key.Text;
        bodyMap["baseUrl"] = UsesBase() ? server.Text : "";
        bodyMap["model"] = model.Selected;
        CallAgent(bodyMap, delegate(Dictionary<string, object> r) {
            key.Text = "";
            hasKey = true;
            string m = r.ContainsKey("model") ? Convert.ToString(r["model"]) : model.Selected;
            notice.Text = "Already saved";
            CapsuleForm.SetCue(key, "Already saved");
            owner.Flash(m);
        });
    }

    void RunDoctor(Label status) {
        status.Text = "Checking…";
        CallAgent(CapsuleForm.Dict("action", "doctor"),
            delegate(Dictionary<string, object> d) {
                var map = d.ContainsKey("checks")
                    ? d["checks"] as Dictionary<string, object> : null;
                var lines = new StringBuilder();
                if (map != null) foreach (var kv in map) {
                    bool ok = kv.Value is bool && (bool)kv.Value;
                    lines.AppendLine((ok ? "Ready   " : "Check   ") + kv.Key);
                }
                status.Text = lines.Length > 0 ? lines.ToString() : "No checks reported.";
                FillMicItems(d);
            });
    }

    void LoadMics() {
        CallAgent(CapsuleForm.Dict("action", "doctor"),
            delegate(Dictionary<string, object> d) {
                FillMicItems(d);
                notice.Text = mic.Items.Count > 1
                    ? "Speech stays on this PC. Stop mutes. Esc twice stops."
                    : "No microphone found. Plug one in, then open Voice again.";
            });
    }

    void FillMicItems(Dictionary<string, object> d) {
        mic.Items.Clear();
        mic.Items.Add("Windows default");
        var inputs = d.ContainsKey("inputs") ? d["inputs"] as ArrayList : null;
        if (inputs != null) foreach (var raw in inputs) {
            var item = raw as Dictionary<string, object>;
            string name = item != null && item.ContainsKey("name")
                ? Convert.ToString(item["name"]) : Convert.ToString(raw);
            if (!string.IsNullOrEmpty(name) && !mic.Items.Contains(name))
                mic.Items.Add(name);
        }
        string want = owner.MicDevice;
        mic.Selected = want.Length > 0 && mic.Items.Contains(want) ? want : "Windows default";
        mic.Invalidate();
        if (sheetField == mic) FillList();
    }

    void PickMic() {
        string name = mic.Selected == "Windows default" ? "" : mic.Selected;
        owner.RememberMic(name);
        var bodyMap = CapsuleForm.Dict("action", "device");
        bodyMap["device"] = name;
        CallAgent(bodyMap, delegate {
            notice.Text = name.Length > 0 ? "Using " + name : "Using Windows default";
        });
    }

    void ForgetApprovals() {
        CallAgent(CapsuleForm.Dict("action", "forget"),
            delegate { notice.Text = "Approvals cleared"; });
    }
}
