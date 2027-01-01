yt2mp3 is free software under the GNU General Public License, version 3 or any later
version (LICENSE.txt). Its source code: https://github.com/browncatipiller/yt2mp3

It includes the software below. Each folder holds the licence of the package it is
named after; the general licence texts are next to this file.

Qt and PySide6     LGPL 3.0      https://code.qt.io/cgit/pyside/pyside-setup.git
                                 https://download.qt.io/official_releases/qt/
                                 Parts of Qt by others:
                                 https://doc.qt.io/qt-6/licenses-used-in-qt.html
ffmpeg 9.1         LGPL 2.1+     The source code of the versions included is next to
LAME 4.1           LGPL 2+       the installers: https://github.com/browncatipiller/yt2mp3/releases
  (part of ffmpeg)               The build script is packaging/build_ffmpeg.py.
                                 On Linux, ffmpeg is used under the LGPL 3.0.
FFmpeg libraries   LGPL 2.1+     https://ffmpeg.org/download.html
  (part of Qt)
Python             PSF           https://www.python.org/downloads/source/
OpenSSL            Apache 2.0    https://openssl-library.org/source/
  (part of Python)
mutagen            GPL 2.0+      https://github.com/quodlibet/mutagen
yt-dlp             Unlicense     https://github.com/yt-dlp/yt-dlp
yt-dlp-ejs         Unlicense,    https://github.com/yt-dlp/ejs
                   MIT and ISC
Deno               MIT           https://github.com/denoland/deno
certifi            MPL 2.0       https://github.com/certifi/python-certifi
PyObjC (macOS)     MIT           https://github.com/ronaldoussoren/pyobjc
PyWinRT (Windows)  MIT           https://github.com/pywinrt/pywinrt
PyInstaller        GPL 2.0+ with https://github.com/pyinstaller/pyinstaller
  (starts the app) an exception for the apps it builds

The Linux version also includes libraries from the system it was built on. Their
licences are in the "system" folder.
