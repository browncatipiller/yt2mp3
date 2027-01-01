// The links in the page work without this. It points them at the newest release, and
// offers visitors the file for their system first.
"use strict";

const main = document.getElementById("main-download");
const note = document.getElementById("main-note");
const links = [...document.querySelectorAll("[data-file]")];

function offer() {
  const system = navigator.userAgent;
  const phone = /Android|iPhone|iPad|iPod/.test(system) ||
    (/Macintosh/.test(system) && navigator.maxTouchPoints > 1); // an iPad says it is a Mac
  if (phone) {
    note.textContent = "Free and open source. It runs on Windows, macOS and Linux computers, not on phones.";
  } else if (/Windows/.test(system)) {
    direct("windows-x64-setup.exe", "Download for Windows");
  } else if (/Macintosh/.test(system)) {
    // Browsers don't say which kind of Mac it is, so the visitor has to choose.
    main.textContent = "Download for Mac";
  } else if (/Ubuntu|Debian/.test(system)) {
    direct("amd64.deb", "Download for Linux");
  }
}

function direct(file, text) {
  main.href = links.find((link) => link.dataset.file === file).href;
  main.textContent = text;
}

async function newest() {
  const answer = await fetch("https://api.github.com/repos/browncatipiller/yt2mp3/releases?per_page=1");
  if (!answer.ok) return;
  const [release] = await answer.json();
  const found = links.map((link) =>
    release?.assets.find((asset) => asset.name.endsWith(link.dataset.file)));
  if (!found.every(Boolean)) return; // keep the links that work
  links.forEach((link, at) => { link.href = found[at].browser_download_url; });
  document.getElementById("version").textContent = release.tag_name.replace(/^v/, "");
}

offer();
newest().then(offer).catch(() => {}); // GitHub can't be reached: the links stay as they are
