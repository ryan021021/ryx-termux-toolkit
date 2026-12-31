<p align="center"><img src="assets/banner.svg" alt="KRAKEN MESH. MANY DEVICES. ONE SWARM. YOUR RULES." width="640"></p>

<p align="center"><a href="README.md">Português</a> · <b>English</b></p>

# KRAKEN MESH

Turns an Android phone into a server of your own. It hosts programs, AI agents and bots, restarts whatever goes down, and joins
other phones, with no root and no rented VPS. You control it all from a panel, on the phone itself or from a computer.

The package and the command are called `ryx`. It runs on [Termux](https://termux.dev), using only the Python standard library.
The interface and most documents are in Brazilian Portuguese.

> **Experimental (v0.1.0), no release yet.** Proven on one Galaxy A15 with Android 16, and not yet on any other phone. What passed,
> what failed and what was never tested is listed in [Compatibility](docs/reference/COMPATIBILITY.md).

<p align="center"><img src="assets/telas/inicio-computador.jpg" alt="The panel on a computer: server up, battery, memory, disk and temperature" width="860"></p>
<p align="center"><sub>The real page with a sample phone: the numbers are made up.</sub></p>

## What it does

| | |
|---|---|
| **Server** | each program becomes a service that comes back by itself, with memory, logs and backups in view |
| **Store** | all of Termux's signed sources, plus pinned npm and PyPI programs, already set up and running |
| **AI** | sign in to several services, chat, run scheduled agents and Telegram bots |
| **Mesh** | join phones with a code and a yes; each one can only do on another what you allowed |
| **Computer** | show a QR code, scan it with the phone, and open its panel in a window through an encrypted tunnel |
| **Files and Git** | upload, edit and download files; find a GitHub project and put it online |

There is no central server. Each phone rules itself and keeps working if the others disappear.

## Getting started

On the phone, in Termux:

```sh
pkg install python git
git clone https://github.com/ryan021021/ryx-termux-toolkit && cd ryx-termux-toolkit
sh install.sh --dry-run     # shows what it would do
sh install.sh               # shows, asks, installs
ryx app install --apply --yes && ryx app open --browser
```

There is also an Android app that sets everything up without commands. It has no public build yet;
[Installation](docs/guides/INSTALLATION.md) explains how to build it. To control the phone from Windows or Linux, run
`python scripts/montar_pc.py` and open what it creates in `dist/`.

## Security

- **Nothing is written unless you ask.** Every command that writes is a dry run until you pass `--apply`; sensitive ones also need `--yes`.
- **The panel only listens on `127.0.0.1`.** From outside, only SSH gets in, with a pinned key and permission given on the phone.
- **A device that joins can do nothing** until you allow it, and you can revoke it at any time.
- **No runtime dependencies**, no telemetry.
- **Honest limits.** A phone is not a data center: Android may kill Termux. Store programs are not sandboxed from each other.

Found a flaw? Follow the [security policy](SECURITY.md); please do not open a public issue.

## Contributing

Reports from other phones are the most useful help right now. See [CONTRIBUTING.md](CONTRIBUTING.md) and the
[repository structure](docs/engineering/REPOSITORY_STRUCTURE.md). [MIT](LICENSE) license.
