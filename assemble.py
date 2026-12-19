from pathlib import Path
import sys, shutil, zipfile
base=Path(sys.base_prefix)
root=Path("Freefall")
py=root/"brain/python"
py.mkdir(parents=True,exist_ok=True)
for f in [*base.glob("*.dll"),base/"python.exe",base/"LICENSE.txt"]:
 shutil.copy(f,py)
shutil.copytree(base/"DLLs",py/"DLLs",dirs_exist_ok=True)
with zipfile.ZipFile(py/"python311.zip","w",zipfile.ZIP_DEFLATED) as z:
 for f in (base/"Lib").rglob("*.py"):
  rel=f.relative_to(base/"Lib")
  if rel.parts[0] not in ("site-packages","test","idlelib","tkinter","ensurepip"):
   z.write(f,str(rel))
(py/"python311._pth").write_text("python311.zip\nDLLs\nLib/site-packages\n../../agent\n")
import subprocess as _sp
if not Path("brainlib").exists():
    _sp.run([sys.executable,"-m","pip","install","--target","brainlib","-r","requirements.txt"],check=True)
shutil.copytree("brainlib",py/"Lib/site-packages",dirs_exist_ok=True)
shutil.copytree("brain/freefall",py/"Lib/site-packages/freefall",dirs_exist_ok=True)
(root/"bin").mkdir(exist_ok=True)
shutil.copy("repo/clients/target/release/freefall-windows.exe",root/"bin")
for folder in ["agent","providers"]:
 (root/folder).mkdir(exist_ok=True)
 for f in Path(folder).glob("*.py"):
  if not f.name.startswith("test"):shutil.copy(f,root/folder)
shutil.copy("LICENSE",root/"LICENSE.txt")
# Microphone helper: compile System.Speech helper, fail loudly if missing.
import subprocess, glob
csc = sorted(glob.glob(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"))
if not csc:
    raise SystemExit("csc.exe not found: cannot build NimbusVoice.exe (mic helper)")
speech = sorted(glob.glob(r"C:\Windows\Microsoft.NET\assembly\GAC_MSIL\System.Speech\*\System.Speech.dll")) or sorted(glob.glob(r"C:\Program Files (x86)\Reference Assemblies\Microsoft\Framework\.NETFramework\v4*\System.Speech.dll")) or sorted(glob.glob(r"C:\Windows\assembly\GAC_MSIL\System.Speech\*\System.Speech.dll"))
if not speech:
    raise SystemExit("System.Speech.dll not found: install .NET Framework 4.x / Speech runtime")
subprocess.run([csc[0],"/nologo","/target:exe",
  "/reference:"+speech[-1],
  *["/reference:"+sorted(glob.glob(r"C:\Windows\Microsoft.NET\assembly\GAC_MSIL\%s\*\%s.dll"%(lib,lib)))[-1] for lib in ("UIAutomationClient","UIAutomationTypes","WindowsBase")],
  "/out:"+str(root/"bin"/"NimbusVoice.exe"),str(Path("voice")/"DraftEditor.cs"),str(Path("voice")/"NimbusVoice.cs")],check=True)
subprocess.run([csc[0],"/nologo","/target:winexe","/reference:System.Drawing.dll","/reference:System.Windows.Forms.dll","/out:"+str(root/"bin"/"NimbusCursor.exe"),str(Path("shell")/"CursorView.cs")],check=True)
(root/"icons").mkdir(exist_ok=True)
icon_names = ["mic","mic_off","stop","settings","close","memory","verified","palette","healing","info","dns","build","visibility","visibility_off"]
icon_res = []
for name in icon_names:
    src = Path("shell")/"icons"/(name+".png")
    shutil.copy(src, root/"icons"/(name+".png"))
    icon_res.append("/resource:"+str(src)+","+name+".png")
subprocess.run([csc[0],"/nologo","/target:winexe","/reference:System.Drawing.dll","/reference:System.Windows.Forms.dll","/reference:System.Web.Extensions.dll","/out:"+str(root/"Nimbus.exe"),str(Path("shell")/"NimbusNative.cs"),*icon_res],check=True)
