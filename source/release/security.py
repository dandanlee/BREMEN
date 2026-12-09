"""Read-only checks for the release workflow. Never print a match or upload a scan report."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile
import time
import urllib.parse
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]
GITLEAKS = "https://github.com/gitleaks/gitleaks/releases/download/v8.30.1/gitleaks_8.30.1_linux_x64.tar.gz"
SCANNER_SHA = "551f6fc83ea457d62a0d98237cbad105af8d557003051f41f3e7ca7b3f2470eb"
# npm @xterm/xterm 5.5.0, lib/xterm.js. FourKeyMap is a class export.
XTERM_SHA = "1f991ac3b4b283ebf96e60ae23a00a52765dd3a2e46fa6fdda9f1aab032f7495"
XTERM = "ui/vendor/xterm/xterm.js"


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def public(url, data=None):
    if url.startswith("https://api.github.com/") and os.environ.get("GH_TOKEN"):
        return subprocess.check_output(["gh","api","--hostname","github.com","--method","GET",url.removeprefix("https://api.github.com/")])
    req = urllib.request.Request(url, data=json.dumps(data).encode() if data else None,
                                 headers={"Content-Type": "application/json", "User-Agent": "BREMEN-release-check"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=45) as response:  # nosec B310 - callers use fixed public HTTPS origins
                return response.read()
        except OSError:
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)


def scanner(temp):
    data = public(GITLEAKS)
    require(hashlib.sha256(data).hexdigest() == SCANNER_SHA, "Scanner checksum mismatch")
    dest = temp / "gitleaks"
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as bundle:
        dest.write_bytes(bundle.extractfile("gitleaks").read())
    dest.chmod(0o700)
    return dest


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def vetted_xterm(row):
    if row.get("RuleID") != "generic-api-key" or "FourKeyMap=" not in row.get("Match", ""):
        return False
    parts = row["File"].split("!")
    if not parts[-1].replace("\\", "/").endswith(XTERM):
        return False
    if row.get("Commit"):
        if parts != [XTERM] or not re.fullmatch("[a-f0-9]{40}", row["Commit"]):
            return False
        data = git("show", row["Commit"] + ":" + XTERM)
    else:
        data = Path(parts[0]).read_bytes()
        for member in parts[1:]:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                data = archive.read(member)
    return hashlib.sha256(data.replace(b"\r\n", b"\n").rstrip()).hexdigest() == XTERM_SHA


def scan(tool, temp, kind, path):
    report = temp / (kind + ".json")
    args = [str(tool), kind, "--no-banner", "--redact=100", "--ignore-gitleaks-allow", "--exit-code=19",
            "--max-archive-depth=4", "--max-decode-depth=2", "--report-format=json", "--report-path="+str(report)]
    if kind == "git":
        args.append("--log-opts=--all")
    proc = subprocess.run([*args, str(path)], cwd=ROOT, capture_output=True)
    require(proc.returncode in (0,19) and report.exists(), "Secret scanner failed")
    rows = json.loads(report.read_text()) or []
    require(bool(rows) == (proc.returncode == 19), "Incomplete scan report")
    unknown = [r for r in rows if not vetted_xterm(r)]
    print("Secret scan", kind, "verified vendor matches", len(rows)-len(unknown), "other matches", len(unknown))
    for row in unknown:
        # Escape control characters and never print values, source lines or CI commands.
        print("Review", ascii(row.get("RuleID")), ascii(row.get("File")), row.get("StartLine"))
    require(not unknown, "Review possible secrets locally before publishing")


def secrets(binary, packages):
    with tempfile.TemporaryDirectory() as d:
        temp = Path(d)
        tool = Path(binary).resolve() if binary else scanner(temp)
        if packages:
            require(any(packages.glob("BREMEN-*-Setup.zip")), "Expected built packages")
            bundles = temp / "packages"
            bundles.mkdir()
            for file in packages.glob("BREMEN-*-Setup.zip"):
                with zipfile.ZipFile(file) as archive:
                    versions={m.group(1) for name in archive.namelist()
                              if (m:=re.search(r"/pip-([0-9.]+)\.dist-info/METADATA$",name))}
                    require(versions=={"26.3"},"Review bundled pip and advisory inventory")
                shutil.copyfile(file, bundles/file.name)
            scan(tool, temp, "dir", bundles)
            return
        scan(tool, temp, "git", ROOT)
        tree = temp / "tracked"
        for item in git("ls-files", "-z").decode().split("\0"):
            if not item:
                continue
            src = ROOT/item
            require(src.is_file() and not src.is_symlink(), "Unexpected tracked path")
            (tree/item).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, tree/item)
        scan(tool, temp, "dir", tree)


def terminal_versions():
    from email.parser import BytesHeaderParser
    with zipfile.ZipFile(ROOT/"office/vendor/terminal-input.zip") as z:
        packages=set()
        for path in z.namelist():
            if not path.endswith(".dist-info/METADATA"):
                continue
            headers=BytesHeaderParser().parsebytes(z.read(path))
            name=headers["Name"].lower().replace("_","-")
            packages.add(("pip",name,headers["Version"]))
    require({name for _,name,_ in packages}=={"prompt-toolkit","wcwidth"}, "Review bundled terminal dependencies")
    return packages


def inventory():
    items = set()
    vendor = ROOT/XTERM
    require(hashlib.sha256(vendor.read_bytes().replace(b"\r\n",b"\n").rstrip()).hexdigest()==XTERM_SHA,
            "Review the new terminal version, its digest and the advisory inventory")
    items.add(("npm","@xterm/xterm","5.5.0"))
    items.add(("pip","pip","26.3"))
    items.update(terminal_versions())
    webview = re.search(r"version='([\d.]+)'", (ROOT/"release/build.py").read_text()).group(1)
    items.add(("nuget","Microsoft.Web.WebView2",webview))
    for line in (ROOT/"release/security-requirements.txt").read_text().splitlines():
        if line and not line.startswith("#"):
            name,v=line.split()[0].split("==")
            items.add(("pip",name.replace("_","-"),v))
    checked=set()
    for f in (ROOT/".github/workflows").glob("*.yml"):
        for line in f.read_text().splitlines():
            if not re.match(r"^\s*(?:-\s*)?uses:",line):
                continue
            if line.strip()=="uses: ./.github/workflows/security.yml":
                continue
            ref=re.fullmatch(r"\s*(?:-\s*)?uses: (actions/[\w-]+)@([0-9a-f]{40}) # v([\d.]+)",line)
            require(ref,"Use a full official action commit and reviewed version")
            name,sha,v=ref.groups()
            if (name,sha,v) not in checked:
                commit=json.loads(public("https://api.github.com/repos/"+name+"/commits/v"+v))
                require(commit["sha"]==sha,"Action version mismatch")
                checked.add((name,sha,v))
            items.add(("actions",name,v))
    return sorted(items)


def advisories():
    failures=[]
    for ecosystem,name,v in inventory():
        require(re.fullmatch(r"[a-zA-Z0-9@_./-]+",name) and re.fullmatch(r"[0-9.]+",v),"Invalid public package identifier")
        query=urllib.parse.urlencode({"ecosystem":ecosystem,"affects":name+"@"+v,"per_page":100})
        rows=json.loads(public("https://api.github.com/advisories?"+query))
        require(isinstance(rows,list),"Unexpected advisory response")
        active=[r["ghsa_id"] for r in rows if not r.get("withdrawn_at")]
        print("GitHub advisory check",ecosystem,name,v,active)
        failures.extend(active)
    versions={re.search(r"/cpython-([\d.]+)%2B",url).group(1)
              for url,_ in json.loads((ROOT/"release/runtime.json").read_text()).values()}
    for v in versions:
        sha=json.loads(public("https://api.github.com/repos/python/cpython/commits/v"+v))["sha"]
        reply=json.loads(public("https://api.osv.dev/v1/query",{"commit":sha}))
        require(isinstance(reply,dict) and not reply.get("error") and not reply.get("next_page_token"),"Incomplete OSV response")
        active=[r["id"] for r in reply.get("vulns",[]) if not r.get("withdrawn")]
        print("OSV CPython",v,sha,active)
        failures.extend(active)
    require(not failures,"Review matching advisories and update affected versions")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("check",choices=["secrets","advisories"])
    parser.add_argument("--scanner")
    parser.add_argument("--packages",type=Path)
    args=parser.parse_args()
    if args.check=="secrets":secrets(args.scanner,args.packages)
    else:advisories()
