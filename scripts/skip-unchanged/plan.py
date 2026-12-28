import json
import os
import re
import subprocess
import time
from functools import cache
from pathlib import Path

import attestation
import definition
import inputs
import store
from inputs import NotReusable


@cache
def api(path):
    result = subprocess.run(["gh", "api", path], check=True, capture_output=True, text=True, timeout=30)
    return json.loads(result.stdout)


@cache
def fetch(commit):
    inputs.git("fetch", "--quiet", "--depth=1", "--filter=blob:none", "origin", commit)


def job_pattern(name):
    return re.compile(re.escape(name) + r"(?P<entry> \(.*?\))?(?P<inner> / .*)?")


def unreadable(job_name, name):
    if job_name.endswith("...") and (job_name.startswith(name) or name.startswith(job_name[:-3])):
        return True
    return job_name.startswith((f"{name} (", f"{name} /")) and not job_pattern(name).fullmatch(job_name)


def require_success(repository, run_id, name):
    run = api(f"repos/{repository}/actions/runs/{run_id}")
    if run["status"] != "completed" or run["conclusion"] not in ("success", "failure"):
        raise NotReusable(f"run {run_id} is {run['conclusion'] or run['status']}")
    page = api(f"repos/{repository}/actions/runs/{run_id}/attempts/{run['run_attempt']}/jobs?per_page=100")
    if page["total_count"] > len(page["jobs"]):
        raise NotReusable(f"run {run_id} has too many jobs to check")
    if any(unreadable(job["name"], name) for job in page["jobs"]):
        raise NotReusable(f"a job name of {name} is cut or ambiguous in run {run_id}")
    pattern = job_pattern(name)
    matches = [(match, job) for job in page["jobs"] for match in [pattern.fullmatch(job["name"])] if match]
    shapes = {(bool(match["entry"]), bool(match["inner"])) for match, _ in matches}
    if len(shapes) > 1 or len({job["name"] for _, job in matches}) < len(matches):
        raise NotReusable(f"several jobs are called {name} in run {run_id}")
    conclusions = {}
    for match, job in matches:
        if job["conclusion"] != "skipped":
            conclusions.setdefault(match["entry"], set()).add(job["conclusion"])
    entries = {match["entry"] for match, _ in matches}
    if not entries or any(conclusions.get(entry) != {"success"} for entry in entries):
        raise NotReusable(f"{name} did not pass in run {run_id}")


def carry_artifacts(repository, run_id, names, directory):
    for name in names:
        subprocess.run(
            ["gh", "run", "download", str(run_id), "--repo", repository, "--name", name, "--dir", directory],
            check=True, capture_output=True, text=True, timeout=60,
        )


def workflow_file(ref):
    return attestation.workflow_path(ref).split("/", 2)[2]


class Planner:
    def __init__(self, checks, env, now):
        self.checks = checks
        self.env = env
        self.now = now
        self.repository = env["GITHUB_REPOSITORY"]
        self.day = time.strftime("%Y-%m-%d", time.gmtime(now))
        self.workflows = inputs.workflow_text(env["GITHUB_WORKSPACE"])
        self.workflow = Path(env["GITHUB_WORKSPACE"], workflow_file(env["GITHUB_WORKFLOW_REF"])).read_text(encoding="utf-8")
        self.image = inputs.runner_image()
        self.signing_keys = cache(attestation.signing_keys)
        self.remote_digest = cache(inputs.remote_digest)

    def key(self, check_id, commit):
        check = self.checks[check_id]
        remotes = {url: self.remote_digest(url) for url in check.get("remotes", [])}
        return inputs.key(self.repository, check_id, check, commit, self.image, remotes, self.day)

    def object_name(self, key):
        return f"{self.repository}/{key}"

    def reuse(self, check_id, key):
        token = store.read(self.object_name(key))
        claims = attestation.verify(
            token, key, self.signing_keys(), self.env["GITHUB_REPOSITORY_ID"], self.env["GITHUB_WORKFLOW_REF"], self.now
        )
        fetch(claims["sha"])
        if self.key(check_id, claims["sha"]) != key:
            raise NotReusable(f"run {claims['run_id']} tested other inputs")
        check = self.checks[check_id]
        require_success(self.repository, claims["run_id"], check["name"])
        carry_artifacts(self.repository, claims["run_id"], check.get("artifacts", []), self.env["CARRIED_DIR"])
        return claims["run_id"]


def reason(error):
    detail = getattr(error, "stderr", None)
    return f"{error} {detail or ''}".strip().replace("\n", " ")


def recordable(env):
    if env["GITHUB_EVENT_NAME"] not in ("push", "pull_request"):
        return False
    event = json.loads(Path(env["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
    return not (event.get("head_commit") or {}).get("message", "").startswith("chore(release):")


def decide(planner, commit):
    floating = inputs.unpinned(planner.workflows)
    if floating:
        print(f"::warning title=Nothing can be skipped::not pinned to a commit: {', '.join(floating)}")
        return {}, {}
    reused, pending = {}, {}
    for check_id, check in planner.checks.items():
        try:
            definition.require_reusable(planner.workflow, check_id, check)
            key = planner.key(check_id, commit)
        except Exception as error:
            print(f"::warning title={check_id} always runs::{reason(error)}")
            continue
        try:
            reused[check_id] = planner.reuse(check_id, key)
        except Exception as error:
            print(f"{check_id}: runs, {reason(error)}")
            pending[check_id] = key
    return reused, pending


def record(planner, pending):
    for check_id, key in pending.items():
        try:
            store.write(planner.object_name(key), attestation.mint(key))
        except Exception as error:
            print(f"::warning title=Pass not recorded::{check_id}: {reason(error)}")


def report(planner, reused):
    server = planner.env.get("GITHUB_SERVER_URL", "https://github.com")
    rows = [
        f"| {i} | "
        + (f"already passed in [{reused[i]}]({server}/{planner.repository}/actions/runs/{reused[i]}) |" if i in reused else "runs |")
        for i in planner.checks
    ]
    return "\n".join(["### Plan", "", "| Check | Decision |", "|---|---|", *rows, ""])


def append(path, text):
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(text)


def main(env, now):
    checks = json.loads(env["CHECKS"])
    if not recordable(env):
        print("this event is never skipped and never recorded")
        return
    planner = Planner(checks, env, now)
    reused, pending = decide(planner, env["GITHUB_SHA"])
    carried = any(checks[check_id].get("artifacts") for check_id in reused)
    append(env["GITHUB_OUTPUT"], f"skip={json.dumps(sorted(reused))}\ncarried={json.dumps(carried)}\n")
    append(env["GITHUB_STEP_SUMMARY"], report(planner, reused))
    record(planner, pending)


if __name__ == "__main__":
    main(os.environ, time.time())
