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
shutil.copytree("shell/src-tauri/agent",root/"agent",dirs_exist_ok=True)
for name in ("muse_agent.py","relay_agent.py","e2e.py","permissions.py","live_local.py","stt_local.py"):
 shutil.copy("agent/"+name,root/"agent")
 shutil.copy("agent/"+name,"shell/src-tauri/agent")
shutil.copy("shell/src-tauri/target/release/freefall-windows-shell.exe",root/"Nimbus.exe")
shutil.copy("repo/LICENSE",root/"LICENSE.txt")
if not Path("agent/vendor/websockets").exists():
    _sp.run([sys.executable,"-m","pip","install","--target","agent/vendor","websockets==15.0.1"],check=True)
shutil.copytree("agent/vendor","shell/src-tauri/agent/vendor",dirs_exist_ok=True)
with zipfile.ZipFile("Muse.pyz","w",zipfile.ZIP_DEFLATED) as z:
 z.write("agent/muse_console.py","__main__.py")
 z.write("agent/e2e.py","e2e.py")
 vendor=Path("agent/vendor")
 for f in vendor.rglob("*"):
  if f.is_file() and (f.suffix==".py" or "LICENSE" in f.name):
   z.write(f,str(f.relative_to(vendor)))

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
  "/out:"+str(root/"agent"/"NimbusVoice.exe"),str(Path("voice")/"NimbusVoice.cs")],check=True)
for dest in ("shell/src-tauri/agent/NimbusVoice.exe",
             str(root/"bin"/"NimbusVoice.exe"),
             str(root/"NimbusVoice.exe")):
    shutil.copy(root/"agent"/"NimbusVoice.exe",dest)
print("NimbusVoice.exe built -> agent/, bin/, app root, shell agent/")
