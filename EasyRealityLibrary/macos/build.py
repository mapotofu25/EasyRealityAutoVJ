"""Native macOS build. Execute with a Python 3.12 process of the target CPU."""
import os
import platform
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
NAME = "EasyRealityLibrary"

def run(*cmd, **kwargs):
    subprocess.run(cmd, cwd=ROOT, check=True, **kwargs)

def build():
    if sys.platform != "darwin" or sys.version_info[:2] != (3,12):
        raise SystemExit("Run with macOS Python 3.12")
    arch = platform.machine()
    if arch not in ("arm64","x86_64"):
        raise SystemExit(arch)
    from PIL import Image
    sys.path.insert(0,str(ROOT/"tools"))
    from build_erlib_exe import _HIDDEN
    out = ROOT / "output" / arch
    out.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="erlib-") as tmp:
        stage = Path(tmp)
        env = dict(os.environ,LOCALAPPDATA=tmp,APPDATA=tmp,AUTO_VJ_DATA_DIR=tmp)
        py = ["/usr/bin/arch","-"+arch,sys.executable,"-B"]
        run(*py,"tools/test_erlib16.py","-v",env=env,timeout=240)
        run(*py,"macos/launch.py","--erlib-self-test",env=env,timeout=240)
        icon = stage/"erlib.icns"
        with Image.open(ROOT/"assets"/"erlib.ico") as image:
            image.convert("RGBA").resize((1024,1024),Image.Resampling.LANCZOS).save(icon)
        opts = ["--windowed","--onedir","--noupx","--name",NAME,
            "--target-architecture",arch,"--osx-bundle-identifier","com.easyreality.erlib",
            "--icon",str(icon),"--paths",str(ROOT/"src"),"--paths",str(HERE),
            "--add-data",str(ROOT/"assets")+":assets",
            "--add-data",str(HERE/"windows.eravjlib")+":.",
            "--add-data",str(ROOT/"src/models/*.npz")+":models",
            "--collect-binaries","onnxruntime","--exclude-module","av",
            "--exclude-module","cv2","--workpath",str(stage/"work"),
            "--specpath",str(stage),"--distpath",str(stage/"dist")]
        for name in _HIDDEN:
            opts += ["--hidden-import",name]
        run(*py,"-m","PyInstaller",*opts,str(HERE/"launch.py"),env=env)
        app = stage/"dist"/(NAME+".app")
        exe = app/"Contents"/"MacOS"/NAME
        run("lipo","-verify_arch",arch,str(exe))
        run("codesign","--verify","--deep","--strict",str(app))
        run(str(exe),"--erlib-self-test",env=env,timeout=300)
        dest = out/f"{NAME}-1.6-macOS-{arch}.zip"
        run("ditto","-c","-k","--keepParent",str(app),str(stage/"checked.zip"))
        import shutil
        if dest.exists():
            raise FileExistsError(dest)
        shutil.move(stage/"checked.zip",dest)
        print(dest,flush=True)

if __name__ == "__main__":
    build()
