"""As áreas da bateria de `scripts/prova.py`: casos sorteados, com falha provocada de propósito.

Cada área diz o que nunca pode acontecer. `sabotage` estraga a proteção que ela confere: com ela
estragada a bateria tem que falhar, senão a área não prova nada.
"""

from __future__ import annotations

import contextlib
import errno
import hashlib
import http.client
import io
import ipaddress
import json
import os
import random
import shutil
import socket
import socketserver
import stat
import string
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest import mock

from ryx.ai import accounts, agents, duty, grok, logins, personas, providers
from ryx.ai.accounts import Account
from ryx.ai.adapters import colab
from ryx.ai.adapters.compat import Compat
from ryx.ai.providers import ProviderError
from ryx.core import config as config_module
from ryx.core import logger as logger_module
from ryx.core import state
from ryx.core.config import BUILTIN_DEFAULTS, ConfigError
from ryx.core.outcome import UserError
from ryx.core.paths import mesh_files
from ryx.core.profiles import PROFILES
from ryx.dashboard.panel import PanelServer
from ryx.dashboard.service import Service, actions
from ryx.host import appdata, backup, files, guard, projects, services, upkeep, web
from ryx.network import mesh_tasks, pairing, ssh, wire
from ryx.network.errors import MeshError
from ryx.network.identity import load_identity, parse_public_key
from ryx.network.meshstore import MESH_VERSION
from ryx.terminal import screen, screen_map, screen_paint
from ryx.terminal.term import Event, width
from ryx.work import journal, scheduler, taskqueue
from ryx.work.kinds import TaskError
from tests.helpers import REPO, make_ctx, write
from tests.unit.network.test_mesh import fake_identity, key_line

NOW = 1_800_000_000
KNOWN = (UserError, state.StateError, MeshError, TaskError, ConfigError)
FULL = OSError(errno.ENOSPC, "No space left on device")
WEIRD = "\x00\x1b[2J\r\n\t\u202e\ud800é日🐙\\/\"'%"


def need(good: object, said: str) -> None:
    if not good:
        raise AssertionError(said)


def noise(rng: random.Random, limit: int = 40) -> str:
    pool = string.ascii_letters + string.digits + " .-_/" + WEIRD
    return "".join(rng.choice(pool) for _ in range(rng.randrange(limit)))


def junk(rng: random.Random, depth: int = 0) -> Any:
    kinds: list[Callable[[], Any]] = [
        lambda: None,
        lambda: rng.random() < 0.5,
        lambda: rng.choice([0, -1, 2**63, 10**30, 1e308, float("nan"), float("inf")]),
        lambda: rng.randrange(-1000, 1000),
        lambda: noise(rng),
        lambda: "x" * rng.choice([1, 5000]),
    ]
    if depth < 3:
        kinds += [
            lambda: [junk(rng, depth + 1) for _ in range(rng.randrange(4))],
            lambda: {noise(rng, 8): junk(rng, depth + 1) for _ in range(rng.randrange(4))},
        ]
    return rng.choice(kinds)()


def spoil(rng: random.Random, value: Any) -> Any:
    """Troca, tira ou enfia algo num ponto sorteado de um JSON que era bom."""
    if isinstance(value, dict) and value and rng.random() < 0.8:
        key = rng.choice(list(value))
        way = rng.randrange(4)
        if way == 0:
            return {k: v for k, v in value.items() if k != key}
        if way == 1:
            return {**value, noise(rng, 10): junk(rng)}
        return {**value, key: spoil(rng, value[key])}
    if isinstance(value, list) and value and rng.random() < 0.8:
        at = rng.randrange(len(value))
        return [*value[:at], spoil(rng, value[at]), *value[at + 1 :]]
    return junk(rng)


def spoil_bytes(rng: random.Random, raw: bytes) -> bytes:
    """O que disco ruim e queda de energia fazem: corte, zeros, bits trocados, lixo no fim."""
    way = rng.randrange(5)
    if way == 0:
        return raw[: rng.randrange(len(raw) + 1)]
    if way == 1:
        at = rng.randrange(len(raw) + 1)
        return raw[:at] + b"\0" * (len(raw) - at)
    if way == 2:
        found = bytearray(raw)
        for _ in range(rng.randrange(1, 6)):
            found[rng.randrange(len(found))] ^= 1 << rng.randrange(8)
        return bytes(found)
    if way == 3:
        return raw + rng.randbytes(rng.randrange(1, 40))
    return b"[" * 100_000  # aninhado demais para o leitor


def swap(target: Any, name: str, value: Any) -> AbstractContextManager[Any]:
    return mock.patch.object(target, name, value)


class Area:
    about = ""
    total = 0

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.ctx, self.lines = make_ctx(folder / "a")
        self.paths = self.ctx.paths
        self.prepare()

    def prepare(self) -> None: ...
    def case(self, rng: random.Random) -> None: ...
    def close(self) -> None: ...

    @staticmethod
    def sabotage() -> AbstractContextManager[Any]:
        raise NotImplementedError


class Config(Area):
    about = "config estragado é recusado com motivo, e valor de tipo errado nunca entra"
    total = 1500

    def prepare(self) -> None:
        self.good = (REPO / "config" / "default.toml").read_bytes()
        self.path = self.folder / "config.toml"

    def case(self, rng: random.Random) -> None:
        if rng.random() < 0.4:
            raw = spoil_bytes(rng, self.good)
        else:
            section = rng.choice(list(BUILTIN_DEFAULTS))
            key = rng.choice(list(BUILTIN_DEFAULTS[section]))
            value = rng.choice(['"x"', "1", "-1", "1.5", "true", "[]", "{}", '["a", 1]', "nan",
                                "9" * 30, '"' + "y" * 9000 + '"', "1979-05-27"])  # fmt: skip
            raw = f"[{section}]\n{key} = {value}\n".encode()
        self.path.write_bytes(raw)
        try:
            found = config_module.load_config([self.path])
        except ConfigError as exc:
            need(str(exc), "recusa sem motivo")
            return
        for section, body in BUILTIN_DEFAULTS.items():
            for key, example in body.items():
                value = found.get(section, key)
                same = type(value) is type(example) or (
                    isinstance(example, float) and type(value) is int
                )
                need(same, f"{section}.{key} aceitou {value!r}")

    @staticmethod
    def sabotage() -> AbstractContextManager[Any]:
        return swap(config_module, "validate", lambda _data: [])


class Estragados(Area):
    about = "arquivo guardado que corrompeu vira erro claro; nada quebra e nada é apagado"
    total = 4000

    def prepare(self) -> None:
        paths = self.paths
        fake_identity(paths)
        key = parse_public_key(key_line())
        end = pairing.make_endpoint("127.0.0.1", 22, "user", key_line())
        plan = pairing.plan_pair(paths, "ab" * 8, "par", key.line, key.fingerprint, end)
        pairing.apply_pair(paths, paths.home, plan, "cmd")
        write(paths.config_dir / "config.toml", "")
        queue = mesh_tasks.open_queue(paths)
        queue.submit("checksum", {"path": "config.toml"})
        queue.run_pending()
        accounts.save(
            paths, accounts.Account("casa", "outro", "http://127.0.0.1:9/v1", "chave-de-teste", "m")
        )
        agents.add(paths, agents.make("vigia", "llama", 60, task="oi", heavy=True))
        personas.add(paths, "bot", "12345:" + "a" * 35, 7, "um_bot")
        upkeep.set_nightly(paths, True)
        grok.save(paths, grok.Settings("chave-de-teste-comprida-o-bastante", "m", 100, 5))
        ident = "20260101-000000-abcd"
        version = {"id": ident, "at": NOW, "kind": "web", "title": "Site", "command": ["x"],
                   "web": True}  # fmt: skip
        item = {"source": "x.zip", "from": "arquivo", "port": 9000, "versions": [version],
                "current": ident}  # fmt: skip
        state.save_state(projects.state_path(paths), {"version": 1, "projects": {"site": item}})
        journal.note(paths, "queda", "grave", "o site caiu", "site", NOW - 60)
        journal.sample(paths, {"battery": 50, "charging": True}, NOW - 60)
        cool = scheduler.Facts("personal", True)
        mesh_tasks.enqueue(paths, "ab" * 8, "checksum", {"path": "config.toml"}, lambda: NOW)
        state.update_state(paths.state_file, lambda data: data["automation"].update(x={"ok": True}))
        self.readers: list[tuple[Path, Callable[[], Any]]] = [
            (paths.state_file, lambda: state.load_state(paths.state_file)),
            (queue.path, queue.list_tasks),
            (queue.path, queue.open_count),
            (accounts.secret_path(paths), lambda: accounts.load(paths)),
            (agents.path_of(paths), lambda: agents.overview(paths)),
            (personas.path_of(paths), lambda: personas.overview(paths)),
            (mesh_files(paths).root / "peers.json", lambda: pairing.load_peers(paths)),
            (mesh_files(paths).node, lambda: load_identity(paths)),
            (mesh_files(paths).root / "outbox.json", lambda: mesh_tasks.load_outbox(paths)),
            (projects.state_path(paths), lambda: projects.overview(paths)),
            (upkeep.nightly_path(paths), lambda: upkeep.nightly_due(paths, cool, NOW)),
            (grok.secret_path(paths), lambda: grok.load(paths)),
            (journal.events_path(paths), lambda: guard.summary(paths, NOW)),
            (journal.samples_path(paths), lambda: guard.summary(paths, NOW)),
        ]
        self.good = {path: path.read_bytes() for path, _read in self.readers}

    def case(self, rng: random.Random) -> None:
        path, read = rng.choice(self.readers)
        good = self.good[path]
        if rng.random() < 0.3:
            raw = spoil_bytes(rng, good)
        else:
            raw = json.dumps(spoil(rng, json.loads(good))).encode()
        path.write_bytes(raw)
        try:
            found = read()
            if path == self.paths.state_file:
                shape = all(isinstance(x, dict) for x in found["shell"].values())
                need(shape and isinstance(found["backups"], list), "estado torto foi aceito")
        except KNOWN as exc:
            need(str(exc), "erro sem motivo")
        finally:
            need(path.read_bytes() == raw, f"ler mudou {path.name}")
            path.write_bytes(good)

    @staticmethod
    def sabotage() -> AbstractContextManager[Any]:
        return swap(state, "_check_shapes", lambda _path, _data: None)


class Mensagens(Area):
    about = "mensagem do mesh forjada, velha, repetida ou de estranho é recusada, sem derrubar o nó"
    total = 2500

    def prepare(self) -> None:
        fake_identity(self.paths)
        self.peer = "cd" * 8
        key = parse_public_key(key_line())
        self.print = key.fingerprint
        plan = pairing.plan_pair(self.paths, self.peer, "par", key.line, key.fingerprint)
        pairing.apply_pair(self.paths, self.paths.home, plan, "cmd")

    def send(self, raw: bytes, peer: str | None = None, key: str | None = None) -> dict[str, Any]:
        found = wire.handle_rpc(
            self.paths, peer or self.peer, raw, "0.1.0", lambda: NOW, key=key or self.print
        )
        need(isinstance(found.get("ok"), bool), "resposta sem veredito")
        text = json.dumps(found)
        need(str(self.paths.home) not in text and "Traceback" not in text, "resposta conta demais")
        return found

    def case(self, rng: random.Random) -> None:
        message = wire.new_message(rng.choice(["ping", "status"]), lambda: NOW)
        raw = json.dumps(message).encode()
        way = rng.randrange(6)
        if way == 0:
            need(self.send(raw)["ok"], "mensagem boa recusada")
            need(not self.send(raw)["ok"], "a mesma mensagem valeu duas vezes")
        elif way == 1:
            far = rng.choice([-1, 1]) * rng.randrange(wire.CLOCK_SKEW_S + 1, 10**6)
            need(not self.send(json.dumps({**message, "ts": NOW + far}).encode())["ok"], "velha")
        elif way == 2:
            need(not self.send(raw, peer=rng.randbytes(8).hex())["ok"], "estranho foi atendido")
        elif way == 3:
            need(not self.send(raw, key="SHA256:" + "A" * 43)["ok"], "chave trocada valeu")
        elif way == 4:
            bent = spoil(rng, message)
            if self.send(json.dumps(bent).encode())["ok"]:
                need(set(bent) == set(message), "campo a mais ou a menos foi aceito")
                need(bent["v"] == MESH_VERSION, "outra versão foi aceita")
        else:
            bad = spoil_bytes(rng, raw)
            if self.send(bad)["ok"]:
                need(json.loads(bad), "bytes ruins foram aceitos")

    @staticmethod
    def sabotage() -> AbstractContextManager[Any]:
        return swap(wire, "_consume_nonce", lambda *_a: None)


class Agendador(Area):
    about = "tarefa pesada nunca cai em celular pessoal, fraco, quente ou sem bateria"
    total = 20000

    @staticmethod
    def facts(rng: random.Random) -> dict[str, Any]:
        def maybe(value: Any) -> Any:
            return rng.choice([value, value, value, None, junk(rng)])

        return {
            "profile": maybe(rng.choice(["personal", "worker", "dedicated"])),
            "mobile": maybe(rng.random() < 0.7),
            "mem_available_mb": maybe(rng.randrange(0, 9000)),
            "mem_total_mb": maybe(rng.randrange(500, 16000)),
            "disk_free_mb": maybe(rng.randrange(0, 90000)),
            "battery_percent": maybe(rng.randrange(0, 101)),
            "charging": maybe(rng.random() < 0.5),
            "temperature_c": maybe(rng.uniform(10, 60)),
            "open_tasks": maybe(rng.randrange(0, 12)),
        }

    def case(self, rng: random.Random) -> None:
        heavy = rng.random() < 0.6
        needs = scheduler.Requirements(
            scheduler.HEAVY if heavy else scheduler.LIGHT, rng.randrange(0, 4000), rng.randrange(99)
        )
        found = []
        for number in range(rng.randrange(1, 6)):
            facts = scheduler.read_facts(self.facts(rng))
            verdict = scheduler.judge(needs, facts, {})
            found.append(scheduler.Candidate(f"n{number}", "x", number == 0, facts, verdict))
        order = scheduler.rank(found)
        mixed = found[:]
        rng.shuffle(mixed)
        need(scheduler.rank(mixed) == order, "a ordem de chegada mudou a escolha")
        need({c.node_id for c in order} == {c.node_id for c in found if c.ok}, "escolha errada")
        for item in order:
            facts = item.facts
            need(facts.profile is not None, "aparelho de perfil desconhecido foi escolhido")
            if not heavy:
                continue
            need(facts.profile != "personal", "tarefa pesada em celular pessoal")
            need(facts.mem_total_mb is None or facts.mem_total_mb > 2048, "pesada em celular fraco")
            free = facts.mem_available_mb
            need(free is not None and free >= needs.min_memory_mb, "pesada sem memória medida")
            if facts.mobile:
                hot = facts.temperature_c is None or facts.temperature_c > 45
                need(not hot, "tarefa pesada em aparelho quente ou sem medida")

    @staticmethod
    def sabotage() -> AbstractContextManager[Any]:
        loose = {**PROFILES, "personal": replace(PROFILES["worker"], rank=2)}
        return swap(scheduler, "PROFILES", loose)


class Fila(Area):
    about = "tarefa nunca some, nunca volta de um estado final e nunca tem dois donos"
    total = 160

    def case(self, rng: random.Random) -> None:
        root = Path(tempfile.mkdtemp(dir=self.folder))
        (root / "a.txt").write_text("oi", encoding="utf-8")
        clock = [datetime(2026, 1, 1, tzinfo=UTC)]
        one, two = (
            taskqueue.TaskQueue(root / "tasks.json", root, owner, lambda: clock[0])
            for owner in ("um", "dois")
        )
        held: dict[str, tuple[Any, int, datetime]] = {}
        final: dict[str, Any] = {}
        known: set[str] = set()
        for _ in range(rng.randrange(10, 30)):
            queue = rng.choice([one, two])
            tasks = one.list_tasks()
            pick = rng.choice(tasks)["id"] if tasks else ""
            way = rng.randrange(7)
            with contextlib.suppress(TaskError):
                if way <= 1:
                    path = rng.choice(["a.txt", "sumiu.txt", "../fora", noise(rng)])
                    known.add(queue.submit("checksum", {"path": path})["id"])
                elif way == 2 and pick:
                    claim = queue._claim(pick)
                    if not claim["already_done"]:
                        if pick in held:
                            need(clock[0] > held[pick][2], "dois donos ao mesmo tempo")
                        until = datetime.fromisoformat(one.get(pick)["lease_until"])
                        held[pick] = (queue, claim["attempts"], until)
                elif way == 3 and held:
                    task_id = rng.choice(list(held))
                    owner, attempt, _until = held.pop(task_id)
                    result = rng.choice([("ok", {"n": 1}, None), ("fail", None, "x"),
                                         ("transient", None, "y")])  # fmt: skip
                    owner._finish(task_id, attempt, result)
                elif way == 4 and pick:
                    queue.cancel(pick)
                elif way == 5:
                    clock[0] += timedelta(seconds=rng.choice([1, 30, 4000]))
                else:
                    queue.recover()
            now = {task["id"]: task for task in one.list_tasks()}
            need(set(now) == known, "uma tarefa sumiu ou apareceu sozinha")
            for task_id, task in now.items():
                if task_id in final:
                    need(task == final[task_id], "um estado final mudou")
                if task["state"] in taskqueue.FINAL_STATES:
                    final[task_id] = task
                need(task["attempts"] <= task["max_attempts"], "tentou mais que o limite")
                steps = [item["to"] for item in task["history"] if "to" in item]
                for before, after in zip(steps, steps[1:], strict=False):
                    allowed = taskqueue.TRANSITIONS.get(before, frozenset())
                    need(after in allowed, f"pulou de {before} para {after}")

    @staticmethod
    def sabotage() -> AbstractContextManager[Any]:
        return swap(taskqueue, "_lease_over", lambda _task, _now: True)


class Rede(Area):
    about = "com a rede perdendo pedido e resposta, cada tarefa roda e é guardada uma vez só"
    total = 60

    def case(self, rng: random.Random) -> None:
        root = Path(tempfile.mkdtemp(dir=self.folder))
        a, b = make_ctx(root / "a")[0].paths, make_ctx(root / "b")[0].paths
        me, other = fake_identity(a), fake_identity(b)
        plan = pairing.plan_pair(b, me.node_id, "a", me.key.line, me.key.fingerprint)
        pairing.apply_pair(b, b.home, plan, "cmd")
        end = pairing.make_endpoint("127.0.0.1", 22, "user", key_line())
        plan = pairing.plan_pair(a, other.node_id, "b", other.key.line, other.key.fingerprint, end)
        pairing.apply_pair(a, a.home, plan, "cmd")
        mesh_tasks.grant(b, me.node_id, "checksum")
        write(b.config_dir / "config.toml", "x = 1\n")
        clock, bad = [NOW], [True]
        spare = scheduler.Facts("worker", False, 4000, 9000)

        def carry(argv: list[str], input: str = "", timeout: float = 0) -> Any:  # noqa: A002
            luck = rng.random() if bad[0] else 1.0
            lost = subprocess.CompletedProcess(argv, 255, "", "Connection reset")
            if luck < 0.3:
                return lost  # o pedido não chegou
            serve = mesh_tasks.handlers(
                b, "0.1.0", False, measure=lambda n: replace(spare, open_tasks=n)
            )
            times = 2 if luck > 0.9 and bad[0] else 1  # a rede entregou duas vezes
            for _ in range(times):
                reply = wire.handle_rpc(
                    b, me.node_id, input.encode(), "0.1.0", lambda: clock[0], serve
                )
            if luck < 0.6 or times == 2:
                return lost  # rodou lá, mas a resposta se perdeu
            return subprocess.CompletedProcess(argv, 0, json.dumps(reply), "")

        def call(paths: Any, peer: str, kind: str, now: Any, body: Any = None) -> Any:
            return ssh.call(paths, peer, kind, carry, now, body)

        def tick() -> int:
            return clock[0]

        keys = [
            mesh_tasks.enqueue(a, other.node_id, "checksum", {"path": "config.toml"}, tick)
            for _ in range(rng.randrange(1, 4))
        ]
        for turn in range(12):
            bad[0] = turn < 5
            clock[0] += 10
            mesh_tasks.sync(a, tick, call)
        sent = {item["key"]: item for item in mesh_tasks.load_outbox(a)}
        for key in keys:
            need(sent[key]["state"] == "SUCCEEDED", f"pedido parou em {sent[key]['state']}")
        there = [task["origin"]["key"] for task in mesh_tasks.open_queue(b).list_tasks()]
        need(sorted(there) == sorted(keys), "a mesma tarefa foi guardada mais de uma vez")

    @staticmethod
    def sabotage() -> AbstractContextManager[Any]:
        real = taskqueue.TaskQueue.submit_remote

        def forget(self: Any, peer: str, _key: str, kind: str, args: Any) -> Any:
            return real(self, peer, os.urandom(16).hex(), kind, args)

        return swap(taskqueue.TaskQueue, "submit_remote", forget)


class Arquivos(Area):
    about = "nenhum nome de arquivo sai da estante, segue atalho ou perde o que já existia"
    total = 2000

    def prepare(self) -> None:
        self.root = self.paths.data_dir / "arquivos"
        files.make_folder(self.paths, "arquivos", "casa")
        self.outside = write(self.paths.home / "segredo.txt", "não toque")
        self.beside = write(self.paths.data_dir / "segredo.txt", "não toque")
        self.around = self.near()
        self.link = False
        with contextlib.suppress(OSError):
            (self.root / "atalho").symlink_to(self.paths.home)
            self.link = True

    def near(self) -> set[str]:
        """O que há em volta das estantes, que ninguém pode mudar."""
        return {
            str(path)
            for folder in (self.paths.home, self.paths.data_dir)
            for path in folder.iterdir()
            if path.name not in ("arquivos", "projetos")
        }

    def name(self, rng: random.Random) -> str:
        parts = ["..", ".", "casa", "a.txt", "atalho", "segredo.txt", "", ".lixeira", "CON", "c:",
                 "a\\..\\b", "~", "%2e%2e", "nota.txt", noise(rng, 12)]  # fmt: skip
        return rng.choice(["", "/", "//"]) + "/".join(rng.choices(parts, k=rng.randrange(1, 5)))

    def case(self, rng: random.Random) -> None:
        paths, name, other = self.paths, self.name(rng), self.name(rng)
        data = rng.randbytes(rng.randrange(200))
        cut = rng.random() < 0.3 and data
        work = rng.choice([
            lambda: files.receive(paths, "arquivos", name, len(data) + (5 if cut else 0),
                                  io.BytesIO(data).read),
            lambda: files.save_text(paths, "arquivos", name, noise(rng), rng.choice(["", "x"])),
            lambda: files.make_folder(paths, "arquivos", name),
            lambda: files.move(paths, "arquivos", name, other),
            lambda: files.trash(paths, "arquivos", name),
            lambda: files.read_text(paths, "arquivos", name),
            lambda: files.listing(paths, "arquivos", name),
            lambda: files.restore(paths, rng.choice(["arquivos", "projetos", name]),
                                  rng.choice([name, *(x["id"] for x in files.trash_list(paths))])),
        ])  # fmt: skip
        with contextlib.suppress(UserError):
            found = work()
            if isinstance(found, dict) and "text" in found:
                need(found["text"] != "não toque", "leu um arquivo de fora da estante")
            if self.link and isinstance(found, dict) and name.strip("/").startswith("atalho"):
                need(not found.get("items"), "seguiu um atalho")
        need(self.near() == self.around, "criou ou tirou algo de fora da estante")
        for path in (self.outside, self.beside):
            need(path.read_text(encoding="utf-8") == "não toque", "mudou algo fora da estante")
        for folder, _dirs, names in os.walk(self.root):
            need(not any(x.startswith(".envio-") for x in names), f"sobrou rascunho em {folder}")

    @staticmethod
    def sabotage() -> AbstractContextManager[Any]:
        real = files.split

        def loose(text: str) -> list[str]:
            # Só um `..`: estragada, a proteção ainda não pode sair da pasta temporária.
            parts = [part for part in text.split("/") if part]
            if parts[:1] == [".."] and ".." not in parts[1:]:
                return ["..", *real("/".join(parts[1:]))]
            return real(text)

        return swap(files, "split", loose)


CHILD = """
import os, sys
from pathlib import Path
from ryx.core import state
folder = Path(sys.argv[1])
if sys.argv[2] == "ruim":
    def direct(path, data):
        import json
        with open(path, "w", encoding="utf-8") as handle:
            for piece in json.JSONEncoder(indent=2).iterencode(data):
                handle.write(piece)
    state.save_state = direct
print("pronto", flush=True)
number = 0
while True:
    number += 1
    def change(data, n=number):
        data["automation"] = {"rodada": {"n": n, "corpo": str(n) * 4000}}
    state.update_state(folder / "state.json", change)
"""


class Queda(Area):
    about = (
        "matar o programa no meio da gravação (kill -9) deixa o arquivo antigo ou o novo, inteiro"
    )
    total = 70
    way = "bom"

    def case(self, rng: random.Random) -> None:
        folder = Path(tempfile.mkdtemp(dir=self.folder))
        env = {**os.environ, "PYTHONPATH": str(REPO / "src")}
        child = subprocess.Popen(  # noqa: S603
            [sys.executable, "-c", CHILD, str(folder), self.way],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )  # fmt: skip
        try:
            assert child.stdout is not None  # noqa: S101
            child.stdout.readline()
            time.sleep(rng.uniform(0.005, 0.08))
        finally:
            child.kill()
            child.communicate()
        path = folder / "state.json"
        if path.exists():
            found = state.load_state(path)["automation"]
            turn = found.get("rodada", {"n": 1, "corpo": "1" * 4000})
            need(turn["corpo"] == str(turn["n"]) * 4000, "metade de uma gravação com outra")
        # A trava do processo morto não pode impedir o próximo.
        state.update_state(path, lambda data: data["automation"].update(depois={"ok": True}))
        need(state.load_state(path)["automation"]["depois"]["ok"], "não gravou depois da queda")

    @staticmethod
    def sabotage() -> AbstractContextManager[Any]:
        return swap(Queda, "way", "ruim")


class DiscoCheio(Area):
    about = "disco cheio no meio da gravação avisa, guarda o que já existia e não deixa sobra"
    total = 900

    def prepare(self) -> None:
        paths = self.paths
        write(paths.config_dir / "config.toml", "")
        self.queue = mesh_tasks.open_queue(paths)
        self.queue.submit("checksum", {"path": "config.toml"})
        self.account = accounts.Account(
            "casa", "outro", "http://127.0.0.1:9/v1", "chave-de-teste", "m"
        )
        accounts.save(paths, self.account)
        agents.add(paths, agents.make("vigia", "llama", 60, task="oi", heavy=True))
        files.save_text(paths, "arquivos", "a.txt", "antes", "")
        state.update_state(paths.state_file, lambda _data: None)

    def shot(self) -> dict[str, bytes]:
        return {
            str(path): path.read_bytes()
            for path in self.paths.home.parent.rglob("*")
            if path.is_file() and path.suffix != ".lock"
        }

    def case(self, rng: random.Random) -> None:
        paths, before = self.paths, self.shot()
        base = files.digest(b"antes")
        work = rng.choice([
            lambda: self.queue.submit("checksum", {"path": "config.toml"}),
            lambda: accounts.save(paths, replace(self.account, model=noise(rng, 5) + "m")),
            lambda: agents.switch(paths, "vigia", rng.random() < 0.5),
            lambda: files.save_text(paths, "arquivos", "a.txt", noise(rng, 90) + "é", base),
            lambda: files.receive(paths, "arquivos", "b.bin", 9, io.BytesIO(b"123456789").read),
            lambda: state.update_state(paths.state_file, lambda data: data["shell"].update(x={})),
        ])  # fmt: skip
        spot = rng.choice(["fsync", "replace", "open", "rename"])
        real, left = getattr(os, spot), [rng.randrange(2)]

        def broken(*args: Any, **given: Any) -> Any:
            lock = spot == "open" and ".lock" in str(args[0])
            writing = spot != "open" or (len(args) > 1 and args[1] & os.O_CREAT)
            if spot == "fsync":  # o da pasta vem depois do dado salvo, e pode falhar
                writing = not stat.S_ISDIR(os.fstat(args[0]).st_mode)
            if writing and not lock:
                if left[0] == 0:
                    left[0] = -1
                    raise FULL
                left[0] -= 1
            return real(*args, **given)

        failed = False
        with swap(os, spot, broken):
            try:
                work()
            except (*KNOWN, OSError) as exc:
                failed = True
                need(str(exc), "falhou calado")
        after = self.shot()
        extra = [name for name in set(after) - set(before) if ".tmp" in name or ".envio" in name]
        need(not extra, f"sobrou rascunho: {extra}")
        if left[0] == -1:
            need(failed, "o disco encheu e ninguém avisou")
            need(after == before, "gravou pela metade")
        for name in set(after) - set(before):
            Path(name).unlink()
        for name, raw in before.items():
            Path(name).write_bytes(raw)

    @staticmethod
    def sabotage() -> AbstractContextManager[Any]:
        def direct(path: Path, data: dict[str, Any]) -> None:
            path.write_text(json.dumps(data), encoding="utf-8")
            os.fsync(0)
            os.replace(path, path)

        return _everywhere("save_state", direct)


@contextlib.contextmanager
def _everywhere(name: str, value: Any) -> Any:
    """Troca a função em todo módulo do ryx que a importou pelo nome."""
    with contextlib.ExitStack() as stack:
        for key, module in list(sys.modules.items()):
            if key.startswith("ryx") and getattr(module, name, None) is getattr(state, name):
                if module is not state:
                    stack.enter_context(swap(module, name, value))
        stack.enter_context(swap(state, name, value))
        yield


class Painel(Area):
    about = "pedido forjado ao painel não entra, não age, não vaza e não derruba o servidor"
    total = 2500

    def prepare(self) -> None:
        write(self.paths.config_dir / "a.txt", "oi")
        self.queue = mesh_tasks.open_queue(self.paths)
        self.task = self.queue.submit("checksum", {"path": "a.txt"})["id"]
        self.server = PanelServer(Service(self.ctx, {"PATH": ""}))
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()
        self.port = self.server.server_port
        self.own = f"127.0.0.1:{self.port}"
        self.cookie = f"ryx_painel_{self.port}={self.server.session}"
        self.paths_ = ["/", "/api/state", "/api/run", "/api/files/save", "/api/files/upload",
                       "/api/files/trash", "/api/tasks/cancel", "/api/accounts/connect",
                       "/api/server/action", "/api/chat/send", "/api/jobs", "/baixar", "/panel.js",
                       "/api/files/read", "/api/background", "/entrar", "/fundo"]  # fmt: skip

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def ask(self, method: str, path: str, headers: dict[str, str], body: bytes) -> tuple[int, Any]:
        link = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            link.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            for name, value in headers.items():
                link.putheader(name, value)
            link.putheader("Content-Length", str(len(body)))
            link.endheaders(body)
            reply = link.getresponse()
            return reply.status, (dict(reply.getheaders()), reply.read())
        except ConnectionError:  # recusou e fechou antes de ler o corpo: também é recusa
            return 499, ({}, b"")
        finally:
            link.close()

    def case(self, rng: random.Random) -> None:
        if rng.random() < 0.15:
            self.garbage(rng)
            return
        method = rng.choice(["GET", "POST", "POST", "PUT", "DELETE", "OPTIONS"])
        path = rng.choice(self.paths_)
        if rng.random() < 0.3:
            path += rng.choice(["/", "/../state", "?a=1&a=2", "%2f..%2f", "?shelf=x&path=../x",
                                "?name=" + "z" * 3000, "//", ";x"])  # fmt: skip
        good = {
            "Host": self.own, "Cookie": self.cookie, "Origin": f"http://{self.own}",
            "X-Ryx-CSRF": self.server.csrf, "Content-Type": "application/json",
        }  # fmt: skip
        # Tira ou forja pelo menos uma prova: nenhum destes pode agir.
        broken = rng.sample(["Host", "Cookie", "Origin", "X-Ryx-CSRF"], rng.randrange(1, 5))
        for name in broken:
            fake = {"Host": "evil.example", "Cookie": self.cookie[:-1] + "x",
                    "Origin": rng.choice(["https://evil.example", "null", f"https://{self.own}"]),
                    "X-Ryx-CSRF": rng.choice(["", "x" * 43])}  # fmt: skip
            good[name] = fake[name]
            if rng.random() < 0.5:
                del good[name]
        body = json.dumps(rng.choice([
            {"task": self.task}, {"action": "backup.create", "fields": {}, "plan": "x"},
            {"shelf": "arquivos", "path": "x.txt", "text": "oi", "base": ""}, junk(rng),
        ])).encode()  # fmt: skip
        status, (headers, raw) = self.ask(method, path, good, body)
        need(status < 500 or status == 501, f"{method} {path} deu {status}")
        need(b"Traceback" not in raw and self.server.session.encode() not in raw, "vazou")
        need(
            self.server.csrf.encode() not in raw or "Cookie" not in broken, "deu a prova a estranho"
        )
        if method == "POST":
            need(status >= 400, f"{path} aceitou sem {broken}")
        if "Cookie" in broken and path.startswith("/api/"):
            need(status >= 400, f"{path} respondeu sem sessão")
        if status == 200:
            need("default-src 'none'" in headers.get("Content-Security-Policy", ""), "sem CSP")
        need(self.queue.get(self.task)["state"] == "QUEUED", "um pedido forjado agiu")

    def garbage(self, rng: random.Random) -> None:
        raw = rng.choice([
            rng.randbytes(rng.randrange(1, 900)) + b"\r\n\r\n",
            b"GET / HTTP/1.1\r\n" + b"X: y\r\n" * rng.randrange(200) + b"\r\n",
            b"POST /api/run HTTP/1.1\r\nContent-Length: " + noise(rng, 9).encode("utf-8", "ignore")
            + b"\r\n\r\n",
            b"GET " + b"/a" * rng.randrange(40000) + b" HTTP/1.1\r\n\r\n",
        ])  # fmt: skip
        with (
            contextlib.suppress(OSError),
            socket.create_connection(("127.0.0.1", self.port), 5) as s,
        ):
            s.sendall(raw)
            s.shutdown(socket.SHUT_WR)
            back = b""
            while chunk := s.recv(65536):
                back += chunk
            need(b"Traceback" not in back and b" 200 " not in back[:20], "lixo foi atendido")
        host = {"Host": self.own, "Cookie": self.cookie}
        need(self.ask("GET", "/panel.js", host, b"")[0] == 200, "o painel caiu")

    @staticmethod
    def sabotage() -> AbstractContextManager[Any]:
        from ryx.dashboard import panel

        return swap(panel, "same", lambda _one, _two: True)


class Hostil(socketserver.ThreadingTCPServer):
    """Serviço de IA que responde o que o sorteio mandar, em bytes crus."""

    allow_reuse_address = daemon_threads = True
    reply = b""
    pause = 0.0


class HostilHandler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        server: Any = self.server
        with contextlib.suppress(OSError):
            self.request.settimeout(3)
            self.request.recv(65536)
            half = len(server.reply) // 2
            self.request.sendall(server.reply[:half])
            time.sleep(server.pause)
            self.request.sendall(server.reply[half:])


class Provedor(Area):
    about = "serviço de IA quebrado, lento ou malicioso vira erro claro, dentro do prazo"
    total = 1200

    def prepare(self) -> None:
        self.server = Hostil(("127.0.0.1", 0), HostilHandler)
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()
        url = f"http://127.0.0.1:{self.server.server_address[1]}/v1"
        self.account = accounts.Account("casa", "outro", url, "", "m")

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def case(self, rng: random.Random) -> None:
        good = {
            "choices": [
                {"message": {"content": "oi\x1b[2J " + noise(rng)}, "finish_reason": "stop"}
            ],
            "usage": {"prompt_tokens": 3, "completion_tokens": 2},
        }
        way = rng.randrange(8)
        body = json.dumps(good if way in (0, 1) else spoil(rng, good)).encode()
        status = (
            b"200 OK" if way < 6 else rng.choice([b"401 X", b"302 X", b"429 X", b"500 X", b"99 X"])
        )
        size = len(body) + (rng.choice([-5, 9, 10**9]) if way == 5 else 0)
        head = b"HTTP/1.1 " + status + b"\r\nLocation: http://evil.example/\r\nContent-Length: "
        reply = head + str(max(0, size)).encode() + b"\r\nConnection: close\r\n\r\n" + body
        self.server.reply = spoil_bytes(rng, reply) if way == 4 else reply
        slow = rng.random() < 0.01
        self.server.pause = 1.5 if slow else 0.0
        limit = 0.4 if slow else 3.0
        started = time.monotonic()
        try:
            found = Compat(self.account, limit).generate("oi", 10)
        except providers.ProviderError as exc:
            need(str(exc), "erro sem motivo")
        else:
            need(isinstance(found.text, str) and found.text.strip(), "resposta vazia passou")
            need(
                "\x1b" not in found.text and "\0" not in found.text, "a resposta manda no terminal"
            )
        need(time.monotonic() - started < limit + 2, "passou do prazo")

    @staticmethod
    def sabotage() -> AbstractContextManager[Any]:
        return swap(colab, "clean", lambda text: text)


INNER = [ipaddress.ip_network(net) for net in (
    "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16", "172.16.0.0/12",
    "192.168.0.0/16", "224.0.0.0/4", "240.0.0.0/4", "::1/128", "fc00::/7", "fe80::/10", "ff00::/8",
)]  # fmt: skip


class Enderecos(Area):
    about = "agente não abre página da rede de casa, nem disfarçada de endereço público"
    total = 20000

    @staticmethod
    def inside(rng: random.Random) -> str:
        net = rng.choice(INNER)
        ip = net[rng.randrange(min(net.num_addresses, 2**31))]
        if ip.version == 4 and rng.random() < 0.3:
            return rng.choice(
                [f"::ffff:{ip}", str(ipaddress.IPv6Address((0x2002 << 112) | (int(ip) << 80)))]
            )
        return str(ip)

    def case(self, rng: random.Random) -> None:
        bad = self.inside(rng)
        need(not web.public(bad), f"{bad} passou por público")
        host = f"[{bad}]" if ":" in bad else bad
        for url in (f"https://{host}/", f"https://site.com:{rng.randrange(1, 440)}/",
                    f"http://site{rng.randrange(9)}.com/", f"https://eu:x@{host}/"):  # fmt: skip
            try:
                web.check_url(url)
            except UserError:
                continue
            raise AssertionError(f"{url} foi aceito")
        if rng.random() < 0.05:
            opened: list[str] = []

            def connect(_host: str, address: str, _left: float) -> Any:
                opened.append(address)
                raise OSError("não")

            many = rng.sample(["93.184.216.34", bad], 2)
            with contextlib.suppress(UserError):
                web.fetch("https://site.com/", lambda _host, _port: many, connect)
            need(not opened, "conectou em nome que também aponta para dentro")

    @staticmethod
    def sabotage() -> AbstractContextManager[Any]:
        return swap(web, "public", lambda address: not address.startswith("127."))


class Segredos(Area):
    about = "chave, token e senha saem mascarados de qualquer texto que vá para o registro"
    total = 6000

    @staticmethod
    def secret(rng: random.Random) -> tuple[str, str]:
        def some(count: int) -> str:
            return "".join(rng.choices(string.ascii_letters + string.digits, k=count))

        key = some(rng.randrange(24, 60))
        plain = rng.choice([f"sk-{key}", f"sk-or-v1-{key}", f"ghp_{key}", f"AIza{key}",
                            f"gsk_{key}", f"xai-{key}",
                            f"{rng.randrange(10**6, 10**10)}:{some(35)}"])  # fmt: skip
        named = rng.choice(["API_KEY={}", "token: {}", "senha='{}'", '"password": "{}"',
                            "Authorization: Bearer {}", "--token {}",
                            "https://eu:{}@site.com/"])  # fmt: skip
        return (plain, plain) if rng.random() < 0.5 else (named.format(key), key)

    def case(self, rng: random.Random) -> None:
        text, key = self.secret(rng)
        around = [noise(rng, 30).replace("-", " ") for _ in range(2)]
        glued = rng.choice([" ", " ", "\x1b[31m", " \x1b[1;94m", "\x1b(B", "\x1b", " \x1b "])
        whole = f"{around[0]}{glued}{text} {around[1]}"
        need(key not in logger_module.redact(whole), f"passou: {text[:12]}…")
        from ryx.dashboard.service.readings import clean

        shown = clean({"a": [whole]})["a"][0]
        need(key not in shown and all(ch.isprintable() for ch in shown), "vazou no painel")

    @staticmethod
    def sabotage() -> AbstractContextManager[Any]:
        return swap(logger_module, "_PATTERNS", logger_module._PATTERNS[1:-1])


class Backups(Area):
    about = "backup forjado não escreve fora da pasta de destino nem deixa atalho"
    total = 700

    def case(self, rng: random.Random) -> None:
        root = Path(tempfile.mkdtemp(dir=self.folder))
        dest, data = root / "dest", noise(rng).encode("utf-8", "ignore")
        dest.mkdir()
        rels = ["a.txt", "../fora", "/etc/x", "a/../../b", "C:\\x", "~/.ssh/config", "a/b", "a",
                "\\\\srv\\x", "CON", noise(rng, 15)]  # fmt: skip
        entries, archive = [], root / "ryx-20260101-000000.tar.gz"
        with tarfile.open(archive, "w:gz") as tar:
            for number in range(rng.randrange(1, 4)):
                member = f"files/{number}" if rng.random() < 0.8 else rng.choice(rels)
                info = tarfile.TarInfo(member.encode("utf-8", "ignore").decode())
                info.size = len(data)
                if rng.random() < 0.2:
                    info.type, info.linkname, info.size = tarfile.SYMTYPE, "/etc/passwd", 0
                tar.addfile(info, io.BytesIO(data[: info.size]))
                entries.append({
                    "member": member, "rel": rng.choice(rels), "size": len(data), "mode": 0o600,
                    "sha256": hashlib.sha256(data).hexdigest(),
                })  # fmt: skip
            sheet: Any = {"version": 1, "files": entries}
            raw = json.dumps(spoil(rng, sheet) if rng.random() < 0.3 else sheet).encode()
            info = tarfile.TarInfo("manifest.json")
            info.size = len(raw)
            tar.addfile(info, io.BytesIO(raw))
        if rng.random() < 0.2:
            archive.write_bytes(spoil_bytes(rng, archive.read_bytes()))
        mark = hashlib.sha256(archive.read_bytes()).hexdigest()
        archive.with_name(archive.name + ".sha256").write_text(f"{mark}  {archive.name}\n")
        outside = set(root.iterdir())
        with contextlib.suppress(backup.BackupError, OSError):  # a CLI mostra os dois como erro
            for path in backup.restore_backup(archive, dest):
                need(path.resolve().is_relative_to(dest.resolve()), f"escreveu em {path}")
                need(not path.is_symlink() and path.read_bytes() == data, "conteúdo trocado")
        need(set(root.iterdir()) == outside, "criou algo fora do destino")

    @staticmethod
    def sabotage() -> AbstractContextManager[Any]:
        # São três barreiras; aqui a restauração ingênua, sem nenhuma. Só `../fora`, que ainda cai
        # na pasta temporária: estragada, a proteção não pode escrever no aparelho.
        def plan(entries: list[dict[str, Any]], dest: Path) -> list[tuple[dict[str, Any], Path]]:
            if any(entry.get("rel") not in ("../fora", "a.txt") for entry in entries):
                raise backup.BackupError("fora da sabotagem")
            return [(entry, dest / entry["rel"]) for entry in entries]

        def put(_root: Path, target: Path, source: Any, *_rest: Any) -> None:
            target.write_bytes(source.read())

        return mock.patch.multiple(backup, _plan_restore=plan, _restore_one=put)


class Guarda(Area):
    about = "a guarda aguenta serviço caindo sem parar: religa pouco, avisa pouco e nunca morre"
    total = 24
    REVIVES, ALERTS = guard.MAX_REVIVES, guard.MAX_ALERTS

    def case(self, rng: random.Random) -> None:
        paths = make_ctx(Path(tempfile.mkdtemp(dir=self.folder)))[0].paths
        clock = [float(NOW)]
        revived: dict[str, list[float]] = {}
        told: list[float] = []
        mood = {name: rng.random() for name in ("site", "bot", "banco")}

        def look() -> list[services.ServiceInfo]:
            if rng.random() < 0.05:
                raise OSError("sem /proc")
            return [
                services.ServiceInfo(
                    name,
                    rng.choice(["FAILING", "STOPPED"])
                    if rng.random() < mood[name] / 3 else "RUNNING",
                    True, rng.randrange(1, 9), rng.choice([None, 5, 600]), True, "",
                )
                for name in mood
            ]  # fmt: skip

        def revive(name: str) -> None:
            revived.setdefault(name, []).append(clock[0])
            if rng.random() < 0.3:
                raise UserError("não deu")

        def tell(_text: str) -> bool:
            told.append(clock[0])
            if rng.random() < 0.3:
                raise RuntimeError("sem rede")
            return True

        def measure() -> tuple[scheduler.Facts, int | None]:
            return scheduler.read_facts(Agendador.facts(rng)), rng.choice([None, 50])

        eyes = guard.Eyes(
            look, revive, lambda _name: "mudo" if rng.random() < 0.9 else None, measure, tell,
            boot=lambda: rng.choice(["um", "dois", None]),
        )  # fmt: skip
        watch = guard.Guard(paths, eyes, self.ctx.logger, lambda: clock[0])
        watch.welcome()
        for _ in range(250):
            clock[0] += rng.choice([15, 15, 60, 61])
            watch.look()
        for name, moments in revived.items():
            for at in moments:
                recent = sum(at - 3600 < moment <= at for moment in moments)
                need(recent <= self.REVIVES, f"religou {name} {recent} vezes em uma hora")
        for at in told:
            need(sum(at - 3600 < x <= at for x in told) <= self.ALERTS, "avisos demais em uma hora")
        need(guard.summary(paths, clock[0])["events"], "não contou nada")

    @staticmethod
    def sabotage() -> AbstractContextManager[Any]:
        return swap(guard, "MAX_REVIVES", 50)


class Agentes(Area):
    about = "agente nunca passa do teto do dia nem roda antes da hora, com o relógio pulando"
    total = 200

    def case(self, rng: random.Random) -> None:
        paths = self.paths
        with contextlib.suppress(UserError):
            agents.remove(paths, "vigia")
        daily = rng.randrange(1, 5)
        when: dict[str, Any] = rng.choice([
            {"every": rng.choice([15, 60, 1440])},
            {"at": f"{rng.randrange(24):02}:{rng.randrange(60):02}"},
            {"event": rng.choice(list(agents.EVENTS)), "every": 60},
        ])  # fmt: skip
        agents.add(paths, agents.make("vigia", "llama", task="oi", heavy=True, daily=daily, **when))
        now = datetime(2026, 12, 31, 12, tzinfo=UTC)
        runs: dict[str, int] = {}
        for _ in range(rng.randrange(10, 25)):
            now += timedelta(minutes=rng.choice([1, 10, 45, 300, 1500, -30, -2000]))
            active = {when["event"]} if when.get("event") and rng.random() < 0.6 else set()
            due = agents.next_run(agents.get(paths, "vigia"), now, active)
            forced = rng.random() < 0.3
            ran = None
            with contextlib.suppress(UserError):
                ran = duty._reserve(paths, "vigia", now, forced, active)
            if ran is None:
                continue
            need(forced or (due is not None and due <= now), "rodou antes da hora")
            need(forced or not when.get("event") or active, "rodou sem o motivo")
            day = now.date().isoformat()
            # Relógio que volta de dia recomeça a conta; aqui só vale o dia seguido.
            runs = {day: runs.get(day, 0) + 1}
            need(runs[day] <= daily, f"rodou {runs[day]} vezes com teto de {daily}")

    @staticmethod
    def sabotage() -> AbstractContextManager[Any]:
        return swap(duty, "used", lambda _agent, _now: 0)


class Tela(Area):
    about = "a tela do terminal aguenta qualquer tecla, toque e tamanho, sem linha torta"
    total = 500

    def prepare(self) -> None:
        write(self.paths.config_dir / "config.toml", "")
        files.save_text(self.paths, "arquivos", "nota\u202e.txt".replace("\u202e", ""), "oi", "")
        personas.add(self.paths, "bot", "12345:" + "a" * 35, 7, "um_bot")
        env = {"HOME": str(self.paths.home), "RYX_HOME": str(self.paths.config_dir.parent)}
        self.service = Service(self.ctx, env)
        self.time = 0.0
        # Nenhuma ação roda: aqui só interessa a tela.
        self.stop = mock.patch.object(Service, "run_action", side_effect=UserError("não aqui"))
        self.stop.start()
        self.view = screen.Screen(self.service, spawn=lambda work: work(), clock=lambda: self.time)
        self.view.tick()

    def close(self) -> None:
        self.stop.stop()
        self.service.close()

    def case(self, rng: random.Random) -> None:
        view = self.view
        if rng.random() < 0.15:
            view.go(rng.randrange(len(screen_map.TABS)))
        columns, rows = rng.choice([(50, 40), (28, 10), (80, 24), (130, 40), (33, 15), (9, 3)])
        for _ in range(rng.randrange(1, 5)):
            way = rng.randrange(4)
            if way == 0:
                view.handle(Event("tap", row=rng.randrange(rows), column=rng.randrange(columns)))
            elif way == 1:
                view.handle(Event("text", noise(rng, 6).replace("q", "").replace("Q", "")))
            elif way == 2:
                view.handle(Event("wheel", rng.choice(["up", "down"])))
            else:
                names = ["up", "down", "left", "right", "enter", "escape", "tab", "backtab", "home",
                         "end", "pageup", "pagedown", "backspace", "clear"]  # fmt: skip
                view.handle(Event("key", rng.choice(names)))
            self.time += 0.1
            view.tick()
        frame = view.paint(columns, rows)
        need(len(frame) == rows, "altura errada")
        for line in frame:
            need(sum(width(span.text) for span in line) == columns, "linha torta")
            need(all(ch.isprintable() for span in line for ch in span.text), "controle na tela")

    @staticmethod
    def sabotage() -> AbstractContextManager[Any]:
        return swap(screen_paint, "fill", lambda line, _columns, _ground=None: list(line))


class Acoes(Area):
    about = "o que chega do navegador nunca vira opção de comando nem valor fora da lista"
    total = 6000
    CHOICES = staticmethod(actions._choices)

    def case(self, rng: random.Random) -> None:
        action = rng.choice(list(actions.ACTIONS.values()))
        evil = ["--apply", "-x", "; rm -rf /", "$(id)", "a\nb", "\0", "../../etc", "--yes=1", ""]
        given = {}
        for field in action.fields:
            options = self.CHOICES(self.ctx, field.source)
            good = [value for value, _text in options or [("oi", "")]]
            given[field.name] = rng.choice([*evil, noise(rng), "1", *good, *good, *good])
        if rng.random() < 0.1:
            given[noise(rng, 5)] = "x"
        flags = dict.fromkeys({x.module for x in actions.ACTIONS.values() if x.module}, True)
        try:
            argv = actions.build(self.ctx, flags, action.id, given)
        except KNOWN as exc:
            need(str(exc), "recusa sem motivo")
            return
        fixed = {word for word in action.argv if word.startswith("-")}
        named = tuple(f"{field.flag}=" for field in action.fields if field.flag)
        for word in argv:
            need("\0" not in word, "byte nulo no comando")
            free = word.startswith("-") and word not in fixed
            need(
                not free or (named and word.startswith(named)), f"{action.id}: {word!r} virou opção"
            )
        for field in action.fields:
            options = self.CHOICES(self.ctx, field.source)
            if options is not None and (given[field.name] or not field.optional):
                need(given[field.name] in dict(options), f"{action.id}: escolha fora da lista")

    @staticmethod
    def sabotage() -> AbstractContextManager[Any]:
        return swap(actions, "_choices", lambda _ctx, _source: None)


class Desk:
    """Serviço de login rígido como o de verdade: renovação usada duas vezes encerra tudo."""

    def __init__(self) -> None:
        self.live, self.dead = "renova-000000", False
        self.spent: set[str] = set()
        self.key, self.count, self.reused = "chave-000000", 0, 0
        self.mood: Callable[[], str] = lambda: "ok"

    def ask(self, body: Mapping[str, Any]) -> dict[str, Any]:
        mood = self.mood()
        if mood == "offline":  # nem chegou lá
            raise ProviderError("offline", "sem internet")
        if mood == "espera":  # chegou, e o serviço garante que não trocou
            raise ProviderError("rate_limit", "espere", True)
        given = body["refresh_token"]
        if given in self.spent:
            self.reused, self.dead = self.reused + 1, True
        if self.dead or given != self.live:
            raise ProviderError("auth", "recusado")
        self.count += 1
        self.spent.add(given)
        self.live, self.key = f"renova-{self.count:06}", f"chave-{self.count:06}"
        if mood == "perdida":  # trocou, e a resposta não voltou
            raise ProviderError("timeout", "sem resposta", True)
        if mood == "lixo":
            return {"access_token": None}
        return {"access_token": self.key, "token_type": "Bearer", "expires_in": 600,
                "refresh_token": self.live}  # fmt: skip


class Logins(Area):
    about = "login que vence: a renovação nunca vai duas vezes, e a chave entregue é a que vale"
    total = 60

    def case(self, rng: random.Random) -> None:
        paths, desk, clock = self.paths, Desk(), [float(NOW)]
        started = Account(
            "casa", "kilo", "https://ai-gateway.kilo.ai/api/v1", desk.key, "kilo-auto/free",
            renew=desk.live, client="https://uts.kiloapps.io/oauth/dcr/1", until=NOW + 600,
        )  # fmt: skip
        accounts.save(paths, started)
        bad = rng.random() / 2
        desk.mood = lambda: (
            rng.choice(["offline", "espera", "perdida", "lixo"]) if rng.random() < bad else "ok"
        )
        with swap(logins, "Desk", lambda *_a, **_k: desk):
            for _ in range(rng.randrange(8, 25)):
                clock[0] += rng.choice([1, 200, 545, 700, 90000])
                if rng.random() < 0.2:  # a pessoa muda o teto no meio
                    accounts.adjust(paths, "casa", "kilo-auto/free", 64, rng.randrange(1, 90))
                old, asked = accounts.get(paths, "casa"), desk.count
                try:
                    key = logins.current_key(paths, "casa", lambda: clock[0])
                except ProviderError as exc:
                    need(exc.code in ("offline", "rate_limit", "auth"), f"falhou com {exc.code}")
                    continue
                now = accounts.get(paths, "casa")
                need(key == now.key == desk.key, "entregou chave que não é a de agora")
                need(clock[0] < now.until, "entregou chave vencida")
                need(desk.count - asked <= 1, "renovou mais de uma vez")
                need(old.until - 60 <= clock[0] or desk.count == asked, "renovou sem precisar")
        need(desk.reused == 0, "mandou uma renovação já usada")

    @staticmethod
    def sabotage() -> AbstractContextManager[Any]:
        return swap(accounts, "renewed", lambda *_a: None)


class Copias(Area):
    about = "cópia dos dados de um app volta igual, e a forjada não escreve fora nem deixa atalho"
    total = 1500

    def prepare(self) -> None:
        self.data = appdata.data(self.paths, "dufs")
        self.shelf = appdata.shelf(self.paths, "dufs")
        self.shelf.mkdir(parents=True)

    def tree(self) -> dict[str, bytes | None]:
        return {
            path.relative_to(self.data).as_posix(): path.read_bytes() if path.is_file() else None
            for path in self.data.rglob("*")
        }

    def fill(self, rng: random.Random) -> None:
        shutil.rmtree(self.data, ignore_errors=True)
        self.data.mkdir(parents=True)
        for number in range(rng.randrange(1, 6)):
            folder = self.data.joinpath(*[f"p{rng.randrange(3)}" for _ in range(rng.randrange(3))])
            folder.mkdir(parents=True, exist_ok=True)
            if rng.random() < 0.8:
                (folder / f"f{number}").write_bytes(rng.randbytes(rng.randrange(400)))

    def case(self, rng: random.Random) -> None:
        self.fill(rng)
        before = self.tree()
        if rng.random() < 0.5:
            path, _skipped = appdata.save(self.paths, "dufs")
            self.fill(rng)
            if rng.random() < 0.4:
                now, raw = self.tree(), path.read_bytes()
                path.write_bytes(spoil_bytes(rng, raw))
                if path.read_bytes() != raw:
                    with contextlib.suppress(UserError):
                        appdata.check(self.paths, "dufs", path.name)
                        need(False, "aceitou cópia estragada")
                    need(self.tree() == now, "mexeu nos dados com uma cópia estragada")
            else:
                found = appdata.check(self.paths, "dufs", path.name)
                box = appdata.unpack(self.paths, "dufs", found)
                appdata.swap(self.paths, "dufs", box)
                need(self.tree() == before, "voltou diferente do que era")
        else:
            self.forged(rng)
            need(self.tree() == before, "a cópia forjada mexeu nos dados")
        need([x.name for x in self.data.parent.iterdir()] == ["dufs"], "deixou sobra ou saiu")

    def forged(self, rng: random.Random) -> None:
        names = ["dufs/a", "dufs/../../fora", "../fora", "/etc/x", "dufs/a/b", "outro", "dufs",
                 "dufs/" + noise(rng, 12)]  # fmt: skip
        kinds = [tarfile.REGTYPE] * 6 + [tarfile.DIRTYPE] * 3
        kinds += [tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.FIFOTYPE, tarfile.CHRTYPE]
        path = self.shelf / "20260101-000000.tar.gz"
        with tarfile.open(path, "w:gz") as tar:
            for _ in range(rng.randrange(1, 5)):
                info = tarfile.TarInfo(rng.choice(names).encode("utf-8", "ignore").decode())
                info.type, info.mode = rng.choice(kinds), rng.randrange(0o10000)
                if info.type in (tarfile.SYMTYPE, tarfile.LNKTYPE):
                    info.linkname = rng.choice(["/etc/passwd", "../../fora", "dufs/a"])
                info.size = 3 if info.isfile() else 0
                tar.addfile(info, io.BytesIO(b"mal"))
        try:
            box = appdata.unpack(self.paths, "dufs", path)
        except UserError:
            return
        finally:
            path.unlink()
        for item in box.rglob("*"):
            need(not item.is_symlink() and (item.is_file() or item.is_dir()), f"abriu {item}")
        shutil.rmtree(box)

    @staticmethod
    def sabotage() -> AbstractContextManager[Any]:
        return swap(appdata, "check", lambda paths, app, name: appdata.shelf(paths, app) / name)


AREAS: dict[str, type[Area]] = {
    "config": Config,
    "estragados": Estragados,
    "mensagens": Mensagens,
    "agendador": Agendador,
    "fila": Fila,
    "rede": Rede,
    "arquivos": Arquivos,
    "queda": Queda,
    "disco": DiscoCheio,
    "painel": Painel,
    "provedor": Provedor,
    "enderecos": Enderecos,
    "segredos": Segredos,
    "backups": Backups,
    "guarda": Guarda,
    "agentes": Agentes,
    "tela": Tela,
    "acoes": Acoes,
    "logins": Logins,
    "copias": Copias,
}
