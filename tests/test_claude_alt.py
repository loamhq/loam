#!/usr/bin/env python3
"""Claude Code's models through a second source (lib/loam_claude_alt.py).

A chat picks one of the source's models by an id written ``hooshcode/opus``;
the process that runs it is the source's own CLI, with its own config folder,
login and transcripts. These checks follow that from the launcher's answer to
a chat's fifth turn, against two stand-in CLIs (the official one and the
source's launcher) that each write their transcripts where the real ones do.

Run: python3 tests/run-all test_claude_alt.py
"""

import asyncio
import importlib.machinery
import importlib.util
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

AGENTS = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="loam-claude-alt-"))
OFFICIAL = TMP / "home" / ".claude"   # what loam_config calls CLAUDE_HOME
SECOND = TMP / "second-home"          # the second source's own config folder
LABS = TMP / "ai-labs"
LAUNCH_DIR = TMP / "launcher"
STUB = TMP / "stub.py"
STUB_LOG = TMP / "cli.log"            # what the stand-in CLIs did
CALLS = LAUNCH_DIR / "calls.log"      # each time a launcher was asked
LAUNCHER = LAUNCH_DIR / "claude"
OTHER = LAUNCH_DIR / "other"          # a second launcher, asked in its own right
OFFICIAL_BIN = TMP / "bin" / "claude"
for folder in (OFFICIAL / "projects", SECOND, LAUNCH_DIR, TMP / "bin",
               LABS / "ada", LABS / "iris",
               TMP / "vault" / "15_CONVERSATIONS",
               TMP / "vault" / "00_INBOX" / "from-agents"):
    folder.mkdir(parents=True, exist_ok=True)
for who in ("ada", "iris"):
    (LABS / who / "agent.json").write_text(
        json.dumps({"name": who, "display": who.capitalize()}))

os.environ["LOAM_VAULT"] = str(TMP / "vault")
os.environ["LOAM_AI_LABS"] = str(LABS)
os.environ["LOAM_THREADS_STATE"] = str(TMP / "state" / "threads")
os.environ["LOAM_STATE"] = str(TMP / "state")
os.environ["LOAM_USAGE_READS"] = "off"  # no real CLI reads; see loam_provider_usage
os.environ["STUB_LOG"] = str(STUB_LOG)

sys.path.insert(0, str(AGENTS / "lib"))
import loam_config as lc  # noqa: E402

lc.CLAUDE_HOME = OFFICIAL  # before anything derives a path from it
lc.WORKSPACES = LABS

import loam_broker as cfg  # noqa: E402

cfg.SESSION_DIR = TMP / "state" / "sessions"
cfg.SESSION_DIR.mkdir(parents=True, exist_ok=True)
cfg.VAULT = TMP / "vault"
cfg.ATTACHMENT_ROOT = cfg.VAULT / "98_ATTACHMENTS"
cfg.AI_LABS = LABS
cfg.memory = lambda: {"available": 16000, "cgroup_room": None,
                      "reserve": cfg.MEMORY_RESERVE_MB}
cfg.CLAUDE = str(OFFICIAL_BIN)

import loam_claude_alt as claude_alt  # noqa: E402
import loam_private_summary  # noqa: E402
import loam_profile  # noqa: E402
import loam_session  # noqa: E402
import loam_threads as threads  # noqa: E402

cfg.roster = threads.roster
cfg.roster_cards = lambda: [{"id": p} for p in threads.roster()]

from loam_provider_session import BrokerError, Session  # noqa: E402
from loam_session_client import RemoteRegistry  # noqa: E402
from loam_session_host import SessionHost, own_session_store  # noqa: E402
from loam_session_socket import listen  # noqa: E402

loader = importlib.machinery.SourceFileLoader(
    "session_broker", str(AGENTS / "bin" / "session-broker"))
spec = importlib.util.spec_from_loader(loader.name, loader)
broker_mod = importlib.util.module_from_spec(spec)
loader.exec_module(broker_mod)
engine_mod = broker_mod.loam_thread_engine

results = []


def check(label, got, want):
    ok = got == want
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {label:72} got={got!r}")
    if not ok:
        print(f"      wanted {want!r}")


# -- The two stand-in CLIs ---------------------------------------------------
# One script, started two ways. The official way hands it the official config
# folder; the launcher hands it the second source's and says so. It answers
# as the real CLI does on stream-json, and writes its transcript where the
# real CLI keeps one: <config folder>/projects/<workspace with dashes>/<id>.
STUB_SRC = r'''
import json, os, sys, time
from pathlib import Path

args = sys.argv[1:]


def opt(name):
    for i, a in enumerate(args):
        if a == name and i + 1 < len(args):
            return args[i + 1]
        if a.startswith(name + "="):
            return a.partition("=")[2]
    return None


via = os.environ["STUB_VIA"]
home = Path(os.environ["STUB_HOME"])
log = Path(os.environ["STUB_LOG"])
sid = opt("--session-id") or opt("--resume")
if not sid:
    sys.exit(2)


def note(**entry):
    entry["at"] = time.time()
    with log.open("a") as fh:
        fh.write(json.dumps(entry) + "\n")


OFFICIAL = {"opus": "claude-opus-5-5", "sonnet": "claude-sonnet-5-5",
            "haiku": "claude-haiku-5-5", "fable": "claude-fable-5-2"}


def named(value):
    """What the real CLI says it ran on, for what it was told: the official name."""
    if not isinstance(value, str) or not value:
        return None
    return OFFICIAL.get(value, value if value.startswith("claude-") else None)


told = opt("--model")
current = named(told) or "claude-opus-5-5"
note(event="started", via=via, home=str(home), model=told,
     effort=opt("--effort"), session=sid, resume=bool(opt("--resume")),
     argv=args)
folder = home / "projects" / ("-" + os.getcwd().strip("/").replace("/", "-"))
folder.mkdir(parents=True, exist_ok=True)


def emit(obj):
    print(json.dumps(obj), flush=True)


for raw in sys.stdin:
    raw = raw.strip()
    if not raw:
        continue
    msg = json.loads(raw)
    kind = msg.get("type")
    if kind == "control_request":
        emit({"type": "control_response", "request_id": msg.get("request_id"),
              "response": {"subtype": "success"}})
        continue
    if kind != "user":
        continue
    content = (msg.get("message") or {}).get("content")
    if isinstance(content, list):
        text = " ".join(b.get("text", "") for b in content if isinstance(b, dict))
    else:
        text = str(content or "")
    note(event="got", via=via, text=text)
    if text.startswith("/"):
        # A command set inside the session. The real CLI answers `/model x`
        # by running what follows on x, and saying so; so does the stub.
        words = text.split()
        if len(words) == 2 and words[0] == "/model" and named(words[1]):
            current = named(words[1])
        continue
    model = current
    at = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()) + ".000Z"
    with (folder / f"{sid}.jsonl").open("a") as fh:
        fh.write(json.dumps({"type": "assistant", "timestamp": at,
                             "message": {"role": "assistant", "model": model,
                                         "content": [{"type": "text",
                                                      "text": "ok from " + via}]}}) + "\n")
    emit({"type": "system", "subtype": "init", "session_id": sid, "model": model})
    emit({"type": "assistant", "parent_tool_use_id": None,
          "message": {"id": "a_" + str(time.time()), "role": "assistant", "model": model,
                      "content": [{"type": "text", "text": "ok from " + via}]}})
    emit({"type": "result", "subtype": "success", "is_error": False, "num_turns": 1,
          "result": "ok from " + via, "total_cost_usd": 0.0, "usage": {}, "modelUsage": {}})
'''

LAUNCHER_SRC = '''#!__PYTHON__
import json, sys
from pathlib import Path

argv = sys.argv[1:]
if argv == ["--loam-status"]:
    # Asked only what it serves: nothing is seeded and nothing is started.
    state = json.loads(Path("__STATE__").read_text())
    with Path("__CALLS__").open("a") as fh:
        fh.write(json.dumps({"asked": argv}) + "\\n")
    mode = state.get("mode", "ready")
    if mode == "exit1":
        sys.stderr.write("boom\\n")
        sys.exit(1)
    if mode == "hang":
        import time
        time.sleep(30)
    if mode == "stderr_noise":
        sys.stderr.write("noise over stderr\\n")
    if mode == "no_line":
        print("all good")
    elif state.get("raw") is not None:
        print(state["raw"])
    else:
        print(json.dumps(state.get("answer")))
    sys.exit(0)

import os
os.environ["STUB_HOME"] = "__SECOND__"
os.environ["STUB_VIA"] = "launcher"
os.execv("__PYTHON__", ["__PYTHON__", "__STUB__", *argv])
'''

OFFICIAL_SRC = '''#!__PYTHON__
import os, sys
os.environ["STUB_HOME"] = "__OFFICIAL__"
os.environ["STUB_VIA"] = "official"
os.execv("__PYTHON__", ["__PYTHON__", "__STUB__", *sys.argv[1:]])
'''


def fill(source, state_file=None):
    return (source.replace("__PYTHON__", sys.executable)
            .replace("__STUB__", str(STUB))
            .replace("__SECOND__", str(SECOND))
            .replace("__OFFICIAL__", str(OFFICIAL))
            .replace("__CALLS__", str(CALLS))
            .replace("__STATE__", str(state_file or LAUNCH_DIR / "state.json")))


STUB.write_text(STUB_SRC)
OFFICIAL_BIN.write_text(fill(OFFICIAL_SRC))
LAUNCHER.write_text(fill(LAUNCHER_SRC))
OTHER.write_text(fill(LAUNCHER_SRC, LAUNCH_DIR / "state-other.json"))
for path in (OFFICIAL_BIN, LAUNCHER, OTHER):
    path.chmod(0o755)
(LAUNCH_DIR / "state-other.json").write_text(json.dumps({"answer": {
    "ready": True, "source": "Acme", "prefix": "acme", "config_dir": str(SECOND),
    "models": [{"id": "one", "name": "One"}]}}))

READY = {"ready": True, "reason": None, "source": "Hooshcode (unofficial)",
         "prefix": "hooshcode", "unofficial": True, "config_dir": str(SECOND),
         "binary": str(TMP / "alt-cli"),  # not on disk: the launcher itself is what starts
         "version": "9.9.9",
         "models": [{"id": "opus", "name": "Opus"}, {"id": "sonnet", "name": "Sonnet"}]}
# As the launcher answers when it is not ready: the same account of itself
# (the real launcher prints its folder on every answer), nothing served.
NOT_READY = {"ready": False,
             "reason": "Hooshcode's bundle is not installed under /home/loam/.hooshcode "
                       "(iclaude update installs it).", "models": [],
             "source": "Hooshcode (unofficial)", "prefix": "hooshcode", "unofficial": True,
             "config_dir": str(SECOND), "binary": None, "version": None}
UNCONFIGURED = {"configured": False, "ready": False, "reason": None,
                "source": "Hooshcode (unofficial)", "prefix": "hooshcode",
                "config_dir": None, "launcher": None, "binary": None,
                "version": None, "models": []}
OF_THE_SOURCE = ("model 'hooshcode/opus' is Hooshcode (unofficial)'s, and a second "
                 "source is chosen for one chat at a time, in that chat's own model "
                 "menu: it is never an agent's default, an engineer's model or tier, "
                 "or the reviewer's.")
NO_SOURCE = ("'hooshcode/opus' names a model of a second source this box does not "
             "have. Pick another in this chat's model menu.")


def entry(alias, name, source="Hooshcode (unofficial)", prefix="hooshcode"):
    """One model as the providers row lists it for the second source."""
    tag = source.partition(" (")[0]
    return {"id": f"{prefix}/{alias}", "name": f"{name} ({tag})", "source": source,
            "unofficial": True, "per_chat": True, "default": False}


def launcher_says(answer=None, *, mode="ready", raw=None, launcher=None):
    """What the launcher answers to --loam-status, from here on."""
    path = launcher or LAUNCHER
    state = path.parent / ("state-other.json" if path == OTHER else "state.json")
    state.write_text(json.dumps({"answer": answer, "mode": mode, "raw": raw}))
    claude_alt._forget()


def probes():
    """One entry per time a launcher was asked --loam-status."""
    if not CALLS.exists():
        return []
    return [json.loads(line) for line in CALLS.read_text().splitlines() if line.strip()]


def cli_log(event):
    if not STUB_LOG.exists():
        return []
    rows = (json.loads(line) for line in STUB_LOG.read_text().splitlines() if line.strip())
    return [row for row in rows if row.get("event") == event]


def starts():
    return cli_log("started")


def told(via=None):
    """What the stand-in CLIs were sent on stdin."""
    return [row for row in cli_log("got") if via is None or row["via"] == via]


def slug(workspace):
    """The folder a CLI keeps a workspace's transcripts under."""
    return str(workspace).replace("/", "-")


def note_turn(root, workspace, name, model, at):
    """One assistant turn in a transcript, where a CLI writes it."""
    folder = root / "projects" / slug(workspace)
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / f"{name}.jsonl").open("a") as fh:
        fh.write(json.dumps({"type": "assistant", "timestamp": at,
                             "message": {"role": "assistant", "model": model,
                                         "content": [{"type": "text", "text": "ok"}]}}) + "\n")


# -- Fakes for a session with no process --------------------------------------
class FakeStdin:
    def __init__(self):
        self.lines = []

    def write(self, data):
        self.lines.append(json.loads(data.decode()))

    async def drain(self):
        return None


class FakeStream:
    async def readline(self):
        return b""


class FakeProc:
    def __init__(self):
        self.stdin = FakeStdin()
        self.stdout = FakeStream()
        self.stderr = FakeStream()
        self.returncode = None

    def terminate(self):
        self.returncode = 0

    def kill(self):
        self.returncode = -9

    async def wait(self):
        return self.returncode if self.returncode is not None else 0


def running(broker, agent="ada", model=None, effort=None):
    """A session that says it is running, behind a process that is a stand-in."""
    session = broker.adopt(broker_mod.Session(agent, model=model, effort=effort))
    session.state = "running"
    session.proc = FakeProc()
    broker.sessions[session.id] = session
    return session


def commands(session):
    """The text of every user message written to this process's stdin."""
    return [line["message"]["content"] for line in session.proc.stdin.lines
            if line.get("type") == "user"]


class FakeWriter:
    def __init__(self):
        self.chunks = []

    def write(self, data):
        self.chunks.append(data)

    async def drain(self):
        return None

    def json(self):
        text = b"".join(self.chunks).decode()
        return int(text.split()[1]), json.loads(text.split("\r\n\r\n", 1)[1])


async def call(server, method, path, payload=None, params=None):
    writer = FakeWriter()
    try:
        await server.route(method, path, params or {}, payload or {}, writer)
    except (broker_mod.BrokerError, threads.ThreadError) as exc:
        return exc.status, {"error": exc.message}
    return writer.json()


async def settle(server, tid, rounds=600):
    for _ in range(rounds):
        await asyncio.sleep(0.01)
        if server.threads.settled(tid):
            return
    raise AssertionError(f"thread {tid} did not settle")


async def wait_until(pred, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        await asyncio.sleep(0.01)
    return bool(pred())


# -- A. The launcher's answer --------------------------------------------------
def part_module():
    saved = (claude_alt.STATUS_TTL_S, claude_alt.PROBE_TIMEOUT_S)
    try:
        lc.CLAUDE_ALT_BIN = None
        check("A no launcher named: there is no second source", claude_alt.binary(), None)
        check("A ...and the status says so", claude_alt.status(), UNCONFIGURED)
        check("A ...it serves no id", claude_alt.listed("hooshcode/opus"), False)
        check("A ...nothing is refused in its name",
              [claude_alt.refusal(m) for m in ("hooshcode/opus", "opus", None, 7)],
              [None] * 4)
        check("A ...no id is its source's", claude_alt.source_of("hooshcode/opus"), None)
        check("A ...a slashed id is still refused in words",
              claude_alt.unserved("hooshcode/opus"), NO_SOURCE)
        check("A ...an ordinary id is nobody's to refuse", claude_alt.unserved("opus"), None)
        check("A ...the providers row lists none of it", claude_alt.models(), [])
        check("A ...it keeps no transcript folder", claude_alt.transcript_roots(), ())
        check("A ...every launch is the official CLI's, as before",
              [claude_alt.launch(m, str(OFFICIAL_BIN))
               for m in ("hooshcode/opus", "opus", None)],
              [(str(OFFICIAL_BIN), "hooshcode/opus"), (str(OFFICIAL_BIN), "opus"),
               (str(OFFICIAL_BIN), None)])
        check("A ...and nothing was asked to learn any of it", probes(), [])

        lc.CLAUDE_ALT_BIN = LAUNCHER
        launcher_says(READY)
        check("A a launcher named: its answer is the status, whole",
              claude_alt.status(), {**UNCONFIGURED, "configured": True, "ready": True,
                                    "config_dir": str(SECOND), "launcher": str(LAUNCHER),
                                    "binary": str(TMP / "alt-cli"), "version": "9.9.9",
                                    "models": READY["models"]})
        check("A ...asked in the one way a status is asked",
              [row["asked"] for row in probes()], [["--loam-status"]])
        asked = len(probes())
        check("A ...a question writes nothing where the source keeps its files",
              sorted(os.listdir(SECOND)), [])
        listed = ["hooshcode/opus", "hooshcode/sonnet", "opus", "Hooshcode/opus",
                  "hooshcode/opus ", " hooshcode/opus", "hooshcode/gpt", "other/opus",
                  "hooshcode/op", None, 5]
        check("A an id is served as it is written, under its prefix and nothing else",
              [claude_alt.listed(m) for m in listed],
              [True, True, False, False, False, False, False, False, False, False, False])
        check("A ...all answered off the one asking",
              len(probes()) - asked, 0)
        check("A the source is named for its own ids only",
              [claude_alt.source_of(m) for m in ("hooshcode/opus", "other/opus", "opus")],
              ["Hooshcode (unofficial)", None, None])
        check("A an id its list lacks is refused, and the list is named",
              claude_alt.refusal("hooshcode/gpt"),
              "'hooshcode/gpt' is not a model Hooshcode (unofficial) offers right now: "
              "its list is hooshcode/opus, hooshcode/sonnet")
        check("A ...the same words to a launch", claude_alt.unserved("hooshcode/gpt"),
              claude_alt.refusal("hooshcode/gpt"))
        check("A ...while another's id is left to whoever judges it",
              [claude_alt.refusal(m) for m in ("other/opus", "opus")], [None, None])

        # The answer is kept: one process per question would be the box
        # asking a launcher a hundred times for one page.
        launcher_says(READY)
        asked = len(probes())
        for _ in range(15):
            claude_alt.listed("hooshcode/opus")
        check("A an answer is kept: fifteen questions, one process", len(probes()) - asked, 1)
        claude_alt.STATUS_TTL_S = 0.0
        claude_alt.status()
        claude_alt.status()
        check("A ...until it is older than the keeper allows", len(probes()) - asked, 3)
        claude_alt.STATUS_TTL_S = saved[0]
        lc.CLAUDE_ALT_BIN = OTHER
        check("A another launcher is asked in its own right",
              (claude_alt.status()["launcher"], len(probes()) - asked), (str(OTHER), 4))
        lc.CLAUDE_ALT_BIN = LAUNCHER
        check("A ...and the first one's answer is still the one it gave",
              (claude_alt.status()["launcher"], len(probes()) - asked), (str(LAUNCHER), 4))

        launcher_says(NOT_READY)
        st = claude_alt.status()
        check("A a launcher not ready says why, and serves nothing",
              (st["ready"], st["reason"], st["models"]), (False, NOT_READY["reason"], []))
        check("A ...none of it is listed or launched",
              (claude_alt.listed("hooshcode/opus"), claude_alt.models(),
               claude_alt.launch("hooshcode/opus", str(OFFICIAL_BIN))),
              (False, [], (str(OFFICIAL_BIN), "hooshcode/opus")))
        check("A ...while its ids are still known as its own, by their shape alone",
              [claude_alt.names_ours(m) for m in
               ("hooshcode/opus", "hooshcode/gone", "other/opus", "opus", None)],
              [True, True, False, False, False])
        check("A ...and what it says of itself is kept: its name, its ids' prefix, its folder",
              (st["source"], st["prefix"], st["config_dir"], claude_alt.transcript_roots()),
              ("Hooshcode (unofficial)", "hooshcode", str(SECOND), (SECOND / "projects",)))
        check("A ...and a launch is refused in the launcher's own words",
              claude_alt.unserved("hooshcode/opus"),
              "'hooshcode/opus' is not a model Hooshcode (unofficial) offers right now: "
              + NOT_READY["reason"])
        check("A ...while the source is still named, a model it lacks is not had",
              "does not have" in claude_alt.unserved("other/opus"), True)

        def why(**how):
            launcher_says(**how)
            st = claude_alt.status()
            return (st["ready"], st["reason"])

        check("A not ready, with no reason given",
              why(answer={"ready": False}), (False, "it says it is not ready"))
        check("A a launcher that fails", why(mode="exit1"),
              (False, "its launcher exited 1 without a status line"))
        check("A ...that prints nothing to the point", why(mode="no_line"),
              (False, "its launcher exited 0 without a status line"))
        check("A ...whose line is not JSON", why(raw="{not json"),
              (False, "its launcher's status line is not JSON"))
        check("A ...whose line is not a status at all", why(raw="[1, 2]"),
              (False, "its launcher exited 0 without a status line"))
        check("A ...that is ready and lists nothing", why(answer={**READY, "models": []}),
              (False, "it lists no models"))
        check("A ...that names no config folder",
              why(answer={**READY, "config_dir": "relative/path"}),
              (False, "it names no config folder"))

        def folder(**how):
            """What is left of the folder the launcher keeps, by its answer."""
            launcher_says(**how)
            st = claude_alt.status()
            return (st["config_dir"], claude_alt.transcript_roots())

        check("A an answer that names no folder leaves none to look in",
              [folder(answer={"ready": False}), folder(answer={**NOT_READY, "config_dir": None})],
              [(None, ())] * 2)
        check("A ...nor one that names it by a relative path",
              folder(answer={**NOT_READY, "config_dir": "relative/path"}), (None, ()))
        check("A ...nor one that is no answer at all",
              [folder(raw="{not json"), folder(mode="exit1"), folder()],
              [(None, ())] * 3)
        check("A ...while one that serves nothing still keeps the folder it names",
              [folder(answer=NOT_READY), folder(answer={**NOT_READY, "reason": None})],
              [(str(SECOND), (SECOND / "projects",))] * 2)
        check("A ...as does one that calls itself ready and serves nothing",
              folder(answer={**READY, "models": []}), (str(SECOND), (SECOND / "projects",)))
        lc.CLAUDE_ALT_BIN = LAUNCH_DIR / "gone"
        check("A ...that is gone", (claude_alt.status()["ready"], claude_alt.status()["reason"]),
              (False, "its launcher did not answer (FileNotFoundError)"))
        lc.CLAUDE_ALT_BIN = LAUNCHER
        claude_alt.PROBE_TIMEOUT_S = 0.5
        launcher_says(READY, mode="hang")
        began = time.monotonic()
        st = claude_alt.status()
        took = time.monotonic() - began
        claude_alt.PROBE_TIMEOUT_S = saved[1]
        check("A ...that never answers is given up, in time to say so",
              (st["ready"], st["reason"], 0.4 < took < 4.0),
              (False, "its launcher did not answer (TimeoutExpired)", True))

        launcher_says(READY)
        check("A noise on stderr is not the answer", claude_alt.status()["ready"], True)
        launcher_says(READY, mode="stderr_noise")
        check("A ...and neither is it an error", claude_alt.status()["ready"], True)

        launcher_says({**READY, "models": [
            {"id": "Opus", "name": "Uppercase"}, {"id": "sonnet", "name": "Sonnet"},
            {"id": "sonnet"}, "junk", {"id": "a b"}, {"name": "No id"},
            {"id": "haiku", "name": ["not", "text"]}, {"id": "fable"}]})
        check("A a list is taken as the ids a CLI can be started on, each once",
              claude_alt.models(),
              [entry("sonnet", "Sonnet"), entry("haiku", "haiku"), entry("fable", "fable")])
        launcher_says({**READY, "binary": None, "version": 7})
        st = claude_alt.status()
        check("A a build it does not name is no reason to serve nothing",
              (st["ready"], st["binary"], st["version"]), (True, None, None))
        launcher_says({**READY, "source": None, "prefix": None})
        check("A a launcher that names neither itself nor its ids' prefix gets both defaults",
              (claude_alt.status()["source"], claude_alt.status()["prefix"],
               [m["name"] for m in claude_alt.models()]),
              ("Hooshcode (unofficial)", "hooshcode",
               ["Opus (Hooshcode)", "Sonnet (Hooshcode)"]))
        launcher_says(READY)
        check("A the row's entries: the source's name on each, for one chat and never a default",
              claude_alt.models(), [entry("opus", "Opus"), entry("sonnet", "Sonnet")])
        held = claude_alt.status()
        held["models"].clear()
        check("A what one reader holds cannot bend what the next is told",
              len(claude_alt.status()["models"]), 2)

        check("A a served id starts the launcher, with the alias alone",
              claude_alt.launch("hooshcode/opus", str(OFFICIAL_BIN)),
              (str(LAUNCHER), "opus"))
        check("A ...every other starts the official CLI on the id it was given",
              [claude_alt.launch(m, str(OFFICIAL_BIN))
               for m in ("opus", "claude-opus-5-5", "other/opus", "hooshcode/gpt", None)],
              [(str(OFFICIAL_BIN), m) for m in
               ("opus", "claude-opus-5-5", "other/opus", "hooshcode/gpt", None)])
        check("A an id splits only as <prefix>/<alias>, as written",
              [claude_alt.split(m) for m in ("opus", "Hooshcode/opus", "hooshcode/", "/opus",
                                             "a/b/c", "hooshcode/opus ", "", None, 7)],
              [None] * 9)
        check("A ...into the two parts a launch and a list are asked for",
              [claude_alt.split(m) for m in ("hooshcode/opus", "other/x-1.2_3")],
              [("hooshcode", "opus"), ("other", "x-1.2_3")])
        check("A as the CLI reports it: its alias under the prefix, anything else as written",
              [claude_alt.unprefixed(m) for m in
               ("hooshcode/opus", "hooshcode/gpt", "claude-opus-5-5", "other/opus", None)],
              ["opus", "gpt", "claude-opus-5-5", "other/opus", None])
        check("A the session a command line resumes",
              [claude_alt._resume_id(a) for a in
               (["--resume", "abc"], ["--resume=abc"], ["--session-id", "abc"], ["--resume"], [])],
              ["abc", "abc", None, None, None])
    finally:
        claude_alt.STATUS_TTL_S, claude_alt.PROBE_TIMEOUT_S = saved
        lc.CLAUDE_ALT_BIN = LAUNCHER
        launcher_says(READY)

    old = OFFICIAL / "projects" / slug(LABS / "ada")
    far = SECOND / "projects" / slug(LABS / "ada")
    old.mkdir(parents=True, exist_ok=True)
    far.mkdir(parents=True, exist_ok=True)
    (old / "old.jsonl").write_text("{}\n")
    (far / "far.jsonl").write_text("{}\n")
    resuming = lambda sid: ["x", "--resume", sid]  # noqa: E731
    check("A a chat the official sign-in holds cannot be resumed by the second source",
          claude_alt.history_elsewhere(resuming("old"), True),
          claude_alt.HELD.format(other=claude_alt.OFFICIAL))
    check("A ...nor one it holds by the official CLI",
          claude_alt.history_elsewhere(resuming("far"), False),
          claude_alt.HELD.format(other="Hooshcode (unofficial)"))
    check("A ...while a chat each already holds, or nobody does, is left to the CLI",
          [claude_alt.history_elsewhere(a, alt) for a, alt in
           ((resuming("old"), False), (resuming("far"), True), (resuming("gone"), True),
            (["x", "--session-id", "new"], True))],
          [None] * 4)
    launcher_says(NOT_READY)
    check("A ...and while the second source serves nothing, its folder is still the other side",
          claude_alt.history_elsewhere(resuming("far"), False),
          claude_alt.HELD.format(other="Hooshcode (unofficial)"))
    lc.CLAUDE_ALT_BIN = None
    claude_alt._forget()
    check("A ...while with the second source switched off there is no other side to look in",
          [claude_alt.history_elsewhere(a, alt) for a, alt in
           ((resuming("old"), True), (resuming("far"), False))], [None, None])
    lc.CLAUDE_ALT_BIN = LAUNCHER
    launcher_says(READY)


# -- B. Where a chat's transcripts are -------------------------------------------
def part_transcripts():
    ada = slug(LABS / "ada")
    official_file = OFFICIAL / "projects" / ada / "here.jsonl"
    second_file = SECOND / "projects" / ada / "there.jsonl"
    note_turn(OFFICIAL, LABS / "ada", "here", "claude-sonnet-5-5", "2026-12-12T10:00:00.000Z")
    note_turn(SECOND, LABS / "ada", "there", "claude-opus-5-5", "2026-12-12T11:00:00.000Z")

    launcher_says(READY)
    check("B a transcript is found in the official folder", loam_session.session_file("here"),
          official_file)
    check("B ...and one the second source holds, in its own folder",
          loam_session.session_file("there"), second_file)
    check("B ...and one neither has is nowhere",
          [loam_session.session_file("nowhere"), loam_session.session_file(None)],
          [None, None])

    asked = len(probes())
    launcher_says(READY, mode="hang")  # asked, it would never answer
    began = time.monotonic()
    found = loam_session.session_file("here")
    took = time.monotonic() - began
    check("B an official transcript is found without asking the launcher",
          (found, took < 1.0, len(probes()) - asked), (official_file, True, 0))

    launcher_says(NOT_READY)
    check("B while the source serves nothing its folder is still searched: what it holds is there",
          loam_session.session_file("there"), second_file)
    check("B ...the official one as ever", loam_session.session_file("here"), official_file)
    lc.CLAUDE_ALT_BIN = None
    claude_alt._forget()
    check("B ...until the source is switched off: then its folder is not looked in",
          (loam_session.session_file("there"), claude_alt.transcript_roots()), (None, ()))
    lc.CLAUDE_ALT_BIN = LAUNCHER
    launcher_says(READY)
    seen = loam_session.effective_model(LABS / "ada")
    check("B a chat's last model is read out of whichever folder holds its newest session",
          (seen.model, seen.session), ("claude-opus-5-5", "there.jsonl"))
    check("B ...and matches the pick it was given, in the CLI's own vocabulary",
          loam_session.model_verdict("hooshcode/opus", seen, None), ("ok", ""))
    note_turn(OFFICIAL, LABS / "iris", "both", "claude-sonnet-5-5", "2026-12-12T10:00:00.000Z")
    note_turn(SECOND, LABS / "iris", "near", "claude-opus-5-5", "2026-12-12T09:00:00.000Z")
    seen = loam_session.effective_model(LABS / "iris")
    check("B ...a newer session there does not lose to an older one here",
          (seen.model, seen.session), ("claude-sonnet-5-5", "both.jsonl"))
    launcher_says(NOT_READY)
    seen = loam_session.effective_model(LABS / "ada")
    check("B ...and while the source serves nothing, its newest session is still its last model",
          (seen.model, seen.session), ("claude-opus-5-5", "there.jsonl"))
    lc.CLAUDE_ALT_BIN = None
    claude_alt._forget()
    seen = loam_session.effective_model(LABS / "ada")
    check("B ...until it is switched off: then only the official folder is read",
          (seen.model, seen.session), ("claude-sonnet-5-5", "here.jsonl"))
    lc.CLAUDE_ALT_BIN = LAUNCHER
    check("B a chat with no transcript anywhere has no last model",
          loam_session.effective_model(LABS / "nobody"), None)

    launcher_says(READY)
    check("B a family is one family whichever side wrote the id",
          [loam_session.model_family(m) for m in
           ("hooshcode/opus", "hooshcode/sonnet", "opus", "claude-opus-5-5",
            "claude-opus-5-5[1m]")],
          ["opus", "sonnet", "opus", "opus", "opus"])
    check("B ...so what ran is judged against the pick",
          [loam_session.model_matches("hooshcode/opus", m) for m in
           ("claude-opus-5-5", "claude-sonnet-5-5")], [True, False])
    lc.CLAUDE_ALT_BIN = None
    claude_alt._forget()
    check("B ...and with the source switched off its id is a family of its own",
          loam_session.model_matches("hooshcode/opus", "claude-opus-5-5"), False)
    lc.CLAUDE_ALT_BIN = LAUNCHER
    check("B ...while the official ids are judged exactly, as ever",
          [loam_session.model_matches("claude-opus-5-5", m) for m in
           ("claude-opus-5-5", "claude-opus-5-4", "claude-opus-4-8")],
          [True, False, False])


# -- B2. The label on a reply ---------------------------------------------------
class Seen:
    """A session as the API sees it: its record, and nothing of its process."""

    def __init__(self, model):
        self.model = model
        self._init_model = None


class Answer:
    def __init__(self, model):
        self.model = model


def part_label():
    used = engine_mod.used_model
    pick = "hooshcode/opus"
    check("B2 a reply through the second source is labelled with the pick",
          used(Answer("claude-opus-5-5"), Seen(pick), pick), pick)
    check("B2 ...while the official sign-in's reply keeps the CLI's own word",
          [used(Answer("claude-opus-5-5"), Seen("opus"), "opus"),
           used(Answer("claude-opus-5-5"), Seen(None), None)],
          ["claude-opus-5-5", "claude-opus-5-5"])
    check("B2 ...and when the CLI says it ran on another of the source's families, that one",
          used(Answer("claude-sonnet-5-5"), Seen(pick), pick), "hooshcode/sonnet")
    check("B2 ...or on one the source does not list, still as the source's",
          used(Answer("claude-haiku-5-5"), Seen(pick), pick), "hooshcode/haiku")
    check("B2 ...and a turn with no pick of its own is still the source's",
          used(Answer("claude-opus-5-5"), Seen(pick), None), pick)
    check("B2 ...as is one picked on the other sign-in while the source's process still runs",
          [used(Answer("claude-opus-5-5"), Seen(pick), "opus"),
           used(Answer("claude-sonnet-5-5"), Seen(pick), "opus")],
          [pick, "hooshcode/sonnet"])
    check("B2 ...while a pick of it on the official sign-in's process is not called the source's",
          used(Answer("claude-opus-5-5"), Seen("opus"), pick), "claude-opus-5-5")
    launcher_says(NOT_READY)
    check("B2 the label does not depend on what the source serves by the time the row is written",
          [used(Answer("claude-opus-5-5"), Seen(pick), pick),
           used(Answer("claude-sonnet-5-5"), Seen(pick), pick),
           used(Answer("claude-opus-5-5"), Seen(pick), None),
           used(Answer("claude-haiku-5-5"), Seen(pick), None)],
          [pick, "hooshcode/sonnet", pick, "hooshcode/haiku"])
    lc.CLAUDE_ALT_BIN = None
    claude_alt._forget()
    check("B2 ...nor on its being switched off, for a process of its own that still answers",
          [used(Answer("claude-opus-5-5"), Seen(pick), pick),
           used(Answer("claude-sonnet-5-5"), Seen(pick), None)],
          [pick, "hooshcode/sonnet"])
    lc.CLAUDE_ALT_BIN = LAUNCHER
    launcher_says(READY)


# -- C. A session --------------------------------------------------------------
async def part_session():
    launcher_says(READY)
    broker = broker_mod.Broker()
    s = Session("ada", model="hooshcode/opus")
    line = s.argv(False)
    plain = Session("ada").argv(False)
    at = line.index("--model")
    check("C a chat on the second source starts its launcher, told only the alias",
          (line[0], line[at + 1]), (str(LAUNCHER), "opus"))
    check("C ...on the line the official CLI would have had",
          line[1:at] + line[at + 2:-2], plain[1:-2])
    check("C ...a first start on a session of its own", line[-2:], ["--session-id", s.id])
    check("C ...and a later one resuming it", s.argv(True)[-2:], ["--resume", s.id])
    line = Session("ada", model="hooshcode/opus", effort="high").argv(False)
    check("C ...with its effort beside it", (line[line.index("--model") + 1],
                                            line[line.index("--effort") + 1]), ("opus", "high"))
    plain = Session("ada", model="opus")
    line = plain.argv(False)
    check("C any other chat starts the official CLI as before",
          (line[0], line[line.index("--model") + 1], line[-2:]),
          (cfg.CLAUDE, "opus", ["--session-id", plain.id]))
    launcher_says(NOT_READY)
    line = Session("ada", model="hooshcode/opus").argv(False)
    check("C while the source serves nothing the pick launches the official CLI, id unchanged",
          (line[0], line[line.index("--model") + 1]), (cfg.CLAUDE, "hooshcode/opus"))
    launcher_says(READY)

    s = Session("ada", model="hooshcode/opus")
    s.save()
    record = json.loads((cfg.SESSION_DIR / f"{s.id}.json").read_text())
    check("C the pick is on a session's record; which CLI it launches is not",
          (s.meta()["model"], "launch_alt" in s.meta(), "launch_alt" in record),
          ("hooshcode/opus", False, False))

    async def refused(model):
        try:
            await Session("ada", model=model).start(resume=False)
            return None, "started"
        except BrokerError as exc:
            return exc.status, exc.message

    check("C a start is refused before anything runs when the source lacks the model",
          await refused("hooshcode/gpt"),
          (400, "'hooshcode/gpt' is not a model Hooshcode (unofficial) offers right now: "
                "its list is hooshcode/opus, hooshcode/sonnet"))
    launcher_says(NOT_READY)
    check("C ...when it serves nothing, in its own words", await refused("hooshcode/opus"),
          (400, "'hooshcode/opus' is not a model Hooshcode (unofficial) offers right now: "
                + NOT_READY["reason"]))
    lc.CLAUDE_ALT_BIN = None
    claude_alt._forget()
    check("C ...and when it is switched off, rather than the official CLI dying on the id",
          await refused("hooshcode/opus"), (400, NO_SOURCE))
    lc.CLAUDE_ALT_BIN = LAUNCHER
    launcher_says(READY)
    check("C ...and none of that started a process", starts(), [])

    async def told_to(model, launch_alt, change):
        """What the process was told when a session's picks were set."""
        one = running(broker, "ada", model=model)
        one.launch_alt = launch_alt
        sent = await one.set_choices(change)
        return sent, one.model, commands(one)

    keep = "C a pick from the other source than the process's is kept, not sent:"
    check(keep + " official process, source's model",
          await told_to(None, False, {"model": "hooshcode/opus"}),
          ([], "hooshcode/opus", []))
    check(keep + " source's process, official model",
          await told_to("hooshcode/opus", True, {"model": "opus"}), ([], "opus", []))
    check("C ...the next turn starts the process the pick asks for",
          True, True)
    check("C a pick of the same source as the process's is sent as the CLI takes it",
          await told_to("hooshcode/opus", True, {"model": "hooshcode/sonnet"}),
          (["/model sonnet"], "hooshcode/sonnet", ["/model sonnet"]))
    check("C ...effort as ever", await told_to("hooshcode/opus", True, {"effort": "high"}),
          (["/effort high"], "hooshcode/opus", ["/effort high"]))
    check("C ...and on the official CLI nothing changed",
          await told_to(None, False, {"model": "opus"}), (["/model opus"], "opus", ["/model opus"]))
    launcher_says(NOT_READY)
    check("C ...to the source's own process all the same, while the source serves nothing",
          await told_to("hooshcode/opus", True, {"model": "hooshcode/sonnet"}),
          (["/model sonnet"], "hooshcode/sonnet", ["/model sonnet"]))
    check("C ...while the official CLI is told nothing of an id it would not know",
          await told_to(None, False, {"model": "hooshcode/opus"}),
          ([], "hooshcode/opus", []))
    launcher_says(READY)
    check("C a pick taken back is written nowhere, on either",
          [await told_to("opus", False, {"model": None}),
           await told_to("hooshcode/opus", True, {"model": None})],
          [([], None, []), ([], None, [])])

    gone = running(broker, "ada", model="hooshcode/opus")
    gone.launch_alt = True
    await gone.stop()
    check("C a process that has ended is of no source any more",
          (gone.state, gone.launch_alt), ("exited", False))
    kept = running(broker, "ada", model="hooshcode/opus")
    kept.launch_alt = True
    kept.save()
    check("C ...nor is one that is only read back off a record",
          (Session("ada", session_id=kept.id).model,
           Session("ada", session_id=kept.id).launch_alt), ("hooshcode/opus", False))

    line = loam_private_summary.command(
        running(broker, "ada", model="hooshcode/opus"), "prompt", TMP)[0]
    check("C a private summary of a chat on the second source forks there",
          (line[0], line[line.index("--model") + 1]), (str(LAUNCHER), "opus"))
    line = loam_private_summary.command(
        running(broker, "ada", model="opus"), "prompt", TMP)[0]
    check("C ...and of any other chat, where it always did",
          (line[0], line[line.index("--model") + 1]), (cfg.CLAUDE, "opus"))

    def fork(model):
        """Where a private summary of a chat on ``model`` would fork."""
        try:
            return loam_private_summary.command(
                running(broker, "ada", model=model), "prompt", TMP)[0][0]
        except ValueError as exc:
            return f"refused: {exc}"

    launcher_says(NOT_READY)
    check("C ...and with the second source serving nothing, its fork is not had elsewhere",
          [fork("hooshcode/opus"), fork("opus")],
          ["refused: private claude-code turn is not had: 'hooshcode/opus' is not a model "
           "Hooshcode (unofficial) offers right now: " + NOT_READY["reason"], cfg.CLAUDE])
    launcher_says(READY)

    event = {"type": "rate_limit_event",
             "rate_limit_info": {"status": "allowed", "overage": None}}
    alt = running(broker, "ada", model="hooshcode/opus")
    alt.launch_alt = True
    off = running(broker, "ada", model="opus")
    with patch.object(cfg, "keep_usage_event", return_value=None) as kept:
        await Session._handle(alt, dict(event, session_id=alt.id))
        check("C the second source's quota reading is not kept as the official one's",
              kept.call_count, 0)
        await Session._handle(off, dict(event, session_id=off.id))
        check("C ...while the official CLI's still is", kept.call_count, 1)


# -- D. What the broker takes ----------------------------------------------------
async def part_broker():
    server = broker_mod.Server(broker_mod.Broker())

    async def refused(fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs), None
        except BrokerError as exc:
            return None, (exc.status, exc.message)

    out, error = await refused(broker_mod.choices, {"model": "hooshcode/opus"})
    check("D an agent's default cannot be the second source's", (out, error), (None, (400, OF_THE_SOURCE)))
    check("D ...a chat's own pick can", broker_mod.choices({"model": "hooshcode/opus"}, per_chat=True),
          {"model": "hooshcode/opus"})
    out, error = await refused(broker_mod.choices, {"model": "hooshcode/gpt"}, per_chat=True)
    check("D ...when the source serves that model, else in its words",
          (out, error), (None, (400, "'hooshcode/gpt' is not a model Hooshcode (unofficial) "
                                   "offers right now: its list is hooshcode/opus, hooshcode/sonnet")))
    with (patch.object(broker_mod.opencode, "model_ok", return_value=True),
          patch.object(broker_mod.codex, "model_ok", return_value=True)):
        check("D ...and another provider's own ids under the same prefix are its to judge",
              [broker_mod.choices({"model": "hooshcode/glm-5"}, "opencode"),
               broker_mod.choices({"model": "hooshcode/gpt"}, "codex")],
              [{"model": "hooshcode/glm-5"}, {"model": "hooshcode/gpt"}])
    check("D a profile cannot hold one, as a default cannot",
          await refused(server.profile_check, "claude-code", "model", "hooshcode/opus"),
          (None, (400, OF_THE_SOURCE)))
    check("D the thread's route to the same rule", await refused(
        server.thread_model, "ada", "claude-code", "hooshcode/opus"), (None, (400, OF_THE_SOURCE)))
    check("D ...for one chat's pick, the value itself",
          server.thread_model("ada", "claude-code", "hooshcode/opus", per_chat=True),
          "hooshcode/opus")
    check("D ...and a pick taken back is no request at all",
          server.thread_model("ada", "claude-code", None), None)
    check("D a wake, the engineer and the reviewer are started on the official sign-in's model",
          loam_profile.claude_model({"provider": "claude-code", "model": "hooshcode/opus"}),
          loam_profile.WAKE_MODEL_DEFAULT)
    check("D ...as they were on any other", loam_profile.claude_model(
        {"provider": "claude-code", "model": "opus"}), "opus")

    launcher_says(NOT_READY)
    out, error = await refused(broker_mod.choices, {"model": "hooshcode/opus"}, per_chat=True)
    check("D while the source serves nothing, a pick of it is refused in the launcher's words",
          (out, error), (None, (400, "'hooshcode/opus' is not a model Hooshcode (unofficial) "
                                   "offers right now: " + NOT_READY["reason"])))
    check("D ...and the same while the source serves nothing", loam_profile.claude_model(
        {"provider": "claude-code", "model": "hooshcode/opus"}), loam_profile.WAKE_MODEL_DEFAULT)
    lc.CLAUDE_ALT_BIN = None
    claude_alt._forget()
    out, error = await refused(broker_mod.choices, {"model": "hooshcode/opus"}, per_chat=True)
    check("D ...and switched off, the id is one no CLI here takes",
          (out, error[0], "not one this CLI takes" in error[1]), (None, 400, True))
    check("D ...and the same switched off", loam_profile.claude_model(
        {"provider": "claude-code", "model": "hooshcode/opus"}), loam_profile.WAKE_MODEL_DEFAULT)
    lc.CLAUDE_ALT_BIN = LAUNCHER
    launcher_says(READY)

    status, answer = await call(server, "GET", "/v1/providers", params={"agent": "ada"})
    row = {r["id"]: r for r in answer["providers"]}["claude-code"]
    alt = {m["id"]: m for m in row["models"] if m["id"].startswith("hooshcode/")}
    check("D the Claude row lists the second source's models after the official ones",
          ([m["id"] for m in row["models"]][-2:], row["models"][-2]["per_chat"],
           row["models"][-2]["default"]),
          (["hooshcode/opus", "hooshcode/sonnet"], True, False))
    check("D ...each under the source's name",
          [alt["hooshcode/opus"][k] for k in ("name", "source", "unofficial")],
          ["Opus (Hooshcode)", "Hooshcode (unofficial)", True])
    check("D ...resolving by its own build, which here says nothing",
          [alt[m]["resolves_to"] for m in alt], [None, None])
    build = TMP / "alt-cli"
    build.write_bytes(
        b"\x00junk" * 1000 + b'max_output_tokens:{default:64000}}],aliases:{'
        b'opus:{default:"claude-opus-9-9",per_provider:{}},'
        b'sonnet:{default:"claude-sonnet-9-9",per_provider:{}},'
        b'defaults:{},best:"opus",latest_per_family:{},alias_migration:{}};' + b"\x00tail" * 1000)
    launcher_says({**READY, "binary": str(build)})
    status, answer = await call(server, "GET", "/v1/providers", params={"agent": "ada"})
    row = {r["id"]: r for r in answer["providers"]}["claude-code"]
    alt = {m["id"]: m for m in row["models"] if m["id"].startswith("hooshcode/")}
    check("D ...and by that build's table once there is one",
          [alt[m]["resolves_to"] for m in alt], ["claude-opus-9-9", "claude-sonnet-9-9"])
    launcher_says(NOT_READY)
    status, answer = await call(server, "GET", "/v1/providers", params={"agent": "ada"})
    row = {r["id"]: r for r in answer["providers"]}["claude-code"]
    check("D ...and none of them while the source serves nothing",
          [m["id"] for m in row["models"] if m["id"].startswith("hooshcode/")], [])
    launcher_says(READY)


# -- E. A chat's fifth turn ---------------------------------------------------------
async def part_end_to_end():
    os.chdir(TMP)  # keep the Unix socket path short
    sock_dir = TMP / "private"
    sock_dir.mkdir(mode=0o700, exist_ok=True)
    sock_path = sock_dir / "host.sock"

    def persona_defaults(persona, explicit=None):
        return {"provider": explicit or "claude-code", "model": None, "effort": None}

    launcher_says(READY)
    with (own_session_store(),
          patch("loam_threads.persona_defaults", side_effect=persona_defaults),
          patch("loam_threads.default_engine", return_value="claude-code"),
          patch("loam_threads.member_engine",
                side_effect=lambda meta, p: meta.get("engines", {}).get(p) or "claude-code"),
          patch("loam_provider_defaults.effort_fits", return_value=False),
          patch("loam_provider_memory.pin_claude", lambda: None),
          patch("loam_provider_memory.pin_env", lambda: None),
          patch("loam_provider_memory.check", lambda engine: ([], [])),
          patch("loam_skills.quiet_refresh", lambda *_a, **_kw: None)):
        host = SessionHost()
        async with listen(host, sock_path):
            remote = RemoteRegistry(sock_path)
            ready = asyncio.Event()
            listener = asyncio.create_task(remote.listen_registry(ready))
            await asyncio.wait_for(ready.wait(), 5)
            await remote.synchronize()
            server = broker_mod.Server.__new__(broker_mod.Server)
            server.broker = remote
            server.threads = engine_mod.ThreadEngine(remote)
            server.threads.handoffs.closed = True  # no background summary forks
            try:
                await chat(server, host, remote)
            finally:
                server.threads.stop_all_tails()
                for one in list(host.sessions.values()):
                    if one.state == "running":
                        await one.stop()
                listener.cancel()


async def chat(server, host, remote):
    status, created = await call(server, "POST", "/v1/threads",
                                 {"persona": "ada", "title": "Second source"})
    assert status == 201, (status, created)
    tid = created["id"]
    # Work-only models run only in a thread marked work (lib/loam_work_scope.py).
    status, _ = await call(server, "PATCH", f"/v1/threads/{tid}", {"scope": "work"})
    assert status == 200, status

    # Another thread, not marked: the same pick is refused in words, and
    # nothing starts.
    status, other = await call(server, "POST", "/v1/threads",
                               {"persona": "ada", "title": "Not work"})
    oid = other["id"]
    status, _ = await call(server, "PATCH", f"/v1/threads/{oid}",
                           {"models": {"ada": "hooshcode/opus"}})
    check("W a chat's own pick of the second source is saved on any thread", status, 200)
    before = len(starts())
    status, _ = await call(server, "POST", f"/v1/threads/{oid}/messages", {"text": "hello"})
    await settle(server, oid)
    said = [row["text"] for row in server.threads.marks_for(oid) if row["persona"] == "ada"]
    check("W ...but on a thread not marked work its turn is refused in words",
          bool(said and "is not marked as work" in said[0]), True)
    check("W ...before any process starts", len(starts()), before)
    status, answer = await call(server, "PATCH", f"/v1/threads/{oid}",
                                {"scope": "work", "by": "ada"})
    check("W an agent cannot mark a thread work", status, 403)
    status, answer = await call(server, "PATCH", f"/v1/threads/{oid}", {"scope": "work"})
    check("W the owner marking a thread with messages in it is asked to confirm",
          (status, "Confirm" in str(answer)), (409, True))
    status, answer = await call(server, "PATCH", f"/v1/threads/{oid}",
                                {"scope": "work", "scope_confirm": True})
    lines = [m["text"] for m in threads.read(oid)[1] if m.get("kind") == "system"]
    check("W ...and once confirmed it is work, said in the thread",
          (status, threads.read(oid)[0]["scope"], any("marked this thread as work" in t
                                                     for t in lines)),
          (200, "work", True))
    ada = slug(LABS / "ada")
    # The providers page reads the broker's own usage book, which a remote
    # registry does not carry: asked of a plain server, the same code path.
    plain = broker_mod.Server(broker_mod.Broker())

    async def turn(text, **extra):
        status, answer = await call(server, "POST", f"/v1/threads/{tid}/messages",
                                    {"text": text, **extra})
        assert status == 200, (status, answer)
        await settle(server, tid)

    async def pick(model):
        return await call(server, "PATCH", f"/v1/threads/{tid}", {"models": {"ada": model}})

    def last_start():
        return starts()[-1]

    def replies():
        """The model written on each of ada's replies."""
        return [row.get("model") for row in threads.read(tid)[1]
                if row.get("author") == "ada"]

    def current():
        return threads.session_for(tid, "ada")["session_id"]

    def ended(one):
        """A session whose process was stopped on purpose, and is no one's source now."""
        return (one.state, one.is_live(), one._stop_requested,
                one.proc.returncode is not None, one.launch_alt)

    status, answer = await call(plain, "GET", "/v1/providers", params={"agent": "ada"})
    row = {r["id"]: r for r in answer["providers"]}["claude-code"]
    check("E the picker is offered the second source's models",
          [m["id"] for m in row["models"] if m["id"].startswith("hooshcode/")],
          ["hooshcode/opus", "hooshcode/sonnet"])

    # 1. An ordinary chat: the official CLI, nothing picked.
    await turn("turn one")
    s1_id = current()
    s1 = host.sessions[s1_id]
    check("E 1 a chat with nothing picked runs on the official CLI",
          (last_start()["via"], last_start()["home"], last_start()["model"],
           last_start()["resume"], last_start()["session"], s1.launch_alt),
          ("official", str(OFFICIAL), None, False, s1_id, False))
    check("E ...its transcript where it always was, and nowhere else",
          (loam_session.session_file(s1_id),
           (SECOND / "projects" / ada / f"{s1_id}.jsonl").exists()),
          (OFFICIAL / "projects" / ada / f"{s1_id}.jsonl", False))
    check("E ...its reply labelled as the CLI reports it", replies(), ["claude-opus-5-5"])

    # The same start asked directly: refused before anything is started.
    for model, other in (("hooshcode/opus", claude_alt.OFFICIAL),):
        held = Session("ada", session_id=s1_id, provider="claude-code", model=model)
        try:
            await held.start(resume=True)
            got = "started"
        except BrokerError as exc:
            got = (exc.status, exc.message)
        check("E ...the second source's CLI cannot resume what the official one holds", got,
              (409, claude_alt.HELD.format(other=other)))

    # 2. The chat picks the second source: a new session, its process.
    status, _ = await pick("hooshcode/opus")
    check("E 2 a chat may pick it", status, 200)
    await turn("turn two")
    s2_id = current()
    s2 = host.sessions[s2_id]
    check("E ...and its next turn starts the source's CLI, told the alias",
          (s2_id != s1_id, last_start()["via"], last_start()["home"],
           last_start()["model"], last_start()["resume"], s2.launch_alt, s2.model),
          (True, "launcher", str(SECOND), "opus", False, True, "hooshcode/opus"))
    check("E ...writing its transcript in its own folder",
          ((SECOND / "projects" / ada / f"{s2_id}.jsonl").is_file(),
           loam_session.session_file(s2_id)),
          (True, SECOND / "projects" / ada / f"{s2_id}.jsonl"))
    check("E ...and the official process behind the chat is stopped",
          ended(s1), ("exited", False, True, True, False))
    await wait_until(lambda: s1_id not in remote.sessions)
    check("E ...and gone from what the broker sees running", s1_id in remote.sessions, False)
    check("E ...the reply labelled with the pick", replies()[-1], "hooshcode/opus")

    held = Session("ada", session_id=s2_id, provider="claude-code", model="opus")
    try:
        await held.start(resume=True)
        got = "started"
    except BrokerError as exc:
        got = (exc.status, exc.message)
    check("E ...and the official CLI cannot resume what the second source holds", got,
          (409, claude_alt.HELD.format(other="Hooshcode (unofficial)")))

    # 3. Back to an official model: a new official session.
    status, _ = await pick("opus")
    await turn("turn three")
    s3_id = current()
    s3 = host.sessions[s3_id]
    check("E 3 a pick of an official model starts the official CLI afresh",
          (s3_id not in (s1_id, s2_id), last_start()["via"], last_start()["home"],
           last_start()["model"], last_start()["resume"], s3.launch_alt),
          (True, "official", str(OFFICIAL), "opus", False, False))
    check("E ...and the source's process behind the chat is stopped",
          ended(s2), ("exited", False, True, True, False))
    check("E ...the reply labelled as the CLI reports it", replies()[-1], "claude-opus-5-5")

    # 4. Another of the source's models: a new session of the source's.
    status, _ = await pick("hooshcode/sonnet")
    await turn("turn four")
    s4_id = current()
    s4 = host.sessions[s4_id]
    check("E 4 a chat back on the source starts its CLI afresh",
          (s4_id not in (s1_id, s2_id, s3_id), last_start()["via"], last_start()["home"],
           last_start()["model"], s4.launch_alt, s4.model),
          (True, "launcher", str(SECOND), "sonnet", True, "hooshcode/sonnet"))
    check("E ...the reply labelled with the pick", replies()[-1], "hooshcode/sonnet")
    check("E ...and the official process behind the chat is stopped",
          ended(s3), ("exited", False, True, True, False))

    # 5. Another of the source's models on the same source's process: told, not restarted.
    before = len(starts())
    commands_before = [row["text"] for row in told("launcher") if row["text"].startswith("/")]
    status, _ = await pick("hooshcode/opus")
    await turn("turn five")
    check("E 5 a pick the running process can take is sent to it, and no process is started",
          (current(), len(starts()) - before,
           [row["text"] for row in told("launcher")
            if row["text"].startswith("/")][len(commands_before):],
           s4.model),
          (s4_id, 0, ["/model opus"], "hooshcode/opus"))
    check("E ...the reply labelled with the pick", replies()[-1], "hooshcode/opus")
    check("E five turns, five replies, each saying what ran it",
          replies(), ["claude-opus-5-5", "hooshcode/opus", "claude-opus-5-5",
                      "hooshcode/sonnet", "hooshcode/opus"])
    check("E ...and one process left running for the chat",
          sorted(one.id for one in host.sessions.values()
                 if one.agent == "ada" and one.state == "running"), [s4_id])

    # A model for one message only goes by the same rule.
    before = len(starts())
    status, answer = await call(server, "POST", f"/v1/threads/{tid}/messages",
                                {"text": "and this?", "model": "hooshcode/gpt"})
    check("E a message's own model is refused when the source lacks it",
          (status, answer.get("error")),
          (400, "'hooshcode/gpt' is not a model Hooshcode (unofficial) offers right now: "
                "its list is hooshcode/opus, hooshcode/sonnet"))
    check("E ...and nothing was started for it", len(starts()) - before, 0)

    # The source goes away under a chat that picked it.
    launcher_says(NOT_READY)
    status, answer = await pick("hooshcode/opus")
    check("E while the source serves nothing its models cannot be picked",
          (status, answer.get("error")),
          (400, "'hooshcode/opus' is not a model Hooshcode (unofficial) offers right now: "
                + NOT_READY["reason"]))
    status, answer = await pick("opus")
    check("E ...while an official one still can", status, 200)
    status, answer = await call(plain, "GET", "/v1/providers", params={"agent": "ada"})
    row = {r["id"]: r for r in answer["providers"]}["claude-code"]
    check("E ...and the picker stops offering them",
          [m["id"] for m in row["models"] if m["id"].startswith("hooshcode/")], [])

    # A chat leaving it for an official model: the official CLI afresh, since
    # it cannot resume what the source's CLI holds.
    status, answer = await call(server, "POST", f"/v1/threads/{tid}/messages",
                                {"text": "turn six"})
    assert status == 200, (status, answer)
    await settle(server, tid)
    s6_id = current()
    s6 = host.sessions[s6_id]
    check("E ...and a chat leaving it for an official model starts the official CLI afresh",
          (s6_id not in (s1_id, s2_id, s3_id, s4_id), last_start()["via"],
           last_start()["resume"], s6.launch_alt, ended(s4)),
          (True, "official", False, False, ("exited", False, True, True, False)))
    check("E ...the reply labelled as the CLI reports it", replies()[-1], "claude-opus-5-5")

    # Picked while it served, and gone before the turn.
    launcher_says(READY)
    status, _ = await pick("hooshcode/opus")
    check("E a model picked while the source served", status, 200)
    launcher_says(NOT_READY)
    before, said = len(starts()), len(replies())
    status, answer = await call(server, "POST", f"/v1/threads/{tid}/messages",
                                {"text": "turn seven"})
    check("E ...and asked for after it stopped, the message is taken as any other is",
          (status, answer.get("error")), (200, None))
    await settle(server, tid)
    # A turn is not answered in the hand that sent it: the engine takes the
    # message, and a turn that cannot start ends as a mark on it, to retry.
    failed = [row for row in server.threads.marks_for(tid) if row["persona"] == "ada"]
    check("E ...the turn is refused in the launcher's words, and may be tried again",
          [(row.get("text"), row.get("retryable")) for row in failed],
          [("Ada's turn failed: 'hooshcode/opus' is not a model Hooshcode (unofficial) "
            "offers right now: " + NOT_READY["reason"], True)])
    check("E ...and the chat's process is left as it was: nothing started, no reply written",
          (host.sessions.get(s6_id) is s6, s6.state, s6.is_live(), current(),
           len(starts()) - before, len(replies()) - said),
          (True, "running", True, s6_id, 0, 0))
    # ...and served, as picked, once it serves again.
    launcher_says(READY)
    status, answer = await call(server, "POST", f"/v1/threads/{tid}/messages",
                                {"text": "turn seven, once more"})
    assert status == 200, (status, answer)
    await settle(server, tid)
    s7_id = current()
    s7 = host.sessions[s7_id]
    check("E ...and served, as picked, once it serves again",
          (s7_id not in (s1_id, s2_id, s3_id, s4_id, s6_id), last_start()["via"],
           last_start()["resume"], s7.launch_alt, s7.model, ended(s6)),
          (True, "launcher", False, True, "hooshcode/opus",
           ("exited", False, True, True, False)))
    check("E ...the reply labelled with the pick", replies()[-1], "hooshcode/opus")
    check("E ...and the mark of the refused turn is gone",
          [row["persona"] for row in server.threads.marks_for(tid)], [])


async def main() -> None:
    part_module()
    part_transcripts()
    part_label()
    # These sessions answer for a thread marked work (lib/loam_work_scope.py:
    # a work-only model runs nowhere else); tests/test_work_scope.py proves
    # the refusal everywhere else.
    with patch("loam_work_scope.thread_is_work", return_value=True):
        await part_session()
    launcher_says(READY)
    try:
        loam_private_summary.command(
            running(broker_mod.Broker(), "ada", model="hooshcode/opus"), "prompt", TMP)
        outside = None
    except ValueError as exc:
        outside = str(exc)
    check("C outside a work thread, a private summary on the second source is not had",
          bool(outside and "not marked as work" in outside), True)
    await part_broker()
    await part_end_to_end()
    failed = results.count(False)
    print(f"\n{len(results) - failed}/{len(results)} checks passed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
