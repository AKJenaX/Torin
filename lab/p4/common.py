"""Host-side lab helpers. Never mount these or the answer key into the application."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import time
from urllib.request import Request, urlopen

HERE = Path(__file__).resolve().parent
LAB = HERE.parent
ROOT = LAB.parent
DEMO = ROOT.parent / "opentelemetry-demo"
CONFIG = json.loads((HERE / "manifest.json").read_text())
FLAG = LAB / "flags/demo.flagd.json"
FIXTURE = list(json.loads((LAB / "images.lock.json").read_text())["services"])
CONTROL = ["torin-p0-torin-" + s + "-1" for s in ("worker", "api", "alertmanager", "db")]


def sha(value):
    return hashlib.sha256(value).hexdigest()


def stamp():
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")


def save(path, data):
    text = json.dumps(data, indent=2, allow_nan=False) + "\n"
    with path.open("x", encoding="utf-8") as f:
        f.write(text)


def cmd(*args, timeout=60):
    return subprocess.check_output(args, text=True, encoding="utf-8", cwd=ROOT, timeout=timeout).strip()


def database_size():
    return int(cmd("docker", "exec", CONTROL[-1], "psql", "-U", "torin", "-Atc",
                   "select pg_database_size('torin')"))


def api(path, body=None):
    req = Request("http://127.0.0.1:18000/v1/" + path)
    if body is not None:
        token = (LAB / ".runtime/proposer_token").read_text().strip()
        req.add_header("Authorization", "Bearer " + token)
        req.add_header("Content-Type", "application/json")
        req.data = json.dumps(body).encode()
    with urlopen(req, timeout=6) as response:
        return json.load(response)


def preflight():
    revision = cmd("git", "-C", str(DEMO), "rev-parse", "HEAD")
    if revision != CONFIG["demo"]["commit"]:
        raise RuntimeError("Unexpected upstream revision")
    good = (DEMO / "src/flagd/demo.flagd.json").read_bytes()
    if (sha(good.replace(b"\r\n", b"\n")) != "15416e2c818eb5b44cea168957b9a7a1a20c48323c5b2014e96ec91b676511d6"
            or FLAG.is_symlink() or FLAG.read_bytes() != good):
        raise RuntimeError("Start with the unchanged pinned private fixture")
    if any(not i["cleared_at"] for i in api("incidents")):
        raise RuntimeError("Active incident. Leave the lab untouched.")
    running = cmd("docker", "ps", "--format", "{{.Names}}").splitlines()
    if not set(FIXTURE + CONTROL) <= set(running) or any(
            "torin-observer-run" in n or "torin-executor-run" in n for n in running):
        raise RuntimeError("Need an idle, fully running lab")
    pending = """SELECT (SELECT count(*) FROM jobs WHERE finished_at IS NULL)
        + (SELECT count(*) FROM incidents WHERE cleared_at IS NULL)
        + (SELECT count(*) FROM proposals p WHERE NOT EXISTS
          (SELECT FROM action_events a WHERE a.action_id=p.id AND
           (stage='verification' OR outcome IN ('blocked','rejected')))
          AND (expires_at>now() OR EXISTS (SELECT FROM action_events a
          WHERE a.action_id=p.id AND stage='claim')))"""
    if cmd("docker", "exec", CONTROL[-1], "psql", "-U", "torin", "-Atc", pending) != "0":
        raise RuntimeError("Outstanding jobs or recovery. Leave the lab untouched.")
    pinned = json.loads((LAB/"images.lock.json").read_text())["services"]
    for row in cmd("docker", "inspect", "-f", "{{.Name}} {{.Config.Image}}", *FIXTURE).splitlines():
        name, actual = row.split()
        if actual != pinned[name.lstrip("/")]["image"]:
            raise RuntimeError("Unexpected fixture image " + name)
    return good


def provenance():
    return dict(manifest=sha((HERE/"manifest.json").read_bytes().replace(b"\r\n", b"\n")),
                demo=CONFIG["demo"], head=cmd("git", "rev-parse", "HEAD"),
                code={p.name: sha(p.read_bytes().replace(b"\r\n",b"\n"))
                      for p in sorted(HERE.glob("*.py"))},
                images={n: {"image": ref, "id": digest} for n, ref, digest in
                        (line.split() for line in cmd("docker","inspect","-f",
                            "{{.Name}} {{.Config.Image}} {{.Image}}", *FIXTURE, *CONTROL).splitlines())})


def probe(call, count):
    import grpc
    import secrets
    start = time.monotonic()
    timings = []
    errors = {}
    for i in range(count):
        time.sleep(max(0, start + i / CONFIG["rate"] - time.monotonic()))
        before = time.monotonic()
        try:
            trace = f"00-{secrets.token_hex(16)}-{secrets.token_hex(8)}-01"
            if not call(b"", metadata=[("traceparent", trace)], timeout=2):
                errors["empty"] = errors.get("empty", 0) + 1
        except grpc.RpcError as exc:
            key = exc.code().name
            errors[key] = errors.get(key, 0) + 1
        timings.append(round(1000*(time.monotonic()-before), 3))
    return dict(seconds=time.monotonic()-start, calls=count, errors=errors, ms=timings)
