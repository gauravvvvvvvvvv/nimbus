from pathlib import Path
import zipfile,hashlib
p=Path("Nimbus-Windows.zip")
with zipfile.ZipFile(p,"w",zipfile.ZIP_DEFLATED,compresslevel=3) as archive:
 for f in Path("Freefall").rglob("*"):
  if f.is_file() and "__pycache__" not in f.parts and f.suffix not in (".pyc",".log",".jsonl") and not str(f).startswith("Freefall\\agent\\vendor\\bin"):
   archive.write(f,Path("Nimbus")/f.relative_to("Freefall"))
with zipfile.ZipFile(p) as z:
 assert z.testzip() is None
 assert {"Nimbus/Nimbus.exe","Nimbus/agent/relay_agent.py","Nimbus/bin/freefall-windows.exe","Nimbus/brain/python/python.exe"}<=set(z.namelist())
with open("SHA256SUMS","w") as file:
 for path in [p,Path("Muse.pyz")]:
  file.write(hashlib.sha256(path.read_bytes()).hexdigest()+"  "+path.name+"\n")
