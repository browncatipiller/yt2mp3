"""Updates packages from PyPI when the app starts."""

import hashlib
import io
import json
import os
import re
import shutil
import ssl
import sys
import tempfile
import urllib.request
import zipfile

import certifi

from yt2mp3 import packages, system


def fetch(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "yt2mp3"})
    context = ssl.create_default_context(cafile=certifi.where())
    with urllib.request.urlopen(request, timeout=10, context=context) as response:
        return response.read()


def release(name: str, version: str = "") -> dict:
    """PyPI's description of a version of a package, or of the latest one."""
    path = f"{name}/{version}" if version else name
    return json.loads(fetch(f"https://pypi.org/pypi/{path}/json"))


def update() -> list[str]:
    """Updates what is out of date and returns a line about each change."""
    if not system.FROZEN and sys.prefix == sys.base_prefix:
        return ["Not running in a virtual environment, so packages were not updated."]
    names = packages.UPDATABLE if system.FROZEN else (*packages.UPDATABLE, "deno")
    outdated = []
    for name in names:
        latest = release(name)
        old, new = packages.installed(name), latest["info"]["version"]
        if packages.version_key(new) > packages.version_key(old):
            outdated.append((name, old, new, latest))
    if outdated and not system.FROZEN:
        upgrade_environment([name for name, *_ in outdated])
    elif outdated:
        for name, _, _, latest in outdated:
            install(name, latest)
    return [f"Updated {name} from {old} to {new}" for name, old, new, _ in outdated]


def upgrade_environment(names: list[str]):
    # The extras keep yt-dlp's companion packages at the versions it expects.
    wanted = ["yt-dlp[default,deno]" if name == "yt-dlp" else name for name in names]
    result = system.run_hidden([
        sys.executable, "-m", "pip", "install", "--upgrade",
        "--disable-pip-version-check", *wanted,
    ])
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or "pip failed")


def wheel(details: dict) -> bytes:
    """Downloads a package's universal wheel and verifies its checksum."""
    for file in details["urls"]:
        if file["filename"].endswith("-none-any.whl"):
            data = fetch(file["url"])
            if hashlib.sha256(data).hexdigest() != file["digests"]["sha256"]:
                raise RuntimeError(f"{file['filename']} is damaged")
            return data
    raise RuntimeError(f"{details['info']['name']} has no universal wheel")


def install(name: str, latest: dict):
    """Unpacks a package into the data folder, but only keeps it if it works."""
    version = latest["info"]["version"]
    wheels = [latest]
    for requirement in latest["info"]["requires_dist"] or []:
        # yt-dlp only works with one exact version of its JavaScript helpers.
        if pin := re.match(r"(yt-dlp-ejs)==([\w.]+)", requirement):
            wheels.append(release(*pin.groups()))
            break

    folder = packages.folder()
    folder.mkdir(parents=True, exist_ok=True)
    trial = tempfile.mkdtemp(prefix="new-", dir=folder)
    try:
        for details in wheels:
            with zipfile.ZipFile(io.BytesIO(wheel(details))) as archive:
                archive.extractall(trial)
        check(name, version, trial)
        target = folder / f"{name}-{version}"
        if not target.exists():
            os.rename(trial, target)
    finally:
        shutil.rmtree(trial, ignore_errors=True)
    for old in folder.glob(f"{name}-[0-9]*"):
        if old != target:
            shutil.rmtree(old, ignore_errors=True)


def check(name: str, version: str, trial: str):
    result = system.run_hidden(
        [*system.worker_command(), "--self-test"],
        env={**os.environ, packages.TRIAL: trial}, timeout=120,
    )
    try:
        found = json.loads(result.stdout)[name]
    except (ValueError, KeyError):
        found = "0"
    if packages.version_key(found) != packages.version_key(version):
        raise RuntimeError(
            f"{name} {version} doesn't work with this version of the app"
        )
