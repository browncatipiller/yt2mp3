"""Runs yt-dlp, and the comparison of two songs, in a process of its own.

That keeps the window responsive, makes cancelling safe, and lets an updated yt-dlp
take effect without restarting the app.
"""

import json
import shutil
import sys

from yt2mp3 import packages, system


def self_test():
    """Imports everything a download needs and prints the versions."""
    import mutagen.mp3
    import mutagen.mp4
    import yt_dlp.version
    import yt_dlp_ejs  # noqa: F401
    import numpy

    from yt2mp3.downloader import deno_path

    system.prepare_environment()
    print(json.dumps({
        "yt-dlp": yt_dlp.version.__version__,
        "mutagen": mutagen.version_string,
        "numpy": numpy.__version__,
        "deno": deno_path(),
        "ffmpeg": shutil.which("ffmpeg"),
        "ffprobe": shutil.which("ffprobe"),
    }))


def main():
    packages.activate()
    if sys.argv[1:] == ["--self-test"]:
        self_test()
    elif sys.argv[1:2] == ["--match"]:
        from yt2mp3 import match

        system.prepare_environment()
        match.main(*sys.argv[2:4])
    else:
        import yt_dlp

        yt_dlp.main()


if __name__ == "__main__":
    main()
