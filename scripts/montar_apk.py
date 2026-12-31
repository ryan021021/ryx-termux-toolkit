"""Monta o app Android (apps/android/) com as ferramentas do SDK, sem Gradle e sem baixar nada.

    python scripts/montar_apk.py [--sdk PASTA] [--chave ARQ --senha-em VARIAVEL] [--saida ARQ]

O ryx vai dentro do app, do último commit. Sem --chave, assina com a chave de teste do Android,
que serve para testar e nunca para publicar.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
APP = REPO / "apps" / "android"
INSIDE = ("src", "config", "templates", "pyproject.toml", "README.md", "LICENSE")
MIN_SDK, TARGET_SDK = 24, 36


def fail(text: str) -> None:
    raise SystemExit(f"erro: {text}")


def run(*command: object, env: dict[str, str] | None = None) -> str:
    done = subprocess.run(  # noqa: S603
        [str(part) for part in command],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env={**os.environ, **(env or {})},
        timeout=300,
        check=False,
    )
    if done.returncode:
        fail(f"{Path(str(command[0])).name} falhou:\n{(done.stdout + done.stderr)[-3000:]}")
    return done.stdout


def find_sdk(given: str | None) -> Path:
    places = [given, os.environ.get("ANDROID_HOME"), os.environ.get("ANDROID_SDK_ROOT")]
    if os.environ.get("LOCALAPPDATA"):
        places.append(os.path.join(os.environ["LOCALAPPDATA"], "Android", "Sdk"))
    places.append(str(Path.home() / "Android" / "Sdk"))
    for place in places:
        if place and (Path(place) / "platforms").is_dir():
            return Path(place)
    fail("não achei o SDK do Android; use --sdk PASTA")
    raise AssertionError


def newest(folder: Path) -> Path:
    found = [p for p in folder.iterdir() if p.is_dir()] if folder.is_dir() else []
    if not found:
        fail(f"nada em {folder}")
    return max(found, key=lambda path: [int(n) for n in re.findall(r"\d+", path.name)])


def build(args: argparse.Namespace, work: Path) -> Path:
    sdk = find_sdk(args.sdk)
    tools, jar = (
        newest(sdk / "build-tools"),
        sdk / "platforms" / f"android-{TARGET_SDK}" / "android.jar",
    )
    if not jar.is_file():
        fail(f"falta a plataforma android-{TARGET_SDK} no SDK")
    exe = ".exe" if os.name == "nt" else ""
    java = Path(os.environ["JAVA_HOME"]) / "bin" if os.environ.get("JAVA_HOME") else None
    javac = java / f"javac{exe}" if java else shutil.which("javac")
    javaexe = java / f"java{exe}" if java else shutil.which("java")
    if not javac or not javaexe:
        fail("falta o JDK 17")

    version = re.search(r'^version = "([^"]+)"', (REPO / "pyproject.toml").read_text("utf-8"), re.M)
    if version is None:
        fail("pyproject.toml sem versão")
        raise AssertionError
    stamp = run("git", "-C", REPO, "log", "-1", "--format=%ct %h").strip()

    res = work / "res"
    shutil.copytree(APP / "res", res)
    static = REPO / "src" / "ryx" / "static"
    (res / "drawable").mkdir(exist_ok=True)
    (res / "mipmap-xxxhdpi").mkdir(exist_ok=True)
    shutil.copy(static / "fundo.webp", res / "drawable" / "fundo.webp")
    shutil.copy(static / "icone-192.png", res / "mipmap-xxxhdpi" / "icone.png")
    shutil.copy(static / "icone-512.png", res / "mipmap-xxxhdpi" / "icone_frente.png")

    assets = work / "assets"
    assets.mkdir()
    # quebra de linha do Windows deixaria o script sem rodar no celular
    script = (APP / "assets" / "preparar.sh").read_text("utf-8").replace("\r\n", "\n")
    (assets / "preparar.sh").write_text(script, "utf-8", newline="\n")
    (assets / "versao").write_text(stamp + "\n", "utf-8", newline="\n")
    run(
        "git",
        "-C",
        REPO,
        "archive",
        "--format=tar.gz",
        "-o",
        assets / "kraken.tgz",
        "HEAD",
        *INSIDE,
    )

    run(tools / f"aapt2{exe}", "compile", "--dir", res, "-o", work / "res.zip")
    run(
        tools / f"aapt2{exe}", "link", "-o", work / "base.apk", "-I", jar,
        "--manifest", APP / "AndroidManifest.xml", "--java", work / "gen", "-A", assets,
        "--min-sdk-version", MIN_SDK, "--target-sdk-version", TARGET_SDK,
        "--version-code", int(stamp.split()[0]) // 60, "--version-name", version[1],
        # o pacote já é comprimido; deixar como está poupa trabalho ao abrir
        "-0", "tgz", work / "res.zip",
    )  # fmt: skip
    sources = [*(APP / "java").rglob("*.java"), *(work / "gen").rglob("*.java")]
    run(
        javac, "-encoding", "UTF-8", "-source", "8", "-target", "8", "-bootclasspath",
        os.pathsep.join(map(str, (jar, tools / "core-lambda-stubs.jar"))),
        "-Xlint:all,-options,-serial,-deprecation", "-Werror", "-d", work / "classes", *sources,
    )  # fmt: skip
    classes = sorted((work / "classes").rglob("*.class"))
    run(
        javaexe, "-cp", tools / "lib" / "d8.jar", "com.android.tools.r8.D8", "--release",
        "--min-api", MIN_SDK, "--lib", jar, "--output", work, *classes,
    )  # fmt: skip
    with zipfile.ZipFile(work / "base.apk", "a", zipfile.ZIP_DEFLATED) as apk:
        apk.write(work / "classes.dex", "classes.dex")
    run(tools / f"zipalign{exe}", "-f", "4", work / "base.apk", work / "alinhado.apk")

    key, secret = args.chave, f"env:{args.senha_em}" if args.senha_em else "pass:android"
    if key is None:
        key = Path.home() / ".android" / "debug.keystore"
        if not key.is_file():
            fail("sem chave de teste em ~/.android/debug.keystore; use --chave")
    elif not args.senha_em:
        fail("com --chave, diga em --senha-em o nome da variável que tem a senha")
    out = Path(args.saida)
    out.parent.mkdir(parents=True, exist_ok=True)
    sign = [javaexe, "-jar", tools / "lib" / "apksigner.jar"]
    run(*sign, "sign", "--ks", key, "--ks-pass", secret, "--out", out, work / "alinhado.apk")
    run(*sign, "verify", "--min-sdk-version", MIN_SDK, out)
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Monta o app Android do Kraken.")
    parser.add_argument("--sdk")
    parser.add_argument("--chave")
    parser.add_argument("--senha-em", metavar="VARIAVEL")
    parser.add_argument("--saida", default=str(REPO / "dist" / "kraken.apk"))
    args = parser.parse_args(argv)
    with tempfile.TemporaryDirectory() as folder:
        out = build(args, Path(folder))
    print(f"{out} ({out.stat().st_size // 1024} KB)")  # noqa: T201
    if args.chave is None:
        print("assinado com a chave de teste: não publique este arquivo")  # noqa: T201
    return 0


if __name__ == "__main__":
    sys.exit(main())
