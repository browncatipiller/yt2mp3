"""Gathers the licences of everything the installers include."""

import re
import shutil
import subprocess
import sys
import sysconfig
from importlib import metadata
from pathlib import Path

from build_ffmpeg import build
from packaging.requirements import Requirement

HERE = Path(__file__).parent
IN_README = {"pyside6-addons", "pyside6-essentials", "shiboken6"}  # ship no licence file


def dependencies(name: str, extras=(), seen=None) -> set[str]:
    """The names of a package and everything it needs on this system."""
    seen = {} if seen is None else seen
    key = (re.sub(r"[-_.]+", "-", name).lower(), tuple(sorted(extras)))
    if key not in seen:
        seen[key] = True
        for text in metadata.requires(name) or []:
            need = Requirement(text)
            if not need.marker or any(
                need.marker.evaluate({"extra": extra}) for extra in ("", *extras)
            ):
                dependencies(need.name, need.extras, seen)
    return {name for name, _ in seen}


def package_licenses(name: str) -> list[Path]:
    return [
        Path(file.locate()) for file in metadata.files(name) or []
        if ".dist-info" in str(file)
        and re.match(r"(licen[cs]e|copying|notice|authors)", file.name, re.IGNORECASE)
    ]


def system_licenses(libraries) -> dict[str, Path]:
    """Maps the Debian packages that own these libraries to their licence files."""
    found = {}
    for library in {str(Path(path).resolve()) for path in libraries}:
        if not library.startswith(("/lib/", "/usr/lib/")):
            continue
        # Packages may list a file under /lib that is really in /usr/lib.
        for path in (library, library.removeprefix("/usr")):
            owner = subprocess.run(["dpkg", "-S", path], capture_output=True, text=True)
            if owner.returncode == 0:
                name = owner.stdout.split(":")[0]
                found[name] = Path("/usr/share/doc") / name / "copyright"
                break
        else:
            sys.exit(f"No package owns {library}, so its licence is unknown")
    return found


def collect(target: Path, libraries=()):
    shutil.rmtree(target, ignore_errors=True)
    shutil.copytree(HERE / "licenses", target)
    shutil.copy(HERE.parent / "LICENSE", target / "LICENSE.txt")

    stdlib = Path(sysconfig.get_path("stdlib"))
    python = [stdlib / "LICENSE.txt", stdlib.parent / "LICENSE.txt"]
    sources = {"Python": [next(path for path in python if path.is_file())]}
    for name in dependencies("yt2mp3") - IN_README - {"yt2mp3"} | {"pyinstaller"}:
        sources[name] = package_licenses(name)
        if not sources[name] and name.startswith("pyobjc-"):
            sources[name] = [HERE / "licenses/PyObjC-MIT.txt"]  # one project, one licence
        if not sources[name]:
            sys.exit(f"{name} has no licence file; add it to packaging/licenses")
    sources["ffmpeg"] = sorted((build() / "licenses").iterdir())
    if sys.platform == "linux":
        for name, path in system_licenses(libraries).items():
            sources[f"system/{name}"] = [path]
    for name, files in sources.items():
        (target / name).mkdir(parents=True)
        for file in files:
            shutil.copy(file, target / name)
