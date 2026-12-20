# Third-party notices

Postory is licensed under the GNU Affero General Public License v3.0 or later ([LICENSE](LICENSE)). It includes, or
its container images contain, the third-party work listed here under its own licence. Packages installed by `pip` and
`npm` carry their own licence files inside the installed package; this file names what is copied into this repository
or built into the images in a way that needs a notice of its own.

## Fonts (SIL Open Font License 1.1)

The font files in `front/src/app/fonts/` and `front/public/fonts/` (including `front/public/fonts/cards/`) are
subsets of these families, each licensed under the SIL Open Font License, Version 1.1. The full licence text, with the
copyright lines, is in [LICENSES/OFL-1.1.txt](LICENSES/OFL-1.1.txt) and beside the files as `OFL.txt`.

| Family | Copyright | Files |
|---|---|---|
| Inter | Copyright 2016 The Inter Project Authors (https://github.com/rsms/inter) | `inter-*.woff2`, `cards/inter-500.ttf` |
| Manrope | Copyright 2018 The Manrope Project Authors (https://github.com/sharanda/manrope) | `manrope-*.woff2`, `cards/manrope-800.ttf` |
| Playfair Display | Copyright 2017 The Playfair Display Project Authors (https://github.com/clauseggers/Playfair-Display), Reserved Font Name "Playfair Display" | `playfair-display-*.woff2` |
| Geist Mono | Copyright (c) 2023 Vercel, in collaboration with basement.studio | `geist-mono-*.woff2` |

The files are the unmodified subsets Google Fonts serves for these families. A fork that changes a Playfair Display
file must not call the result "Playfair Display" (the Reserved Font Name).

## Icons in `front/src/components/ui/reactIconsSubset.ts`

These icons are copied verbatim from the [react-icons](https://github.com/react-icons/react-icons) 5.7.0 packs (react-icons
itself: MIT). Each icon stays under the licence of the set it comes from.

| Set | Icons | Licence | Attribution |
|---|---|---|---|
| Font Awesome Free 6 | `FaFilePdf`, `FaStripe`, `FaStripeS`, `FaXTwitter` | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) | Icons by Fonticons, Inc., [fontawesome.com](https://fontawesome.com). Unmodified. |
| Game Icons | `GiAmplitude` by Lord Berandas; `GiBrain`, `GiQuill` by Lorc | [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/) | From [game-icons.net](https://game-icons.net). Unmodified. |
| VS Code Codicons | `VscMcp`, `VscVscode` | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) | Copyright (c) Microsoft Corporation, [vscode-codicons](https://github.com/microsoft/vscode-codicons). Unmodified. |
| Remix Icon 4.2.0 | every `Ri…` icon | Apache License 2.0 ([LICENSES/Apache-2.0.txt](LICENSES/Apache-2.0.txt)); Remix Icon's releases since January 2026 carry their own Remix Icon License, which does not cover these 4.2.0 copies | Copyright Remix Design, [remixicon.com](https://remixicon.com). |
| Material Design Icons | every `Md…` icon | Apache License 2.0 ([LICENSES/Apache-2.0.txt](LICENSES/Apache-2.0.txt)) | Copyright Google LLC. |
| Simple Icons | every `Si…` icon | [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/) | [simpleicons.org](https://simpleicons.org). |
| Heroicons, Ionicons, Phosphor, Tabler | `Hi…`, `Io…`, `Pi…`, `Tb…` | MIT ([LICENSES/icons.txt](LICENSES/icons.txt)) | Each set's copyright line is in [LICENSES/icons.txt](LICENSES/icons.txt). |
| Lucide | `Lu…` | ISC ([LICENSES/icons.txt](LICENSES/icons.txt)) | Copyright Lucide Icons and Contributors. |
| Themify Icons | `Tfi…` | SIL Open Font License 1.1, as its upstream licenses the icon font (its code: MIT; react-icons lists the set as MIT) ([LICENSES/icons.txt](LICENSES/icons.txt), [LICENSES/OFL-1.1.txt](LICENSES/OFL-1.1.txt)) | [themify.me](https://themify.me/themify-icons). |

The brand icons (X, Instagram, Facebook, LinkedIn, Threads, TikTok, Pinterest, Bluesky, Mastodon, Telegram, Discord, YouTube,
OpenAI, Claude, Grok, Gemini, Notion and the others) depict marks that belong to their owners. They are used only to
name the service a feature connects to, never to suggest that its owner endorses Postory.

## Code that follows another project's published rules

- **twitter-text** (Copyright Twitter, Inc. and X Corp., [Apache License 2.0](https://github.com/twitter/twitter-text/blob/master/LICENSE)).
  The X character counting in `back/app/services/post_length.py` and `front/src/lib/postLength.ts` uses the
  weighting ranges and the link length of twitter-text's v3 configuration. No twitter-text code is copied.

## In the container images

The images built from `back/Dockerfile` and `front/Dockerfile` (and the prebuilt ones published for this repository)
contain these components besides Postory's own code:

| Component | Where | Licence |
|---|---|---|
| FFmpeg 7, as packaged by Debian (`apt-get install ffmpeg`), built with `--enable-gpl` and libx264, libx265 and other libraries | back image | GPL-2.0-or-later as built (FFmpeg itself LGPL-2.1-or-later) |
| PyAV and the FFmpeg libraries bundled in its wheel, including libx264 and libx265 | back image (`av` in `back/requirements.txt`) | PyAV: BSD-3-Clause; the bundled FFmpeg build: GPL-2.0-or-later (libx264, libx265: GPL-2.0-or-later) |
| libvips, as prebuilt by sharp (`@img/sharp-libvips-*`) | front image | LGPL-3.0-or-later |
| Debian 13 (`python:3.12-slim`) and Alpine (`node:22-alpine`) base system packages | both images | Each package's own licence, in `/usr/share/doc/*/copyright` (Debian) or the package metadata (Alpine) |

GPL and LGPL components are used unmodified, as separate libraries and programs, and stay under their own licences.

### Where to get their source

Every release publishes, beside each image and in the same registry, the sources and build scripts of the GPL and
LGPL components at the exact versions that image holds: `ghcr.io/postory-io/postory-back:<version>-sources` and
`ghcr.io/postory-io/postory-front:<version>-sources`. To copy them out:

```sh
docker create --name postory-sources ghcr.io/postory-io/postory-back:<version>-sources none
docker cp postory-sources:/. ./postory-sources && docker rm postory-sources
```

Version 1.0.0 has no such image; its sources are upstream, at the places below, and under the written offer.

- Debian packages: the exact versions are listed by `dpkg -l` inside the image; their source is at
  https://sources.debian.org and, for any past version, https://snapshot.debian.org.
- PyAV and its FFmpeg build: https://github.com/PyAV-Org/PyAV and https://github.com/PyAV-Org/pyav-ffmpeg, at the tag of
  the version pinned in `back/constraints.txt`.
- libvips as built for sharp: https://github.com/lovell/sharp-libvips, at the version pinned in `front/package-lock.json`.

**Written offer.** For three years after we publish an image, on request to the address in [SECURITY.md](SECURITY.md)
we will provide the complete corresponding source code of the GPL and LGPL components in that image, on a medium
customarily used for software interchange, for no more than our cost of physically performing the distribution.
