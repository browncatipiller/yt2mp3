# PyInstaller recipe; run it through build.py.
import importlib.util
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules, copy_metadata

import yt2mp3
from yt2mp3.downloader import deno_path

ROOT = Path(SPECPATH).parent
sys.path.insert(0, SPECPATH)
from build_ffmpeg import PROGRAMS, build  # noqa: E402
from collect_licenses import collect  # noqa: E402

MACOS = sys.platform == "darwin"
ICON = str(ROOT / "packaging" / ("icon.icns" if MACOS else "icon.ico"))

# A yt-dlp downloaded later may use parts of the standard library that today's
# version doesn't, so the worker gets all of it that makes sense without a console.
SKIPPED = {
    "antigravity", "ensurepip", "idlelib", "lib2to3", "test", "this", "tkinter",
    "turtle", "turtledemo", "venv",
}
standard_library = []
for name in sorted(sys.stdlib_module_names - SKIPPED):
    if not name.startswith("_") and (found := importlib.util.find_spec(name)):
        package = found.submodule_search_locations
        standard_library += collect_submodules(name) if package else [name]

metadata = copy_metadata("yt-dlp") + copy_metadata("mutagen")
helper_data, helper_binaries, helper_modules = collect_all("yt_dlp_ejs")

gui = Analysis(
    [str(ROOT / "packaging/app_entry.py")],
    datas=[(str(ROOT / "src/yt2mp3/assets/*.png"), "yt2mp3/assets"), *metadata],
    excludes=["tkinter", "yt_dlp", "numpy"],
)
worker = Analysis(
    [str(ROOT / "packaging/worker_entry.py")],
    binaries=[
        (deno_path(), "."), *helper_binaries,
        *((str(build() / name), "ffmpeg") for name in PROGRAMS),
    ],
    datas=[*metadata, *helper_data],
    hiddenimports=[
        *standard_library, *collect_submodules("yt_dlp"), *collect_submodules("mutagen"),
        *helper_modules,
    ],
    excludes=["tkinter"],
)
licenses = Path(workpath) / "licenses"
collect(licenses, [
    source for _, source, kind in [*gui.binaries, *worker.binaries] if kind == "BINARY"
])

gui_exe = EXE(
    PYZ(gui.pure), gui.scripts, name="yt2mp3", exclude_binaries=True,
    console=False, icon=ICON,
)
# A console program, because yt-dlp talks to the app through its output.
worker_exe = EXE(
    PYZ(worker.pure), worker.scripts, name="yt2mp3-worker", exclude_binaries=True,
    console=True, icon=ICON,
)
files = COLLECT(
    gui_exe, worker_exe, gui.binaries, gui.datas, worker.binaries, worker.datas,
    Tree(str(licenses), prefix="licenses"),
    name="yt2mp3",
)
if MACOS:
    BUNDLE(
        files, name="yt2mp3.app", icon=ICON, bundle_identifier="io.github.yt2mp3",
        version=yt2mp3.__version__.split("rc")[0],
        info_plist={
            "LSMinimumSystemVersion": "14.0",
            "NSHighResolutionCapable": True,
            # PyInstaller sets this because the worker is a console program. macOS
            # would then not let the user type in the system's dialogs.
            "LSBackgroundOnly": False,
        },
    )
