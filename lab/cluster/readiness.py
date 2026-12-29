"""Read-only local assessment for the two proposed cluster experiments."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

LAB = Path(__file__).resolve().parents[1]
TOOLS = {"kubectl": (), "kind": (), "helm": (4, 0, 0), "uv": (0, 11, 8)}


def inspect_host():
    docker = subprocess.check_output(
        ["docker", "info", "--format", "{{json .OSType}} {{.NCPU}} {{.MemTotal}}"],
        text=True, timeout=30).split()
    versions = {}
    for tool, args in {"kubectl": ["version", "--client"], "kind": ["version"],
                       "helm": ["version", "--short"], "uv": ["--version"]}.items():
        if shutil.which(tool):
            result = subprocess.run([tool, *args], capture_output=True, text=True, timeout=20)
            match = re.search(r"\b[v]?(\d+\.\d+\.\d+)\b", result.stdout)
            if result.returncode == 0 and match:
                versions[tool] = match[1]
    return dict(engine=json.loads(docker[0]), cpus=int(docker[1]), memory_bytes=int(docker[2]),
                workspace_free_bytes=shutil.disk_usage(LAB).free,
                python=list(sys.version_info[:3]), tools=versions)


def blockers(host):
    reasons = []
    if host["engine"] != "linux":
        reasons.append("Linux containers required")
    if host["cpus"] < 8:
        reasons.append("Fewer than eight Docker CPUs")
    if host["memory_bytes"] < 16_000_000_000:
        reasons.append("Docker memory below the Lite host reference")
    if host["workspace_free_bytes"] < 100_000_000_000:
        reasons.append("Less than 100 GB free on the workspace drive")
    if tuple(host["python"]) < (3, 12):
        reasons.append("Python below 3.12")
    for tool, minimum in TOOLS.items():
        value = host["tools"].get(tool)
        if not value:
            reasons.append(f"{tool} unavailable or version unconfirmed")
        elif tuple(map(int, value.split("."))) < minimum:
            reasons.append(f"{tool} below {'.'.join(map(str, minimum))}")
    return reasons


if __name__ == "__main__":
    host = inspect_host()
    issues = blockers(host)
    print(json.dumps(dict(host=host, blockers=issues), indent=2))
    sys.exit(1 if issues else 0)
