"""Builds the installer for the system it runs on, into dist/.

    pip install -e ".[build]"
    python packaging/build.py

macOS gives a .pkg, Windows an .exe (needs Inno Setup 6) and Linux a .deb. The first
time, this also builds ffmpeg; see build_ffmpeg.py for what that needs.
"""

import json
import os
import platform
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image

from build_ffmpeg import test as test_ffmpeg
from yt2mp3 import __version__

HERE = Path(__file__).parent
ROOT = HERE.parent
DIST = ROOT / "dist"
NUMERIC = re.match(r"[\d.]*\d", __version__)[0]  # 1.0.0rc1 -> 1.0.0
ARCH = {"amd64": "x64", "x86_64": "x64", "aarch64": "arm64"}.get(
    platform.machine().lower(), platform.machine().lower()
)


def run(*command, **options):
    print("+", *command, flush=True)
    subprocess.run([str(part) for part in command], check=True, **options)


def freeze(work: Path) -> Path:
    """Runs PyInstaller, tests the result and returns its folder."""
    run(
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--log-level", "WARN",
        "--distpath", work / "dist", "--workpath", work / "build", HERE / "yt2mp3.spec",
        env={**os.environ, "PYINSTALLER_CONFIG_DIR": str(work / "cache")},
    )
    app = work / "dist" / ("yt2mp3.app" if sys.platform == "darwin" else "yt2mp3")
    programs = app / "Contents/MacOS" if sys.platform == "darwin" else app
    suffix = ".exe" if sys.platform == "win32" else ""
    licenses = app / "Contents/Resources" if sys.platform == "darwin" else app / "_internal"
    for name in ("LICENSE.txt", "README.txt", "mutagen", "Python", "ffmpeg"):
        if not (licenses / "licenses" / name).exists():
            sys.exit(f"The app doesn't include licenses/{name}")
    report = subprocess.check_output(
        [str(programs / f"yt2mp3-worker{suffix}"), "--self-test"], text=True
    )
    print(report)
    for name in ("deno", "ffmpeg", "ffprobe"):
        path = json.loads(report)[name]
        if not path or not Path(path).resolve().is_relative_to(app.resolve()):
            sys.exit(f"The app doesn't use its own {name}, but {path}")
    test_ffmpeg(Path(path).parent)
    # Comparing a sound with itself has to give a perfect fit.
    sound = work / "sound.wav"
    run(path.replace("ffprobe", "ffmpeg"), "-v", "error", "-f", "lavfi", "-i",
        "anoisesrc=duration=40:seed=1,tremolo=f=0.7:d=0.9", sound)
    report = json.loads(subprocess.check_output(
        [str(programs / f"yt2mp3-worker{suffix}"), "--match", str(sound), str(sound)], text=True
    ))
    if report.get("fit") != 100 or report["shift"]:
        sys.exit(f"The app can't compare songs: {report}")
    run(
        programs / f"yt2mp3{suffix}", "--smoke-test",
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"}, timeout=120,
    )
    return app


def build_macos(app: Path, work: Path) -> Path:
    root = work / "root"
    root.mkdir()
    run("ditto", app, root / app.name)
    run("codesign", "--verify", "--deep", "--strict", root / app.name)
    info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    if info.get("LSBackgroundOnly"):
        sys.exit("macOS would treat the app as a background program")

    # Without this, the installer may update a copy of the app found elsewhere.
    components = work / "components.plist"
    run("pkgbuild", "--analyze", "--root", root, components)
    entries = plistlib.loads(components.read_bytes())
    for entry in entries:
        entry["BundleIsRelocatable"] = False
    components.write_bytes(plistlib.dumps(entries))

    package = work / "yt2mp3.pkg"
    run(
        "pkgbuild", "--root", root, "--component-plist", components,
        "--identifier", "io.github.yt2mp3", "--version", NUMERIC,
        "--install-location", "/Applications", package,
    )
    requirements = work / "requirements.plist"
    requirements.write_bytes(
        plistlib.dumps({"os": ["14.0"], "arch": [platform.machine()]})
    )
    distribution = work / "distribution.xml"
    run(
        "productbuild", "--synthesize", "--product", requirements,
        "--package", package, distribution,
    )
    text = distribution.read_text()
    text = text.replace("</installer-gui-script>", "    <title>yt2mp3</title>\n</installer-gui-script>")
    distribution.write_text(text)
    output = DIST / f"yt2mp3-{__version__}-macos-{ARCH}.pkg"
    run("productbuild", "--distribution", distribution, "--package-path", work, output)
    return output


def build_windows(app: Path, work: Path) -> Path:
    compiler = shutil.which("iscc") or next(
        (
            path for variable in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")
            for path in Path(os.environ.get(variable, "C:/")).glob("**/Inno Setup 6/ISCC.exe")
        ),
        None,
    )
    if not compiler:
        sys.exit("Inno Setup 6 is needed: https://jrsoftware.org/isdl.php")
    name = f"yt2mp3-{__version__}-windows-{ARCH}-setup"
    run(
        compiler, f"/DAppVersion={__version__}", f"/DNumericVersion={NUMERIC}",
        f"/DSource={app}", f"/DIcon={HERE / 'icon.ico'}", f"/DOutput={DIST}", f"/DOutputName={name}",
        HERE / "windows.iss",
    )
    return DIST / f"{name}.exe"


def build_linux(app: Path, work: Path) -> Path:
    arch = subprocess.check_output(["dpkg", "--print-architecture"], text=True).strip()
    version = __version__.replace("rc", "~rc")  # sorts before the final release
    root = work / "deb"
    for folder in (
        "DEBIAN", "usr/bin", "usr/lib", "usr/share/applications",
    ):
        (root / folder).mkdir(parents=True)
    shutil.copytree(app, root / "usr/lib/yt2mp3", symlinks=True)
    documents = root / "usr/share/doc/yt2mp3"
    documents.mkdir(parents=True)
    shutil.copy(HERE / "debian-copyright", documents / "copyright")
    (root / "usr/bin/yt2mp3").symlink_to("../lib/yt2mp3/yt2mp3")
    shutil.copy(HERE / "yt2mp3.desktop", root / "usr/share/applications")
    assets = ROOT / "src/yt2mp3/assets"
    for size in (16, 32, 48, 512):
        folder = root / f"usr/share/icons/hicolor/{size}x{size}/apps"
        folder.mkdir(parents=True)
        if size == 512:
            Image.open(assets / "icon.png").resize((512, 512)).save(folder / "yt2mp3.png")
        else:
            shutil.copy(assets / f"icon-{size}.png", folder / "yt2mp3.png")
    size = sum(f.stat().st_size for f in root.rglob("*") if f.is_file()) // 1024
    control = (HERE / "debian-control").read_text()
    (root / "DEBIAN/control").write_text(
        control.format(version=version, arch=arch, size=size)
    )
    run("chmod", "-R", "u+rwX,go+rX,go-w", root)
    output = DIST / f"yt2mp3_{__version__}_{arch}.deb"
    run("dpkg-deb", "--build", "--root-owner-group", root, output)
    return output


def main():
    DIST.mkdir(exist_ok=True)
    # Built outside the project, because synced folders add file attributes that
    # break code signing on macOS.
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        work = Path(folder).resolve()
        app = freeze(work)
        if sys.platform == "darwin":
            output = build_macos(app, work)
        elif sys.platform == "win32":
            output = build_windows(app, work)
        else:
            output = build_linux(app, work)
    print(f"Built {output} ({output.stat().st_size / 1e6:.0f} MB)")


if __name__ == "__main__":
    main()
