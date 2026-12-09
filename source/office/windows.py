"""Windows-specific adapters. Never invoke a shell wrapper with model arguments."""
import os
from pathlib import Path
import shutil

def native_binary(kind):
    if kind not in ("codex","claude","ollama","agy","cursor-agent"):
        return None
    exe=kind+".exe"
    app=Path(os.environ["APPDATA"])
    local=Path(os.environ["LOCALAPPDATA"])
    direct=shutil.which(exe)
    paths=([Path(direct)] if direct else [])+[Path.home()/".local/bin"/exe,local/"Programs"/kind/exe]
    if kind=="codex":
        npm=app/"npm/node_modules/@openai/codex"
        for root in (npm,npm/"node_modules/@openai/codex-win32-x64",npm/"node_modules/@openai/codex-win32-arm64"):
            for arch in ("x86_64","aarch64"):
                paths.append(root/"vendor"/(arch+"-pc-windows-msvc")/"codex"/exe)
    return next((str(p) for p in paths if p.is_absolute() and p.is_file()),None)

class NoConsole:
    """The optional macOS terminal socket is not exposed on Windows."""
    def __init__(self,*args):pass
    def start(self):pass
    def close(self):pass

class TerminalHub:
    def __init__(self,*args):pass
    def request(self,name,params):
        raise ValueError("Windows에서는 별도의 Windows 터미널을 사용해 주세요.")
    def close(self):pass
