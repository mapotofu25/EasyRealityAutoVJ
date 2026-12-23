"""Assemble an offline app on macOS from CPython standalone and target wheels."""
import os,sys,subprocess,shutil,plistlib,tarfile,platform
from pathlib import Path
from PIL import Image

ROOT=Path(__file__).resolve().parents[1]
def build(arch,cache,out):
    assert sys.platform=="darwin" and arch in ("x86_64","arm64")
    arm=arch=="arm64"
    name="EasyRealityLibrary"
    dest=out/arch
    app=dest/(name+".app")
    contents=app/"Contents"
    mac=contents/"MacOS"
    res=contents/"Resources"
    mac.mkdir(parents=True)
    res.mkdir()
    with tarfile.open(cache/("arm.tar.gz" if arm else "python.tar.gz")) as tar:
        tar.extractall(res,filter="data")
    python=res/"python/bin/python3.12"
    with python.open("rb") as f:
        assert f.read(4)==bytes.fromhex("cffaedfe")
        assert int.from_bytes(f.read(4),"little")== (0x100000c if arm else 0x1000007)
    site=res/"python/lib/python3.12/site-packages"
    wheels=cache/("arm" if arm else "wheels")
    packages=[]
    for file in sorted(wheels.glob("*.whl")):
        if file.name.split("-")[0].lower() in ("pefile","pyreadline3","pywin32_ctypes","macholib","altgraph","pyinstaller","pyinstaller_hooks_contrib","setuptools"):
            continue
        packages.append(str(file))
    subprocess.run([sys.executable,"-m","pip","install","--no-index","--disable-pip-version-check",
        "--no-compile","--no-deps","--only-binary=:all:","--target",str(site),
        "--platform","macosx_14_0_"+arch,*packages],check=True)
    for folder in ("src","assets","macos"):
        shutil.copytree(ROOT/folder,res/folder,ignore=shutil.ignore_patterns("__pycache__"))
    for model in ("type_model6.npz","type_model9_ui.npz"):
        assert (res/"src/models"/model).is_file(),model
    with Image.open(ROOT/"assets/erlib.ico") as im:
        im.convert("RGBA").resize((1024,1024),Image.Resampling.LANCZOS).save(res/"erlib.icns")
    with (contents/"Info.plist").open("wb") as f:
        plistlib.dump(dict(CFBundleExecutable=name,CFBundleName=name,CFBundleDisplayName=name,
            CFBundleIdentifier="com.easyreality.erlib",CFBundlePackageType="APPL",
            CFBundleShortVersionString="1.6",CFBundleVersion="1.6.0",CFBundleIconFile="erlib.icns",
            NSHighResolutionCapable=True,LSMinimumSystemVersion="14.0",
            NSPrincipalClass="NSApplication"),f)
    exe=mac/name
    exe.write_text("""#!/bin/sh
set -eu
root="$(cd "$(dirname "$0")/../Resources" && pwd)"
export PYTHONNOUSERSITE=1
unset PYTHONHOME PYTHONPATH
exec "$root/python/bin/python3.12" -E -s -B "$root/macos/launch.py" "$@"
""")
    exe.chmod(0o755)
    if arch==platform.machine():
        subprocess.run([str(exe),"--erlib-self-test"],check=True,timeout=420)
    archive=dest/f"{name}-1.6-macOS-{arch}.zip"
    subprocess.run(["ditto","-c","-k","--keepParent",str(app),str(archive)],check=True)
    shutil.copyfile(archive,cache/archive.name)
    print("Built",arch,flush=True)

if __name__=="__main__":
    build(sys.argv[1],Path(sys.argv[2]),Path(sys.argv[3]))
