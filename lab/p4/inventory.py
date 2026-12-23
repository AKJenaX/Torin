"""Local-only release inventory. Keep full CycloneDX files in ignored storage."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
import subprocess

from common import CONTROL, FIXTURE, LAB, cmd, save, sha, stamp


def inventory():
    refs = {k: v["image"] for k, v in json.loads((LAB/"images.lock.json").read_text())["services"].items()}
    compose = (LAB/"compose.p1.yaml").read_text(encoding="utf-8")
    for service in ("db", "alertmanager"):
        refs["torin-"+service] = re.search(r"  torin-"+service+r":\s+image: (\S+)", compose)[1]
    refs.update(app="torin-p1:local", observer="torin-observer:local")
    running = cmd("docker", "inspect", "-f", "{{.Config.Image}} {{.Image}}", *FIXTURE, *CONTROL)
    active = dict(line.split() for line in running.splitlines())
    details = json.loads(cmd("docker", "image", "inspect", *refs.values()))
    images = {}
    for (name, ref), image in zip(refs.items(), details, strict=True):
        if name != "observer" and active.get(ref) != image["Id"]:
            raise ValueError("Container drift " + name)
        canonical = re.sub(r":[^/:@]+@", "@", ref)
        if name not in ("app", "observer") and ("@sha256:" not in ref or canonical not in image["RepoDigests"]):
            raise ValueError("Digest mismatch " + name)
        images[name] = dict(ref=ref, id=image["Id"], platform=image["Os"]+"/"+image["Architecture"])
    return images


def components(path):
    bom = json.loads(path.read_bytes())
    if bom["bomFormat"] != "CycloneDX" or not bom["components"]:
        raise ValueError("No CycloneDX package inventory")
    rows = sorted((c.get("purl", c["name"]), c.get("version", ""),
                   sorted(x.get("expression") or x.get("license", {}).get("id") or
                          x.get("license", {}).get("name") or "unknown" for x in c.get("licenses", [])))
                  for c in bom["components"])
    return dict(count=len(rows), missing_license=sum(not licenses or "unknown" in licenses
                for _, _, licenses in rows), families=dict(sorted(Counter(p.split("/")[0] for p, _, _ in rows).items())),
                components_sha256=sha(json.dumps(rows, separators=(",", ":")).encode()))


def packages(image):
    args = ["docker", "run", "--rm", "--network", "none", image, "python"]
    cmd(*args, "-m", "pip", "check")
    code = """
import importlib.metadata as m
import json, sys
packages = {}
for p in sorted(m.distributions(), key=lambda p:p.name.lower()):
    labels = [s.split(" :: ")[-1] for s in p.metadata.get_all("Classifier", []) if s.startswith("License ::")]
    packages[p.name] = [p.version, p.metadata.get("License-Expression") or ", ".join(labels) or "unknown"]
print(json.dumps(dict(python=sys.version.split()[0], pip_check="passed", packages=packages)))
"""
    return json.loads(cmd(*args, "-c", code))


def collect(folder):
    images = inventory()
    folder.mkdir(exist_ok=True, parents=True)
    for name in sorted(images, key=lambda key: key in ("opensearch", "ad")):
        image = images[name]
        # Content-addressed filenames allow interrupted scans to resume on the same Docker engine.
        path = folder / (image["id"].split(":")[1]+".cdx.json")
        if not path.exists():
            tmp = path.with_suffix(".part")
            subprocess.run(["docker", "scout", "sbom", "--format", "cyclonedx", "--output",
                            str(tmp), "local://"+image["ref"]], check=True, timeout=1200)
            components(tmp)
            tmp.replace(path)
        image["sbom"] = components(path)
        if name in ("app", "observer"):
            image["runtime"] = packages(image["ref"])
        print(name, image["sbom"]["count"], flush=True)
    if inventory() != {n: {k: v[k] for k in ("ref", "id", "platform")} for n, v in images.items()}:
        raise ValueError("Image changed during inventory")
    return images


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=LAB/".runtime"/"p4-sbom")
    args = parser.parse_args()
    output = LAB/".runtime"/("inventory-"+stamp()+".json")
    version = re.search(r"version: (\S+)", cmd("docker", "scout", "version"))[1]
    save(output, dict(scout=version, images=collect(args.cache)))
    print(output)
