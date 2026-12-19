"""Install the pinned Grok Build and Antigravity CLIs into the bridge image, each download checked by its digest.

Run by the Dockerfile with the build's TARGETARCH (amd64 or arm64), so the image builds on any computer Docker runs
on. A digest that does not match fails the build: nothing unchecked is ever installed. To move a pin, change the
version, URL and digest together (Grok: https://x.ai/cli/grok-<version>-linux-<arch>; Antigravity: the manifest
https://antigravity-cli-auto-updater-974169037036.us-central1.run.app/manifests/linux_<arch>.json gives both).
"""
import hashlib
import io
import os
import stat
import sys
import tarfile
import urllib.request

GROK = {
    "amd64": ("https://x.ai/cli/grok-1.0.104-linux-x86_64",
              "sha256", "04d1d6192c3e9f0f3ae1b646444309d79e6fa9ec02bbcc7ba57f384b8d0406b1"),
    "arm64": ("https://x.ai/cli/grok-1.0.104-linux-aarch64",
              "sha256", "001c0e0e1cafe59eebc10fee070037efe3df2b96484e50e502671c7f5a88391d"),
}
AGY = {
    "amd64": ("https://storage.googleapis.com/antigravity-public/antigravity-cli/1.5.25-4542227695927296/"
              "linux-x64/cli_linux_x64.tar.gz", "sha512",
              "b14aeb6be86ba4111ed327e18c6b7b624bb17d34dbf9d72b9e3abb77af7caf1108a45fe6f480764f1e95adeb684bc4112642"
              "bc0ce4d5a7637a6eef74edf85e0a"),
    "arm64": ("https://storage.googleapis.com/antigravity-public/antigravity-cli/1.5.25-4542227695927296/"
              "linux-arm/cli_linux_arm64.tar.gz", "sha512",
              "dc0b974affde9623b159eec34d72fd48f0d220538a7fa60c68ff78615e65b732a3e02069f0c46c3c7d25493a19f9a6da6"
              "fe60dd71d35dc3eb1dc5718b747d446"),
}


def fetch(url, algo, digest):
    with urllib.request.urlopen(url, timeout=600) as response:
        data = response.read()
    got = hashlib.new(algo, data).hexdigest()
    if got != digest:
        sys.exit(f"{url}: {algo} {got} is not the pinned {digest}")
    return data


def executable(path, data):
    with open(path, "wb") as f:
        f.write(data)
    os.chmod(path, 0o755)


def main(arch):
    if arch not in GROK:
        sys.exit(f"unsupported architecture {arch!r}: the bridge image builds for amd64 and arm64")
    executable("/usr/local/bin/grok", fetch(*GROK[arch]))
    with tarfile.open(fileobj=io.BytesIO(fetch(*AGY[arch])), mode="r:gz") as tar:
        member = next(m for m in tar.getmembers() if m.isfile() and os.path.basename(m.name) == "antigravity")
        os.makedirs("/opt/antigravity", exist_ok=True)
        executable("/opt/antigravity/antigravity", tar.extractfile(member).read())
    # `agy` always runs with its own login home on the volume (the bridge sets HOME to it as well).
    executable("/usr/local/bin/agy", b'#!/bin/sh\nHOME="${LOCAL_AI_GEMINI_HOME:-/auth/gemini}" '
                                     b'exec /opt/antigravity/antigravity "$@"\n')
    for path in ("/usr/local/bin/grok", "/opt/antigravity/antigravity", "/usr/local/bin/agy"):
        assert os.stat(path).st_mode & stat.S_IXUSR, path


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "")
