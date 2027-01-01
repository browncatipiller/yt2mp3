"""Builds the ffmpeg and ffprobe that the installers include, into build/ffmpeg/.

    python packaging/build_ffmpeg.py            build, unless it is already done
    python packaging/build_ffmpeg.py --sources  only put the source code in dist/

Building from source gives every system the same version, without the parts under
licences that restrict the app. It needs a C compiler and make, nasm on Intel
processors, and:

    Linux    zlib1g-dev and libssl-dev
    Windows  MSYS2 in C:\\msys64 (or $MSYS2); its packages are installed automatically
"""

import hashlib
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).parents[1]
OUTPUT = ROOT / "build/ffmpeg"
SOURCES = {
    "https://ffmpeg.org/releases/ffmpeg-9.1.tar.xz":
        "1a4d394ae63d190a526cd052eb4415c156b5c5e2df37efab41a7de0b8fde2433",
    "https://downloads.sourceforge.net/project/lame/lame/4.1/lame-4.1.tar.gz":
        "9e429838b6f7d222c1c8b13aba22adf51a3dbb5e85ef835a1a9dc3d17967bb11",
}
WINDOWS = sys.platform == "win32"
PROGRAMS = ["ffmpeg.exe", "ffprobe.exe"] if WINDOWS else ["ffmpeg", "ffprobe"]

# Encrypted connections, which ffmpeg needs to record live streams.
TLS = {
    "win32": "--enable-schannel",
    "darwin": "--enable-securetransport",
    "linux": "--enable-openssl --enable-version3",
}[sys.platform]
LINK = "-static" if WINDOWS else ""
COMPILE = "-O2 -mmacosx-version-min=14.0" if sys.platform == "darwin" else "-O2"

SCRIPT = f"""
set -e
export CFLAGS="{COMPILE}" LDFLAGS="{LINK}"
top=$PWD
jobs=$(getconf _NPROCESSORS_ONLN 2>/dev/null || nproc)
mkdir lame ffmpeg
tar xf lame-*.tar.gz -C lame --strip-components 1
tar xf ffmpeg-*.tar.xz -C ffmpeg --strip-components 1

cd "$top/lame"
./configure --prefix="$top/prefix" --disable-shared --enable-static \\
    --disable-frontend --disable-decoder --disable-dependency-tracking
make -j$jobs
make install

cd "$top/ffmpeg"
./configure --prefix="$top/prefix" --disable-autodetect --disable-ffplay \\
    --disable-doc --disable-debug --enable-zlib --enable-libmp3lame {TLS} \\
    --extra-cflags="-I$top/prefix/include {COMPILE}" \\
    --extra-ldflags="-L$top/prefix/lib {LINK} {COMPILE if sys.platform == 'darwin' else ''}" \\
    || {{ tail -40 ffbuild/config.log; exit 1; }}
make -j$jobs
"""


def fingerprint() -> str:
    """Changes when this file or the kind of computer does."""
    return hashlib.sha256(
        Path(__file__).read_bytes() + platform.machine().encode()
    ).hexdigest()


def download(folder: Path):
    for url, checksum in SOURCES.items():
        target = folder / url.rsplit("/", 1)[1]
        with urllib.request.urlopen(url, timeout=60) as response:
            data = response.read()
        if hashlib.sha256(data).hexdigest() != checksum:
            sys.exit(f"{target.name} is not the expected file")
        target.write_bytes(data)


def shell(script: str, folder: Path):
    file = folder / "script.sh"
    file.write_text(script, newline="\n")
    if not WINDOWS:
        subprocess.run(["sh", file.name], cwd=folder, check=True)
        return
    bash = Path(os.environ.get("MSYS2", "C:/msys64")) / "usr/bin/bash.exe"
    if not bash.exists():
        sys.exit("MSYS2 is needed to build ffmpeg: https://www.msys2.org")
    subprocess.run(
        [str(bash), "-l", file.name], cwd=folder, check=True,
        env={**os.environ, "MSYSTEM": "UCRT64", "CHERE_INVOKING": "1"},
    )


def test(folder: Path):
    """Converts sound and pictures the way a download does."""
    ffmpeg, ffprobe = (str(folder / name) for name in PROGRAMS)
    with tempfile.TemporaryDirectory() as work:
        def make(*arguments):
            subprocess.run([ffmpeg, "-v", "error", *arguments], cwd=work, check=True)

        make("-f", "lavfi", "-i", "testsrc=d=1", "-frames:v", "1", "a.png")
        make("-i", "a.png", "a.jpg")
        make("-f", "lavfi", "-i", "sine=d=2", "-b:a", "320k", "a.mp3")
        make("-i", "a.mp3", "-i", "a.jpg", "-map", "0", "-map", "1", "-c", "copy", "b.mp3")
        found = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "stream=codec_name,bit_rate",
             "-of", "csv=p=0", "b.mp3"],
            cwd=work, check=True, capture_output=True, text=True,
        ).stdout.split()
    if found[0] != "mp3,320000" or not found[1].startswith("mjpeg"):
        sys.exit(f"ffmpeg does not work: {found}")
    listed = {
        kind: subprocess.run(
            [ffmpeg, "-v", "error", f"-{kind}"], check=True, capture_output=True, text=True
        ).stdout.split()
        for kind in ("decoders", "protocols")
    }
    for kind, name in (
        ("decoders", "opus"), ("decoders", "aac"), ("decoders", "webp"),
        ("protocols", "https"),
    ):
        if name not in listed[kind]:
            sys.exit(f"ffmpeg was built without {name}")


def build() -> Path:
    """Returns the folder with the programs, building them first if needed."""
    stamp = OUTPUT / "fingerprint"
    if stamp.exists() and stamp.read_text() == fingerprint():
        return OUTPUT
    # Not in the project folder, because these build systems can't handle spaces.
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        work = Path(folder).resolve()
        download(work)
        if WINDOWS:
            packages = " ".join(
                f"mingw-w64-ucrt-x86_64-{name}" for name in ("gcc", "nasm", "zlib", "pkgconf")
            )
            shell(f"pacman -S --needed --noconfirm make diffutils tar xz {packages}", work)
        shell(SCRIPT, work)
        shutil.rmtree(OUTPUT, ignore_errors=True)
        (OUTPUT / "licenses").mkdir(parents=True)
        for name in PROGRAMS:
            shutil.copy(work / "ffmpeg" / name, OUTPUT)
        shutil.copy(work / "lame/COPYING", OUTPUT / "licenses/LAME-COPYING.txt")
        for name in ("LICENSE.md", "COPYING.LGPLv2.1", "COPYING.LGPLv3"):
            shutil.copy(work / "ffmpeg" / name, OUTPUT / "licenses")
    test(OUTPUT)
    stamp.write_text(fingerprint())
    return OUTPUT


if __name__ == "__main__":
    if "--sources" in sys.argv:
        (ROOT / "dist").mkdir(exist_ok=True)
        download(ROOT / "dist")
    else:
        print(build())
