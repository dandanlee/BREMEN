"""Build the universal macOS app using the installed Apple command-line tools."""
import argparse
import json
import os
import plistlib
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from office import brand


def export_brand(iconset, ui):
    """Use the exact Mac icon representations for the web and external apps."""
    out = ui / "brand"
    for size in (16, 32, 64, 128, 256, 512, 1024):
        side, suffix = (size // 2, "@2x") if size in (64, 1024) else (size, "")
        shutil.copyfile(iconset / f"icon_{side}x{side}{suffix}.png", out / f"bremen-{size}.png")
    sizes = (16, 32, 64)
    header = struct.pack("<HHH", 0, 1, len(sizes))
    data = bytearray()
    for size in sizes:
        image = (out / f"bremen-{size}.png").read_bytes()
        header += struct.pack("<4BHHII", size, size, 0, 0, 1, 32, len(image), 6 + 16 * len(sizes) + len(data))
        data.extend(image)
    (ui / "favicon.ico").write_bytes(header + data)
    manifest = dict(name=brand.NAME, short_name=brand.NAME, start_url="../index.html", display="browser",
                    icons=[dict(src=f"bremen-{size}.png", sizes=f"{size}x{size}", type="image/png")
                           for size in (192, 512)] +
                          [dict(src="bremen-square-1024.png", sizes="1024x1024", type="image/png", purpose="maskable")])
    (out / "site.webmanifest").write_text(json.dumps(manifest, indent=2) + "\n")
    # Allowlist only public artwork. Never archive the contents of a workspace directory.
    files = [out / f"bremen-{n}.png" for n in (16, 32, 64, 128, 180, 192, 256, 512, 1024)]
    files += [out / "bremen-square-1024.png", ui / "bremen-mark.svg", ui / "favicon.ico"]
    with zipfile.ZipFile(out / "BREMEN-logos.zip", "w") as kit:
        for file in files:
            kit.writestr(zipfile.ZipInfo(file.name), file.read_bytes(), compress_type=zipfile.ZIP_DEFLATED)


def build_icons(work, resources, ui=None):
    iconset = work / "Bremen.iconset"
    iconset.mkdir()
    ui = ui or resources / "ui"
    (ui / "brand").mkdir(parents=True, exist_ok=True)
    subprocess.run(["xcrun", "swift", "-module-cache-path", str(work / "cache"),
                    str(ROOT / "mac/BrandIcons.swift"), str(ROOT / "ui/bremen-mark.svg"),
                    str(iconset), str(resources / "BremenMenu.png"), str(ui / "brand")], check=True)
    export_brand(iconset, ui)
    # PNG representations in an ICNS container, including each Retina scale.
    representations = [(16, "icp4", "ic11"), (32, "icp5", "ic12"), (128, "ic07", "ic13"),
                       (256, "ic08", "ic14"), (512, "ic09", "ic10")]
    chunks = []
    for size, normal, retina in representations:
        for suffix, tag in (("", normal), ("@2x", retina)):
            png = (iconset / f"icon_{size}x{size}{suffix}.png").read_bytes()
            chunks.append(struct.pack(">4sI", tag.encode("ascii"), len(png) + 8) + png)
    data = b"".join(chunks)
    (resources / "Bremen.icns").write_bytes(struct.pack(">4sI", b"icns", len(data) + 8) + data)


def notarize(app, work, profile):
    upload = work / "notary-upload.zip"
    subprocess.run(["ditto","-c","-k","--keepParent",str(app),str(upload)],check=True)
    response = subprocess.check_output(["xcrun","notarytool","submit",str(upload),"--keychain-profile",profile,
                                        "--wait","--output-format","json"],text=True)
    result = json.loads(response)
    if result.get("status") != "Accepted":
        raise RuntimeError("Apple 공증 결과 " + str(result.get("status")) + " · 제출 ID " + str(result.get("id")))
    subprocess.run(["xcrun","stapler","staple",str(app)],check=True)
    subprocess.run(["xcrun","stapler","validate",str(app)],check=True)
    subprocess.run(["spctl","--assess","--type","execute",str(app)],check=True)


def build(archive, identity="-", notary_profile=None, development=False):
    if notary_profile and identity == "-":
        raise ValueError("공증하려면 Developer ID Application 서명 인증서를 지정해 주세요.")
    if development and archive:raise ValueError("개발 앱은 정식 배포 파일에 포함하지 않습니다.")
    app = ROOT / ("BREMEN_DEV.app" if development else "BREMEN.app")
    with tempfile.TemporaryDirectory(prefix="orchestrator-build-") as tmp:
        work = Path(tmp)
        bundle = work / app.name / "Contents"
        exe, res = bundle / "MacOS", bundle / "Resources"
        exe.mkdir(parents=True)
        res.mkdir()
        for name in ("office", "ui"):
            shutil.copytree(ROOT / name, res / name, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store"))
        (res/"bin").mkdir()
        shutil.copy2(ROOT/"orchestrator",res/"bin/orchestrator")
        build_icons(work, res)
        plist = dict(CFBundleIdentifier="local.orchestrator.office", CFBundlePackageType="APPL",
                     CFBundleName="BREMEN", CFBundleDisplayName="BREMEN",
                     CFBundleExecutable="OrchestratorOffice", CFBundleIconFile="Bremen",
                     CFBundleShortVersionString=brand.VERSION, CFBundleVersion=brand.BUILD, CFBundleDevelopmentRegion="ko",
                     LSMinimumSystemVersion="12.0", LSApplicationCategoryType="public.app-category.productivity",
                     NSHighResolutionCapable=True, LSMultipleInstancesProhibited=True, NSPrincipalClass="NSApplication")
        if development:
            plist.update(CFBundleIdentifier="local.orchestrator.office.dev", CFBundleName="BREMEN_DEV",
                         CFBundleDisplayName="BREMEN_DEV", BremenPreviewStore="dev", BremenDevelopment=True)
        (bundle / "Info.plist").write_bytes(plistlib.dumps(plist))
        helpers = bundle / "Helpers"
        helpers.mkdir()
        targets = [(exe / "OrchestratorOffice", ["Office", "HostResources", "ArtifactPreview", "ConnectorKeychain", "ScreenCapture"]),
                   (helpers / "BremenPDF", ["PDFTool"]), (helpers / "Delivery", ["Delivery"])]
        for destination, sources in targets:
            binaries = []
            for arch in ("arm64","x86_64"):
                out = work / (destination.name+"-"+arch)
                subprocess.run(["xcrun","swiftc","-O","-module-cache-path",str(work/"cache"),"-target",arch+"-apple-macosx12.0",
                                *(str(ROOT / "mac" / (name+".swift")) for name in sources),"-o",str(out)],check=True)
                binaries.append(str(out))
            subprocess.run(["lipo","-create",*binaries,"-output",str(destination)],check=True)
        subprocess.run(["codesign","--force","--sign","-",str(helpers/"Delivery")],check=True)
        signing=["--options","runtime","--timestamp"] if identity!="-" else []
        subprocess.run(["codesign","--force","--sign",identity,*signing,str(helpers/"BremenPDF")],check=True)
        subprocess.run(["codesign","--force","--sign",identity,*signing,str(bundle.parent)],check=True)
        subprocess.run(["codesign", "--verify", "--strict", str(bundle.parent)], check=True)
        if notary_profile:
            notarize(bundle.parent,work,notary_profile)
        # Publish the verified bundle as a unit. Overlaying a previous build leaves
        # retired scripts in Resources and can invalidate the new signature.
        with tempfile.TemporaryDirectory(dir=ROOT,prefix="bremen-install-") as install_root:
            fresh,previous = Path(install_root)/app.name, Path(install_root)/"previous.app"
            subprocess.run(["ditto",str(bundle.parent),str(fresh)],check=True)
            subprocess.run(["codesign","--verify","--deep","--strict",str(fresh)],check=True)
            if notary_profile:
                subprocess.run(["xcrun","stapler","validate",str(fresh)],check=True)
            if app.exists():
                existing = plistlib.loads((app/"Contents/Info.plist").read_bytes())
                if app.is_symlink() or existing.get("CFBundleIdentifier") != plist["CFBundleIdentifier"]:
                    raise ValueError("같은 이름의 다른 앱이 있습니다. 기존 앱을 보존했습니다.")
                app.rename(previous)
            try:
                fresh.rename(app)
            except OSError:
                if previous.exists():
                    previous.rename(app)
                raise
        if archive:
            payload = work / "BREMEN"
            payload.mkdir()
            subprocess.run(["ditto",str(bundle.parent),str(payload / app.name)],check=True)
            shutil.copy2(ROOT / "README.md", payload / "README.md")
            shutil.copy2(ROOT / "orchestrator", payload / "orchestrator")
            src = payload / "source"
            for item in ("mac", "office", "ui", "tests"):
                shutil.copytree(ROOT / item, src / item, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store"))
            # Only ship the reference benchmark and example, not generated customer projects.
            bench = ROOT / "benchmarks"
            shutil.copytree(bench / "log_levels", src / "benchmarks/log_levels",
                            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store"))
            for example in bench.glob("후쿠오카_일정노선_한장예시.pptx"):
                shutil.copy2(example, src / "benchmarks" / example.name)
            shutil.copy2(ROOT / "README.md", src / "README.md")
            shutil.copy2(ROOT / "orchestrator", src / "orchestrator")
            zip_path = work / f"BREMEN-macOS-v{plist['CFBundleShortVersionString']}.zip"
            metadata_flags=[] if notary_profile else ["--norsrc"]
            subprocess.run(["ditto", "-c", "-k", *metadata_flags, "--keepParent", str(payload),
                            str(zip_path)], check=True)
            if notary_profile:
                extracted = work/"verify-package"
                subprocess.run(["ditto","-x","-k",str(zip_path),str(extracted)],check=True)
                subprocess.run(["xcrun","stapler","validate",str(extracted/"BREMEN"/app.name)],check=True)
            install_file(zip_path, ROOT / zip_path.name)
    print(app)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--zip", action="store_true")
    p.add_argument("--dev", action="store_true",help="Build a separate BREMEN_DEV.app with its own persistent workspace")
    p.add_argument("--refresh-brand", action="store_true", help="Regenerate the shared artwork only, without installing an app")
    p.add_argument("--sign-identity",default="-",help="Developer ID Application signing identity")
    p.add_argument("--notary-profile",help="notarytool Keychain profile for signed distribution")
    args=p.parse_args()
    if args.refresh_brand:
        with tempfile.TemporaryDirectory(prefix="bremen-icons-") as tmp:
            build_icons(Path(tmp), Path(tmp), ROOT / "ui")
    else:
        build(args.zip,args.sign_identity,args.notary_profile,args.dev)
