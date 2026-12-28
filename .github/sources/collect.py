#!/usr/bin/env python3
"""The sources of the third-party GPL and LGPL work in a published image, gathered from the image itself.

    python3 collect.py <image> <out dir> [--platform linux/amd64]... [--list]

It reads the image's file system (never runs it) for the exact versions it holds, then downloads each one's source
and build instructions: every Debian and Alpine source package, the Python packages under the GPL or LGPL, the
FFmpeg build inside PyAV, the libvips build inside sharp. <out dir>/MANIFEST.txt names every file with its SHA-256.
It stops red on anything it cannot fetch, and on a wheel with bundled libraries nobody has looked at yet.
--list prints what the image holds and downloads nothing. Needs Docker and Python 3.9, no packages.
"""

import argparse
import concurrent.futures
import hashlib
import json
import re
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

# Wheels that carry shared libraries of their own, each read once for what source it owes: av (its FFmpeg build,
# below), numpy (GCC's libgfortran and libquadmath, unmodified: their source is in Debian's gcc, fetched with the rest),
# psycopg2_binary (itself LGPL), pillow (permissive libraries only).
BUNDLES_KNOWN = {"av", "numpy", "pillow", "psycopg2_binary"}
AGENT = {"User-Agent": "postory-sources (https://github.com/postory-io/postory)"}
# The same files, byte for byte, at a second address, for a site GitHub's runners cannot always reach.
MIRRORS = {"https://cairographics.org/releases/pixman-": "https://www.x.org/releases/individual/lib/pixman-",
           "https://cairographics.org/releases/cairo-": "https://distfiles.macports.org/cairo/cairo-"}


def fetch(url: str, tries: int = 4) -> bytes:
    for site, mirror in MIRRORS.items():
        if url.startswith(site):
            try:
                return download(url, tries=1)
            except RuntimeError as error:
                print(f"{error}; from its mirror instead", flush=True)
                return download(mirror + url[len(site):], tries)
    return download(url, tries)


def download(url: str, tries: int) -> bytes:
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=AGENT), timeout=300) as answer:
                return answer.read()
        except Exception as error:  # a mirror's bad minute: try again, then say which address failed
            if attempt == tries - 1 or getattr(error, "code", None) == 404:
                raise RuntimeError(f"{url}: {error}") from error
            time.sleep(5 * (attempt + 1))


class Gone(RuntimeError):
    """A file its site did not give; ``path``: where it belongs."""

    def __init__(self, error: Exception, path: Path) -> None:
        super().__init__(str(error))
        self.path = path


def save(out: Path, url: str, name: str = "", sha256: str = "") -> None:
    path = out / (name or urllib.parse.unquote(url.split("?")[0].rstrip("/").rsplit("/", 1)[-1]))
    if path.exists():
        return
    try:
        data = fetch(url)
    except RuntimeError as error:
        raise Gone(error, path) from error
    if sha256 and hashlib.sha256(data).hexdigest() != sha256:
        raise RuntimeError(f"{url}: not the file its index names")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.with_name(path.name + ".part").write_bytes(data)
    path.with_name(path.name + ".part").rename(path)


def number(version: str) -> tuple:
    return tuple(int(part) for part in version.split("."))


def from_earlier(image: str, out: Path, gone: list) -> list:
    """The files their sites did not give, copied out of the newest earlier <image>-sources that holds them at the
    same path (its folder names the version, so it is the same file); returns the ones found in none of the last three."""
    repository, version = image.rsplit(":", 1)
    host, name = repository.split("/", 1)

    def ask(url: str, **headers: str) -> dict:
        with urllib.request.urlopen(urllib.request.Request(url, headers={**AGENT, **headers}), timeout=60) as answer:
            return json.loads(answer.read())

    token = ask(f"https://{host}/token?scope=repository:{name}:pull")["token"]
    tags = ask(f"https://{host}/v2/{name}/tags/list?n=1000", Authorization=f"Bearer {token}")["tags"]
    held = [tag[:-len("-sources")] for tag in tags if re.fullmatch(r"\d+\.\d+\.\d+-sources", tag)]
    left = list(gone)
    for earlier in sorted((v for v in held if number(v) < number(version)), key=number, reverse=True)[:3]:
        if not left:
            break
        source = f"{repository}:{earlier}-sources"
        subprocess.run(["docker", "pull", "-q", source], check=True, stdout=sys.stderr)
        box = subprocess.run(["docker", "create", source, "true"], check=True, capture_output=True,
                             text=True).stdout.strip()
        try:
            for path in list(left):
                path.parent.mkdir(parents=True, exist_ok=True)
                inside = path.relative_to(out).as_posix()
                if not subprocess.run(["docker", "cp", f"{box}:/{inside}", str(path)], capture_output=True).returncode:
                    print(f"{inside}: not on its site, taken from {source}", flush=True)
                    left.remove(path)
        finally:
            subprocess.run(["docker", "rm", box], check=True, stdout=subprocess.DEVNULL)
    return left


# ---- what the image holds -------------------------------------------------------------------------------------------

def fields(block: str) -> dict:
    found = {}
    for line in block.splitlines():
        if line[:1] not in (" ", "\t") and ":" in line:
            key, value = line.split(":", 1)
            found.setdefault(key, value.strip())
    return found


def inventory(image: str, platforms: list) -> dict:
    held = {"debian": set(), "alpine": set(), "release": "", "python": {}, "bundles": set(), "libvips": {}}
    for platform in platforms:
        subprocess.run(["docker", "pull", "-q", "--platform", platform, image], check=True, stdout=sys.stderr)
        box = subprocess.run(["docker", "create", "--platform", platform, image, "true"], check=True,
                             capture_output=True, text=True).stdout.strip()
        try:
            export = subprocess.Popen(["docker", "export", box], stdout=subprocess.PIPE)
            with tarfile.open(fileobj=export.stdout, mode="r|") as files:
                for member in files:
                    read_member(files, member, held)
            if export.wait():
                raise RuntimeError(f"docker export of {image} failed")
        finally:
            subprocess.run(["docker", "rm", box], check=True, stdout=subprocess.DEVNULL)
    return held


def read_member(files, member, held: dict) -> None:
    name = member.name
    if not member.isfile():
        return

    def text() -> str:
        return files.extractfile(member).read().decode("utf-8", "replace")

    if name == "var/lib/dpkg/status":
        for block in text().split("\n\n"):
            package = fields(block)
            if "Package" not in package or not package.get("Status", "").endswith(" installed"):
                continue
            source = package.get("Source", package["Package"])
            named = re.match(r"(\S+) \((.+)\)", source)
            held["debian"].add((named[1], named[2]) if named else
                               (source, re.sub(r"\+b\d+$", "", package["Version"])))
    elif name.endswith("lib/apk/db/installed"):
        for block in text().split("\n\n"):
            package = dict(line.split(":", 1) for line in block.splitlines() if line[1:2] == ":")
            if package:
                held["alpine"].add((package["o"], package["V"], package["c"]))
    elif name == "etc/alpine-release":
        held["release"] = "v" + ".".join(text().strip().split(".")[:2])
    elif re.search(r"site-packages/[^/]+\.dist-info/METADATA$", name):
        head = text().split("\n\n")[0].splitlines()
        licence = " ".join(line for line in head if re.match(r"(License|License-Expression|Classifier: License)", line))
        meta = fields("\n".join(head))
        held["python"][(meta["Name"], meta["Version"])] = bool(re.search(r"GPL|General Public", licence))
    elif found := re.search(r"site-packages/([^/]+)\.libs/(.+)$", name):
        held["bundles"].add(found[1])
    elif found := re.search(r"node_modules/@img/(sharp-libvips-[^/]+)/package\.json$", name):
        held["libvips"][found[1]] = json.loads(text())["version"]


# ---- their sources ---------------------------------------------------------------------------------------------------

def debian(out: Path, source: str, version: str) -> None:
    bare = version.split(":", 1)[-1]
    prefix = source[:4] if source.startswith("lib") else source[:1]
    folder = out / "debian" / f"{source}_{bare}"
    for pool in ("https://deb.debian.org/debian/pool/main",
                 "https://security.debian.org/debian-security/pool/updates/main"):
        base = f"{pool}/{prefix}/{source}"
        try:
            dsc = fetch(f"{base}/{source}_{urllib.parse.quote(bare)}.dsc", tries=2)
        except RuntimeError:
            continue
        listed = re.findall(r"^ ([0-9a-f]{64}) \d+ (\S+)$", dsc.decode("utf-8", "replace"), re.M)
        if not listed:
            raise RuntimeError(f"{source} {version}: its .dsc lists no files")
        for sha256, name in listed:
            save(folder, f"{base}/{urllib.parse.quote(name)}", name, sha256)
        (folder / f"{source}_{bare}.dsc").write_bytes(dsc)
        return
    # An older version than the mirrors keep: snapshot.debian.org holds every one.
    api = f"https://snapshot.debian.org/mr/package/{source}/{urllib.parse.quote(version)}/srcfiles?fileinfo=1"
    answer = json.loads(fetch(api))
    for item in answer["result"]:
        save(folder, f"https://snapshot.debian.org/file/{item['hash']}", answer["fileinfo"][item["hash"]][0]["name"])


def sdist(out: Path, name: str, version: str) -> None:
    releases = json.loads(fetch(f"https://pypi.org/pypi/{name}/{version}/json"))["urls"]
    archive = next(item for item in releases if item["packagetype"] == "sdist")
    save(out / "python", archive["url"], sha256=archive["digests"]["sha256"])


def github(repository: str, path: str, ref: str) -> str:
    return fetch(f"https://raw.githubusercontent.com/{repository}/{ref}/{path}").decode()


def pyav_ffmpeg(out: Path, av: str) -> list:
    """The FFmpeg that PyAV's wheel carries: its build scripts and patches, and every source they download."""
    named = json.loads(github("PyAV-Org/PyAV", "scripts/ffmpeg-latest.json", f"v{av}"))["url"]
    tag = re.search(r"/releases/download/([^/]+)/", named)[1]
    folder = out / f"pyav-ffmpeg-{tag}"
    scripts = "".join(github("PyAV-Org/pyav-ffmpeg", f"scripts/{file}", tag) for file in ("build-ffmpeg.py", "pkg.py"))
    urls = sorted(set(re.findall(r'source_url="(https://[^"]+)"', scripts)))
    if not any("x264" in url for url in urls) or not any("x265" in url for url in urls):
        raise RuntimeError(f"pyav-ffmpeg {tag}: its scripts name no x264 or x265 source")
    build = f"https://github.com/PyAV-Org/pyav-ffmpeg/archive/refs/tags/{tag}.tar.gz"
    return [(folder, build, f"build-scripts-{tag}.tar.gz")] + [(folder, url, "") for url in urls]


def sharp_libvips(out: Path, version: str) -> list:
    """The libvips build inside sharp: its build scripts, and every source and patch they download."""
    tag = f"v{version}"
    folder = out / f"sharp-libvips-{version}"
    script = github("lovell/sharp-libvips", "build/posix.sh", tag)
    values = dict(re.findall(r"^(VERSION_\w+)=(\S+)$",
                             github("lovell/sharp-libvips", "versions.properties", tag), re.M))

    def filled(url: str) -> str:
        url = re.sub(r"\$\(without_patch \$(\w+)\)", lambda m: values[m[1]].rsplit(".", 1)[0], url)
        url = re.sub(r"\$\(without_prerelease \$(\w+)\)", lambda m: values[m[1]].split("-")[0], url)
        url = re.sub(r"\$\{(\w+)//\./(.)\}", lambda m: values[m[1]].replace(".", m[2]), url)
        url = re.sub(r"\$\{(\w+)\}", lambda m: values[m[1]], url)
        if "$" in url:
            raise RuntimeError(f"sharp-libvips {tag}: an address this cannot fill in: {url}")
        return url

    build = f"https://github.com/lovell/sharp-libvips/archive/refs/tags/{tag}.tar.gz"
    jobs = [(folder, build, f"build-scripts-{version}.tar.gz")]
    for url in re.findall(r"\$CURL (https://[^\n]*?) \|", script):
        url = filled(url)
        base = url.rsplit("/", 1)[-1]
        # A bare "v1.2.3.tar.gz" says nothing: the project's name goes before it.
        project = url.split("/")[4] if "github.com" in url and "/releases/" not in url else ""
        jobs.append((folder, url, f"{project}-{base}" if project else base))
    if len(jobs) < 20:
        raise RuntimeError(f"sharp-libvips {tag}: only {len(jobs)} sources read from its build script")
    return jobs


def aports(folder: Path, origin: str, commit: str) -> None:
    """The package's folder of Alpine's aports at that commit, from its official GitHub mirror (the same commits):
    gitlab.alpinelinux.org answers GitHub's runners 418. Only that commit and that folder's files are downloaded."""
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as clone:
        def git(*words: str) -> str:
            for attempt in range(4):
                ran = subprocess.run(["git", "-C", clone, *words], capture_output=True, text=True)
                if not ran.returncode:
                    return ran.stdout
                time.sleep(5 * (attempt + 1))
            raise RuntimeError(f"aports {commit}: git {words[0]}: {ran.stderr.strip()[-300:]}")

        git("init", "-q")
        git("remote", "add", "origin", "https://github.com/alpinelinux/aports")
        git("config", "remote.origin.promisor", "true")
        git("config", "remote.origin.partialclonefilter", "blob:none")
        git("fetch", "-q", "--depth", "1", "--filter=blob:none", "origin", commit)
        for repository in ("main", "community"):
            if git("ls-tree", "--name-only", commit, f"{repository}/{origin}/APKBUILD").strip():
                git("archive", "--format=tar.gz", f"--prefix=aports-{commit}/",
                    "-o", str((folder / "aports.tar.gz").resolve()), commit, f"{repository}/{origin}")
                return
    raise RuntimeError(f"alpine {origin}: no APKBUILD at {commit}")


def alpine(out: Path, release: str, origin: str, version: str, commit: str) -> None:
    """One Alpine package: its aports folder at the commit it was built from, and the sources its APKBUILD names."""
    folder = out / "alpine" / f"{origin}-{version}"
    aports(folder, origin, commit)
    with tarfile.open(folder / "aports.tar.gz") as archive:
        recipe = next(m for m in archive.getmembers() if m.name.endswith(f"/{origin}/APKBUILD"))
        text = archive.extractfile(recipe).read().decode()
        local = {m.name.rsplit("/", 1)[-1] for m in archive.getmembers()}
    # sha512sums lists every source by the name it is saved under; what is not in the folder is on distfiles.
    sums = re.search(r'sha512sums="(.*?)"', text, re.S)
    for digest, name in re.findall(r"^([0-9a-f]{128})\s+(\S+)$", sums[1] if sums else "", re.M):
        if name in local:
            continue
        path = folder / name
        save(folder, f"https://distfiles.alpinelinux.org/distfiles/{release}/{urllib.parse.quote(name)}", name)
        if hashlib.sha512(path.read_bytes()).hexdigest() != digest:
            path.unlink()
            raise RuntimeError(f"alpine {origin}: {name} is not the file its APKBUILD names")


def downloads(out: Path, held: dict) -> list:
    """Every (what, function) there is to fetch."""
    jobs = [(f"debian {s} {v}", lambda s=s, v=v: debian(out, s, v)) for s, v in sorted(held["debian"])]
    jobs += [(f"alpine {o} {v}", lambda o=o, v=v, c=c: alpine(out, held["release"], o, v, c))
             for o, v, c in sorted(held["alpine"])]
    for (name, version), copyleft in sorted(held["python"].items()):
        if copyleft or name == "av":
            jobs.append((f"python {name} {version}", lambda n=name, v=version: sdist(out, n, v)))
        if name == "av":
            jobs += files(pyav_ffmpeg(out, version))
    for version in sorted(set(held["libvips"].values())):
        jobs += files(sharp_libvips(out, version))
    return jobs


def files(wanted: list) -> list:
    return [(url, lambda folder=folder, url=url, name=name: save(folder, url, name)) for folder, url, name in wanted]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("image")
    parser.add_argument("out", type=Path)
    parser.add_argument("--platform", action="append")
    parser.add_argument("--list", action="store_true")
    args = parser.parse_args()

    held = inventory(args.image, args.platform or ["linux/amd64", "linux/arm64"])
    print(f"{args.image}: {len(held['debian'])} Debian sources, {len(held['alpine'])} Alpine packages, "
          f"{len(held['python'])} Python packages ({sum(held['python'].values())} GPL or LGPL), "
          f"libvips {sorted(set(held['libvips'].values()))}", flush=True)
    unread = held["bundles"] - BUNDLES_KNOWN
    if unread:
        print(f"bundled libraries nobody has read the licences of: {sorted(unread)} (see BUNDLES_KNOWN)")
        return 1
    if not held["debian"] and not held["alpine"]:
        print("no package database found in the image")
        return 1
    if args.list:
        return 0

    args.out.mkdir(parents=True, exist_ok=True)
    failed, gone = [], {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        running = {pool.submit(work): what for what, work in downloads(args.out, held)}
        for done in concurrent.futures.as_completed(running):
            if isinstance(done.exception(), Gone):
                gone[done.exception().path] = f"{running[done]}: {done.exception()}"
            elif done.exception():
                failed.append(f"{running[done]}: {done.exception()}")
    if gone:
        failed += [gone[path] for path in from_earlier(args.image, args.out, list(gone))]
    lines = [f"Sources of the GPL and LGPL components of {args.image}", ""]
    for path in sorted(p for p in args.out.rglob("*") if p.is_file() and p.name != "MANIFEST.txt"):
        with path.open("rb") as handle:
            digest = hashlib.sha256()
            for block in iter(lambda: handle.read(1 << 20), b""):
                digest.update(block)
        lines.append(f"{digest.hexdigest()}  {path.relative_to(args.out)}")
    (args.out / "MANIFEST.txt").write_text("\n".join(lines) + "\n")
    size = sum(p.stat().st_size for p in args.out.rglob("*") if p.is_file())
    print(f"{len(lines) - 2} files, {size / 1e6:.0f} MB in {args.out}")
    for line in failed:
        print(f"FAILED {line}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
