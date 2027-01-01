"""The "001 - " numbers in front of file names.

The functions that change numbers return a plan, {old path: new path}, which
apply_renames carries out.
"""

import os
import re
from pathlib import Path

NUMBERED = re.compile(r"(\d{3})( - .*\.mp[34])$", re.IGNORECASE)


def number_of(path: str) -> int | None:
    match = NUMBERED.match(os.path.basename(path))
    return int(match[1]) if match else None


def with_number(path: str, number: int) -> str:
    folder, name = os.path.split(path)
    return os.path.join(folder, f"{number:03}{name[3:]}")


def numbered_files(folder: str) -> list[str]:
    """The paths of all numbered files, in order."""
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    names = sorted(filter(NUMBERED.match, names), key=str.casefold)
    return [os.path.join(folder, name) for name in names]


def next_number(folder: str) -> int:
    """The number after the highest one, or 1 if there is none."""
    return max(map(number_of, numbered_files(folder)), default=0) + 1


def is_unused(path: str) -> bool:
    """Whether the path has a number that no file in its folder has."""
    number = number_of(path)
    used = map(number_of, numbered_files(os.path.dirname(path)))
    return number is not None and number not in used


def close_gap(folder: str, number: int) -> dict[str, str]:
    """Lowers all numbers after this one."""
    return {
        path: with_number(path, number_of(path) - 1)
        for path in numbered_files(folder) if number_of(path) > number
    }


def open_gap(folder: str, number: int) -> dict[str, str]:
    """Raises this number and all after it."""
    files = [path for path in numbered_files(folder) if number_of(path) >= number]
    if files and number_of(files[-1]) >= 999:
        raise OSError("the numbers would go past 999")
    return {path: with_number(path, number_of(path) + 1) for path in files}


def move(path: str, before: str | None) -> dict[str, str]:
    """Puts a file before another one, or last. The same numbers stay in use."""
    files = numbered_files(os.path.dirname(path))
    numbers = [number_of(file) for file in files]
    files.remove(path)
    files.insert(files.index(before) if before else len(files), path)
    plan = {file: with_number(file, number) for file, number in zip(files, numbers)}
    return {old: new for old, new in plan.items() if old != new}


def apply_renames(renames: dict[str, str]):
    """Renames all files, or none if something is in the way."""
    for new in renames.values():
        if new not in renames and os.path.exists(new):
            raise FileExistsError(f"{os.path.basename(new)} already exists")
    if len(set(renames.values())) < len(renames):
        raise FileExistsError("two files would get the same name")
    done = []
    try:
        for old, new in steps(renames):
            os.rename(old, new)
            done.append((old, new))
    except OSError:
        for old, new in reversed(done):
            os.rename(new, old)
        raise


def steps(renames: dict[str, str]) -> list[tuple[str, str]]:
    """Orders renames so that every new name is free when it is needed."""
    result, waiting = [], dict(renames)
    while waiting:
        chain = [next(iter(waiting))]
        while (new := waiting[chain[-1]]) in waiting and new != chain[0]:
            chain.append(new)
        moves = [(old, waiting.pop(old)) for old in reversed(chain)]
        if new == chain[0]:  # a circle, so the first one has to wait somewhere
            old = moves[0][0]
            aside = str(Path(old).with_name(".yt2mp3-moving"))
            moves = [(old, aside), *moves[1:], (aside, new)]
        result += moves
    return result
