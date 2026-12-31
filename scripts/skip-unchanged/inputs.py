import hashlib
import json
import os
import re
import subprocess
import urllib.request
from pathlib import Path

USES = re.compile(r"\buses[\"']?\s*:[ \t]*[\"']?([^\"'\s#,}]*)")
CONTAINER = re.compile(r"\bimage[\"']?\s*:\s*(?:#.*\s*)?[\"']?(docker://[^\"'\s#,}]+)")
PINNED = re.compile(r"\./\.github/(?!.*\.\.).*|[^@]+@[0-9a-f]{40}|docker://[^@]+@sha256:[0-9a-f]{64}")


class NotReusable(Exception):
    pass


def git(*args):
    workspace = os.environ["GITHUB_WORKSPACE"]
    return subprocess.run(["git", *args], cwd=workspace, check=True, capture_output=True, text=True, timeout=120).stdout


def workflow_text(root):
    files = sorted(path for path in (Path(root) / ".github").rglob("*") if path.suffix in (".yml", ".yaml"))
    return "\n".join(path.read_text(encoding="utf-8") for path in files)


def unpinned(text):
    active = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    references = USES.findall(active) + CONTAINER.findall(active)
    return sorted({ref or "a uses: with nothing on its line" for ref in references if not PINNED.fullmatch(ref)})


def runner_image():
    toolcache = Path(os.environ.get("AGENT_TOOLSDIRECTORY") or os.environ.get("RUNNER_TOOL_CACHE") or "/nonexistent")
    facts = [
        subprocess.run(["dpkg-query", "-W"], check=True, capture_output=True, text=True, timeout=30).stdout,
        sorted(path.relative_to(toolcache).as_posix() for path in toolcache.glob("*/*")),
        sorted(f"{name}={value}" for name, value in os.environ.items() if name.endswith("_VERSION")),
    ]
    return hashlib.sha256(json.dumps(facts).encode()).hexdigest()


def remote_digest(url):
    # nosemgrep: dynamic-urllib-use-detected
    with urllib.request.urlopen(url, timeout=15) as response:
        return hashlib.sha256(response.read()).hexdigest()


def key(repository, check_id, check, commit, image, remotes, day):
    parts = {
        "repository": repository,
        "check": check_id,
        "tree": git("rev-parse", "--verify", f"{commit}^{{tree}}").strip(),
        "image": image,
        "remotes": {url: remotes[url] for url in check.get("remotes", [])},
        "day": day if check.get("daily") else None,
    }
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()
