"""Validador de manifesto de apps (ADR-0007). Recusa por padrão antes de instalar."""

from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import urlsplit

RE_ID = re.compile(r"^[a-z][a-z0-9-]{2,31}$")
RE_PKG = re.compile(r"^[a-z0-9][a-z0-9+.-]*$")
RE_REGISTRY = re.compile(r"(@[a-z0-9][a-z0-9._-]*/)?[a-z0-9][a-z0-9._-]*")
RE_EXACT = re.compile(r"[0-9]+(\.[0-9]+)+([.+-]?[a-z0-9]+)*")
REGISTRIES = ("npm", "pypi")
RE_SHA256 = re.compile(r"^[0-9a-f]{64}$")
RE_ROUTE = re.compile(r"/[a-z0-9_-]+(/[a-z0-9_-]+)*")

ROOT_COMMON_FIELDS = {
    "id",
    "name",
    "version",
    "kind",
    "bind",
    "port",
    "data_dir",
    "service",
    "route",
    "health",
    "uninstall",
    "personal_data",
}


def load_manifest(path: Path | str) -> dict:
    """Lê um arquivo JSON de manifesto e retorna seu conteúdo como dict."""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"manifesto não encontrado: {path}")
    try:
        content = p.read_text(encoding="utf-8")
        data = json.loads(content)
    except json.JSONDecodeError as exc:
        raise ValueError(f"JSON inválido em {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"manifesto deve ser um objeto JSON, não {type(data).__name__}")
    return data


def validate_manifest(manifest: object) -> list[str]:
    """Valida um manifesto contra as regras do ADR-0007.

    Retorna lista vazia se for válido, ou lista de erros encontrados.
    """
    errors: list[str] = []
    if not isinstance(manifest, dict):
        return ["manifesto deve ser um dicionário"]

    # Campo kind e campos permitidos na raiz
    kind = manifest.get("kind")
    if kind == "termux-pkg" or kind in REGISTRIES:
        allowed_root = ROOT_COMMON_FIELDS | {"package"}
    elif kind == "download":
        allowed_root = ROOT_COMMON_FIELDS | {"source"}
    else:
        allowed_root = ROOT_COMMON_FIELDS | {"package", "source"}
        errors.append(f"kind inválido: '{kind}' (deve ser 'termux-pkg' ou 'download')")

    # Regra 1: campos desconhecidos e campos ausentes
    for key in manifest:
        if key not in allowed_root:
            errors.append(f"campo raiz desconhecido: '{key}'")

    for req in ROOT_COMMON_FIELDS:
        if req not in manifest:
            errors.append(f"campo obrigatório ausente: '{req}'")

    # Validação do id (Regra 1)
    app_id = manifest.get("id")
    if not isinstance(app_id, str) or not RE_ID.fullmatch(app_id):
        errors.append(f"id inválido: '{app_id}' (deve coincidir com ^[a-z][a-z0-9-]{{2,31}}$)")

    # Name e version
    name = manifest.get("name")
    if not isinstance(name, str) or not name.strip():
        errors.append("campo 'name' deve ser texto não vazio")

    version = manifest.get("version")
    if not isinstance(version, str) or not version.strip():
        errors.append("campo 'version' deve ser texto não vazio")

    # Regra 2: validação específica do kind
    if kind == "termux-pkg":
        pkg = manifest.get("package")
        if not isinstance(pkg, str) or not RE_PKG.fullmatch(pkg):
            errors.append(f"package inválido para termux-pkg: '{pkg}'")
        if "source" in manifest:
            errors.append("campo 'source' não é permitido para kind 'termux-pkg'")
    elif kind in REGISTRIES:  # ADR-0031: nome no registro e versão exata, nunca faixa
        pkg = manifest.get("package")
        if not isinstance(pkg, str) or not RE_REGISTRY.fullmatch(pkg):
            errors.append(f"package inválido para {kind}: '{pkg}'")
        if not isinstance(version, str) or not RE_EXACT.fullmatch(version):
            errors.append(f"{kind} pede a versão exata, não '{version}'")
        if "source" in manifest:
            errors.append(f"campo 'source' não é permitido para kind '{kind}'")
    elif kind == "download":
        if "package" in manifest:
            errors.append("campo 'package' não é permitido para kind 'download'")
        source = manifest.get("source")
        if not isinstance(source, dict):
            errors.append("campo 'source' deve ser um objeto para kind 'download'")
        else:
            for s_key in source:
                if s_key not in {"url", "sha256"}:
                    errors.append(f"campo desconhecido em source: '{s_key}'")
            url = source.get("url")
            # Lista branca: só ASCII visível (0x21-0x7e) e sem barra invertida (parsers divergem).
            if (
                not isinstance(url, str)
                or not all(0x21 <= ord(c) <= 0x7E for c in url)
                or "\\" in url
            ):
                errors.append(f"source.url deve ser uma URL HTTPS: {url!r}")
            else:
                try:
                    partes = urlsplit(url)
                    host = partes.hostname
                    porta = partes.port  # ValueError do urllib p/ porta fora de 0-65535
                except ValueError:
                    errors.append(f"source.url deve ser uma URL HTTPS: {url!r}")
                else:
                    if (
                        partes.scheme != "https"
                        or not host
                        or "@" in partes.netloc  # sem credencial/userinfo na URL
                        or partes.netloc.endswith(":")  # porta vazia
                        or porta == 0
                    ):
                        errors.append(f"source.url deve ser uma URL HTTPS: {url!r}")
            sha256 = source.get("sha256")
            if not isinstance(sha256, str) or not RE_SHA256.fullmatch(sha256):
                errors.append(
                    f"source.sha256 deve ter 64 caracteres hexadecimais minúsculos: '{sha256}'"
                )

    # Regra 3: bind e port
    bind = manifest.get("bind")
    if bind != "127.0.0.1":
        errors.append(f"bind deve ser exatamente '127.0.0.1': '{bind}'")

    port = manifest.get("port")
    if isinstance(port, bool) or not isinstance(port, int) or port < 1024 or port > 65535:
        errors.append(f"port deve ser um inteiro entre 1024 e 65535: '{port}'")

    # Regra 4: data_dir e uninstall.remove_dirs
    data_dir = manifest.get("data_dir")
    expected_prefix = f"ryx-apps/{app_id}" if isinstance(app_id, str) else "ryx-apps"
    if not isinstance(data_dir, str):
        errors.append("campo 'data_dir' deve ser texto")
    else:
        norm = data_dir.replace("\\", "/")
        if norm.startswith("/") or ".." in norm.split("/"):
            errors.append(f"data_dir não pode ser absoluto nem conter '..': '{data_dir}'")
        elif not (norm == expected_prefix or norm.startswith(expected_prefix + "/")):
            errors.append(f"data_dir deve estar dentro de '{expected_prefix}/': '{data_dir}'")

    uninstall = manifest.get("uninstall")
    if not isinstance(uninstall, dict):
        errors.append("campo 'uninstall' deve ser um objeto")
    else:
        for u_key in uninstall:
            if u_key not in {"remove_dirs"}:
                errors.append(f"campo desconhecido em uninstall: '{u_key}'")
        remove_dirs = uninstall.get("remove_dirs")
        if not isinstance(remove_dirs, list):
            errors.append("uninstall.remove_dirs deve ser uma lista de diretórios")
        else:
            base_dir = data_dir.replace("\\", "/") if isinstance(data_dir, str) else ""
            for r_dir in remove_dirs:
                if not isinstance(r_dir, str):
                    errors.append(f"item em uninstall.remove_dirs deve ser texto: '{r_dir}'")
                    continue
                r_norm = r_dir.replace("\\", "/")
                if r_norm.startswith("/") or ".." in r_norm.split("/"):
                    errors.append(
                        f"caminho em remove_dirs não pode ser absoluto nem conter '..': '{r_dir}'"
                    )
                elif base_dir and not (r_norm == base_dir or r_norm.startswith(base_dir + "/")):
                    errors.append(
                        f"caminho '{r_dir}' em remove_dirs está fora de data_dir ('{data_dir}')"
                    )

    # Regra 5: service (name e run)
    service = manifest.get("service")
    if not isinstance(service, dict):
        errors.append("campo 'service' deve ser um objeto")
    else:
        for s_key in service:
            if s_key not in {"name", "run"}:
                errors.append(f"campo desconhecido em service: '{s_key}'")
        svc_name = service.get("name")
        if svc_name not in (app_id, f"{app_id}-ryx"):  # o segundo, se o pacote já usa o primeiro
            errors.append(
                f"service.name ('{svc_name}') deve ser o id do app ('{app_id}'), ou ele com -ryx"
            )
        run_cmd = service.get("run")
        if not isinstance(run_cmd, list) or not run_cmd:
            errors.append("service.run deve ser uma lista não vazia de argumentos")
        else:
            for i, arg in enumerate(run_cmd):
                if not isinstance(arg, str) or not arg.strip():
                    errors.append(f"service.run[{i}] deve ser texto não vazio: '{arg}'")

    # Route
    route = manifest.get("route")
    if not isinstance(route, dict):
        errors.append("campo 'route' deve ser um objeto")
    else:
        for r_key in route:
            if r_key not in {"path_prefix"}:
                errors.append(f"campo desconhecido em route: '{r_key}'")
        prefix = route.get("path_prefix")
        if not isinstance(prefix, str) or not RE_ROUTE.fullmatch(prefix):
            errors.append(f"route.path_prefix deve começar com '/': '{prefix}'")

    # Regra 6: health
    health = manifest.get("health")
    if not isinstance(health, dict):
        errors.append("campo 'health' deve ser um objeto")
    else:
        for h_key in health:
            if h_key not in {"path", "expect_status", "timeout_s"}:
                errors.append(f"campo desconhecido em health: '{h_key}'")
        h_path = health.get("path")
        if not isinstance(h_path, str) or not h_path.startswith("/"):
            errors.append(f"health.path deve começar com '/': '{h_path}'")
        status = health.get("expect_status")
        if isinstance(status, bool) or not isinstance(status, int) or status < 100 or status > 599:
            errors.append(
                f"health.expect_status deve ser um código HTTP entre 100 e 599: '{status}'"
            )
        timeout = health.get("timeout_s")
        if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout < 1 or timeout > 60:
            errors.append(
                f"health.timeout_s deve ser um inteiro entre 1 e 60 segundos: '{timeout}'"
            )

    # Regra 7: personal_data
    personal_data = manifest.get("personal_data")
    if not isinstance(personal_data, bool):
        errors.append(f"campo 'personal_data' deve ser booleano: '{personal_data}'")
    elif personal_data is True:
        errors.append("personal_data: true é proibido no modo pessoal do servidor")

    return errors
