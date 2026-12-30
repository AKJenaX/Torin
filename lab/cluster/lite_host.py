"""Read-only screening for a dedicated Linux Lite host. Never selects a Kubernetes context."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from lite import PIN, SCENARIO
from readiness import blockers, inspect_host

LIMITS = {"max_user_instances": 1024, "max_user_watches": 1048576}
APP = "SREGym-applications"
APP_PIN = "647cd5584632460c260019f85ab008b64a799ad3"


def output(*args):
    return subprocess.check_output(args, text=True, stderr=subprocess.DEVNULL, timeout=30,
                                   env=dict(os.environ, GIT_NO_LAZY_FETCH="1", GIT_OPTIONAL_LOCKS="0")).strip()


def source_check(root):
    def git(path, *args):
        return output("git", "-C", str(path), *args)

    result = {}
    try:
        result["revision"] = git(root, "rev-parse", "HEAD")
        result["full"] = (Path(git(root, "rev-parse", "--show-toplevel")).resolve() == root.resolve()
                          and not any(line.startswith("S ") for line in git(root, "ls-files", "-t").splitlines()))
        result["clean"] = not git(root, "status", "--porcelain", "--ignore-submodules=none")
        sub = root / APP
        if (sub / ".git").exists():
            result["applications"] = git(sub, "rev-parse", "HEAD")
            lines = git(root, "submodule", "status", "--recursive").splitlines()
            result["submodules"] = bool(lines) and not any(s.startswith(("-", "+", "U")) for s in lines)
    except (OSError, subprocess.SubprocessError):
        result["unavailable"] = True
    return result


def screen(host, limits, source=None):
    issues = blockers(host)
    if host.get("docker_free_bytes", 0) < 100_000_000_000:
        issues.append("Docker storage free space below 100 GB or unknown")
    for name, minimum in LIMITS.items():
        if limits.get(name, 0) < minimum:
            issues.append(f"fs.inotify.{name} below {minimum} or unknown")
    if source is not None:
        if source.get("revision") != PIN or not source.get("full") or not source.get("clean"):
            issues.append("Need a clean full SREGym checkout at the reviewed revision")
        if source.get("applications") != APP_PIN or not source.get("submodules"):
            issues.append("Initialize the pinned application submodule and its dependencies")
    return issues


def inspect(source):
    if sys.platform != "linux":
        return {"blockers": ["Run this target check on the dedicated Linux host"]}
    if any(os.environ.get(k) for k in ("DOCKER_HOST", "DOCKER_CONTEXT", "KUBECONFIG", "KIND_CONFIG")):
        return {"blockers": ["Use a clean host shell without Docker or Kubernetes overrides"]}
    try:
        endpoint = output("docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}")
        if not endpoint.startswith("unix:///"):
            return {"blockers": ["Local Docker socket required"]}
        host = inspect_host()
        root = output("docker", "info", "--format", "{{.DockerRootDir}}")
        if not Path(root).is_absolute():
            return {"blockers": ["Cannot identify Docker storage"]}
        host["docker_free_bytes"] = shutil.disk_usage(root).free
        limits = {k: int((Path("/proc/sys/fs/inotify") / k).read_text()) for k in LIMITS}
    except (OSError, ValueError, IndexError, subprocess.SubprocessError) as exc:
        return {"blockers": [f"Cannot confirm Docker, storage or kernel settings ({type(exc).__name__})"]}
    checkout = source_check(source) if source else None
    return dict(host=host, inotify=limits, checkout=checkout, blockers=screen(host, limits, checkout))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, help="Also check the full checkout and submodules")
    args = parser.parse_args()
    result = inspect(args.source)
    print(json.dumps(dict(scenario=SCENARIO, stage="checkout" if args.source else "host", **result), indent=2))
    sys.exit(1 if result["blockers"] else 0)
