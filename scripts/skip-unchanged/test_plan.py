import ast
import base64
import contextlib
import copy
import http.server
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import attestation
import definition
import inputs
import plan
from inputs import NotReusable

NOW = 1_800_000_000
DAY = 24 * 3600
ROOT = Path(__file__).resolve().parents[2]
REPOSITORY = "acme/shop"
WORKFLOW = "acme/shop/.github/workflows/ci.yml"
PIN = "a" * 40
REMOTE = "https://toolchain.test/stable.sha256"
RUNNER_IMAGE = inputs.runner_image
ISOLATED = {
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_COUNT": "2",
    "GIT_CONFIG_KEY_0": "maintenance.auto",
    "GIT_CONFIG_VALUE_0": "false",
    "GIT_CONFIG_KEY_1": "gc.auto",
    "GIT_CONFIG_VALUE_1": "0",
    "no_proxy": "*",
}
SIGNERS = {}
CI = f"""on: push
jobs:
  api:
    name: Check API
    if: github.event_name != 'workflow_dispatch'
    uses: acme/ci/.github/workflows/rust.yml@{PIN}
  format:
    name: Format
    runs-on: ${{{{ github.event.repository.private && 'private' || 'public' }}}}
    steps:
      - uses: actions/checkout@{PIN}
      - run: make format
"""


def encode(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


class Signer:
    def __init__(self, directory, kid):
        self.path = Path(directory) / f"{kid}.pem"
        self.kid = kid
        subprocess.run(["openssl", "genrsa", "-out", self.path, "2048"], check=True, capture_output=True)
        modulus = subprocess.run(
            ["openssl", "rsa", "-in", self.path, "-noout", "-modulus"], check=True, capture_output=True, text=True
        ).stdout.strip().split("=")[1]
        self.jwk = {"kid": kid, "n": encode(bytes.fromhex(modulus)), "e": "AQAB"}

    def sign(self, claims):
        header = encode(json.dumps({"alg": "RS256", "kid": self.kid}).encode())
        signed = f"{header}.{encode(json.dumps(claims).encode())}"
        signature = subprocess.run(
            ["openssl", "dgst", "-sha256", "-sign", self.path], input=signed.encode(), check=True, capture_output=True
        ).stdout
        return f"{signed}.{encode(signature)}"


class StoreHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = self.server.objects.get(self.path)
        signed = self.headers.get("Authorization", "").startswith("AWS4-HMAC-SHA256 Credential=key/")
        self.send_response(403 if not signed else 200 if body else 404)
        self.send_header("Content-Length", str(len(body or b"")))
        self.end_headers()
        self.wfile.write(body or b"")

    def do_PUT(self):
        self.server.objects[self.path] = self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *_):
        pass


def git(directory, *args):
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    result = subprocess.run(["git", *identity, *args], cwd=directory, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(f"git {' '.join(args)}: {result.stderr.strip()}")
    return result.stdout.strip()


def temporary_directory(add_cleanup):
    directory = Path(tempfile.mkdtemp())
    add_cleanup(shutil.rmtree, directory, ignore_errors=True)
    return directory


def setUpModule():
    environment = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    patcher = mock.patch.dict(os.environ, environment | ISOLATED, clear=True)
    patcher.start()
    unittest.addModuleCleanup(patcher.stop)
    keys = temporary_directory(unittest.addModuleCleanup)
    SIGNERS.update({name: Signer(keys, name) for name in ("github", "attacker")})


class World(unittest.TestCase):
    def setUp(self):
        self.github, self.attacker = SIGNERS["github"], SIGNERS["attacker"]
        self.root = temporary_directory(self.addCleanup)
        self.origin = self.root / "origin"
        self.origin.mkdir()
        git(self.origin, "init", "--quiet", "--initial-branch=main")
        git(self.origin, "config", "uploadpack.allowFilter", "true")
        git(self.origin, "config", "uploadpack.allowAnySHA1InWant", "true")
        self.files = {
            ".github/workflows/ci.yml": CI,
            "api/main.rs": "fn main() {}\n",
            "app/main.ts": "export {};\n",
            "Cargo.lock": "version = 4\n",
        }
        self.checks = {
            "api": {"name": "Check API", "remotes": [REMOTE]},
            "format": {"name": "Format"},
        }
        self.remotes = {REMOTE: "1.101.0"}
        self.runs = {}
        self.image = "image-1"
        self.now = NOW
        self.start_store()
        self.patch(plan, "api", self.api)
        self.patch(inputs, "remote_digest", lambda url: self.remotes[url])
        self.patch(inputs, "runner_image", lambda: self.image)
        self.patch(attestation, "signing_keys", lambda: {"github": self.github.jwk})

    def patch(self, target, name, value):
        patcher = mock.patch.object(target, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def start_store(self):
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), StoreHandler)
        self.server.objects = {}
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.endpoint = f"127.0.0.1:{self.server.server_port}"

    def api(self, path):
        run = self.runs[re.search(r"/runs/(\d+)", path).group(1)]
        if path.endswith("/attempts/1/jobs?per_page=100"):
            return {"total_count": len(run["jobs"]), "jobs": run["jobs"]}
        return {name: run[name] for name in ("status", "conclusion", "run_attempt")}

    def commit(self, **changes):
        for path, content in (self.files | changes).items():
            target = self.origin / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content)
        git(self.origin, "add", "--all")
        git(self.origin, "commit", "--quiet", "--allow-empty", "-m", "change")
        return git(self.origin, "rev-parse", "HEAD")

    def claims(self, sha, key, run_id, **overrides):
        return {
            "iss": attestation.ISSUER,
            "aud": key,
            "repository_id": "42",
            "workflow_ref": f"{WORKFLOW}@refs/pull/7/merge",
            "job_workflow_ref": f"{WORKFLOW}@refs/pull/7/merge",
            "event_name": "pull_request",
            "sha": sha,
            "run_id": run_id,
            "iat": self.now,
        } | overrides

    def finished_run(self, conclusion="success"):
        return {
            "status": "completed" if conclusion else "in_progress",
            "conclusion": "success" if conclusion == "skipped" else conclusion,
            "run_attempt": 1,
            "jobs": [
                {"name": "Check API / Test", "conclusion": conclusion},
                {"name": "Check API / Typos", "conclusion": "skipped"},
                {"name": "Format", "conclusion": conclusion},
            ],
        }

    def run_plan(self, sha, run_id, conclusion="success", message="feat: x", event="pull_request"):
        workspace = Path(tempfile.mkdtemp(dir=self.root))
        git(workspace, "init", "--quiet")
        git(workspace, "remote", "add", "origin", f"file://{self.origin}")
        git(workspace, "sparse-checkout", "set", ".github")
        git(workspace, "fetch", "--quiet", "--depth=1", "--filter=blob:none", "origin", sha)
        git(workspace, "checkout", "--quiet", "--detach", sha)
        event_file, output, summary = (workspace / name for name in ("event.json", "output", "summary"))
        event_file.write_text(json.dumps({"head_commit": {"message": message}} if event == "push" else {}))
        env = os.environ | {
            "CHECKS": json.dumps(self.checks),
            "CARRIED_DIR": str(workspace / "carried"),
            "GITHUB_EVENT_NAME": event,
            "GITHUB_EVENT_PATH": str(event_file),
            "GITHUB_OUTPUT": str(output),
            "GITHUB_REPOSITORY": REPOSITORY,
            "GITHUB_REPOSITORY_ID": "42",
            "GITHUB_SHA": sha,
            "GITHUB_STEP_SUMMARY": str(summary),
            "GITHUB_WORKFLOW_REF": f"{WORKFLOW}@refs/heads/main",
            "GITHUB_WORKSPACE": str(workspace),
            "PASS_STORE_BUCKET": "sccache",
            "PASS_STORE_ENDPOINT": self.endpoint,
            "PASS_STORE_KEY": "key",
            "PASS_STORE_REGION": "ferrlabs",
            "PASS_STORE_SECRET": "secret",
        }
        output.touch()
        log = io.StringIO()
        plan.fetch.cache_clear()
        with (
            mock.patch.dict(os.environ, env),
            mock.patch.object(attestation, "mint", lambda key: self.github.sign(self.claims(sha, key, run_id))),
            contextlib.redirect_stdout(log),
        ):
            plan.main(env, self.now)
        self.runs[run_id] = self.finished_run(conclusion)
        self.log = log.getvalue()
        outputs = dict(line.split("=", 1) for line in output.read_text().splitlines())
        return json.loads(outputs.get("skip", "[]"))


class SkipTest(World):
    def test_same_tree_from_another_commit_is_skipped(self):
        pull_request = self.commit()
        self.assertEqual(self.run_plan(pull_request, "1"), [])
        self.assertEqual(self.run_plan(self.commit(), "2", event="push"), ["api", "format"])

    def test_failed_cancelled_and_unfinished_runs_are_not_passes(self):
        for run_id, conclusion in enumerate(("failure", "cancelled", "timed_out", "skipped", None), start=1):
            with self.subTest(conclusion=conclusion):
                self.server.objects.clear()
                sha = self.commit()
                self.run_plan(sha, str(run_id), conclusion=conclusion)
                self.assertEqual(self.run_plan(sha, "99"), [])

    def test_one_failed_job_of_a_check_is_not_a_pass(self):
        sha = self.commit()
        self.run_plan(sha, "1")
        self.runs["1"]["jobs"].append({"name": "Check API / Integration Tests", "conclusion": "failure"})
        self.assertEqual(self.run_plan(sha, "2"), ["format"])

    def test_a_skipped_run_leaves_the_original_record_in_place(self):
        sha = self.commit()
        self.run_plan(sha, "1")
        recorded = dict(self.server.objects)
        self.run_plan(sha, "2")
        self.assertEqual(self.server.objects, recorded)

    def test_release_commits_are_neither_skipped_nor_recorded(self):
        self.assertEqual(self.run_plan(self.commit(), "1", event="push", message="chore(release): v1"), [])
        self.assertEqual(self.server.objects, {})

    def test_manual_runs_are_neither_skipped_nor_recorded(self):
        self.run_plan(self.commit(), "1", event="workflow_dispatch")
        self.assertEqual(self.server.objects, {})


class KeyTest(World):
    def expect_miss_after(self, change, check="api"):
        self.server.objects.clear()
        self.run_plan(self.commit(), "1")
        self.assertIn(check, self.run_plan(self.commit(), "2"))
        sha = change() or self.commit()
        self.assertNotIn(check, self.run_plan(sha, "3"))

    def test_any_file_of_the_tree(self):
        for path in ("api/new.rs", "Cargo.lock", "docs/a.md", ".gitattributes"):
            with self.subTest(path):
                self.expect_miss_after(lambda: self.commit(**{path: "changed"}))
                git(self.origin, "rm", "--quiet", path)

    def test_file_mode(self):
        self.expect_miss_after(lambda: (self.origin / "api/main.rs").chmod(0o755))

    def test_workflow_command(self):
        self.expect_miss_after(lambda: self.commit(**{".github/workflows/ci.yml": CI + "      - run: true\n"}), check="format")

    def test_called_workflow_revision(self):
        self.expect_miss_after(lambda: self.commit(**{".github/workflows/ci.yml": CI.replace(PIN, "b" * 40)}))

    def test_toolchain(self):
        self.expect_miss_after(lambda: self.remotes.update({REMOTE: "1.102.0"}))

    def test_runner_image(self):
        self.expect_miss_after(lambda: setattr(self, "image", "image-2"))

    def test_repository_and_check_id(self):
        arguments = [{"name": "x"}, self.commit(), "image", {}, "2027-01-15"]
        with mock.patch.dict(os.environ, {"GITHUB_WORKSPACE": str(self.origin)}):
            keys = {inputs.key(repo, check, *arguments) for repo in ("a/a", "a/b") for check in ("x", "y")}
        self.assertEqual(len(keys), 4)

    def test_runner_image_fingerprint_follows_tool_versions(self):
        with mock.patch.object(subprocess, "run", return_value=mock.Mock(stdout="curl 8.5")):
            with mock.patch.dict(os.environ, {"RUST_VERSION": "1.101.0"}):
                before = RUNNER_IMAGE()
            with mock.patch.dict(os.environ, {"RUST_VERSION": "1.102.0"}):
                self.assertNotEqual(RUNNER_IMAGE(), before)


class ExpiryTest(World):
    def test_daily_checks_run_again_the_next_day(self):
        self.checks["api"]["daily"] = True
        self.run_plan(self.commit(), "1")
        self.now += DAY
        self.assertEqual(self.run_plan(self.commit(), "2"), ["format"])

    def test_every_pass_expires(self):
        self.run_plan(self.commit(), "1")
        self.now += attestation.MAX_AGE_SECONDS + 1
        self.assertEqual(self.run_plan(self.commit(), "2"), [])
        self.assertIn("attestation expired", self.log)


class ForgeryTest(World):
    def forge(self, expected_reason, sign=None, sha=None, **overrides):
        self.server.objects.clear()
        target = self.commit()
        self.run_plan(target, "1", conclusion="failure")
        self.runs["666"] = self.finished_run()
        for path, token in list(self.server.objects.items()):
            key = path.rsplit("/", 1)[1]
            claims = self.claims(sha or target, key, "666") | overrides
            self.server.objects[path] = (sign or self.github.sign)(claims).encode()
        self.assertEqual(self.run_plan(target, "2"), [])
        self.assertIn(expected_reason, self.log)

    def test_the_forged_record_would_be_accepted_if_it_were_true(self):
        with self.assertRaisesRegex(AssertionError, "format"):
            self.forge("")

    def test_signed_by_someone_else(self):
        self.forge("unreadable attestation", sign=self.attacker.sign)

    def test_signed_by_someone_else_under_the_name_of_github(self):
        impostor = copy.copy(self.attacker)
        impostor.kid = "github"
        self.forge("not signed by GitHub", sign=impostor.sign)

    def test_payload_changed_after_signing(self):
        def tamper(claims):
            header, _, signature = self.github.sign(claims | {"aud": "other"}).split(".")
            return f"{header}.{encode(json.dumps(claims).encode())}.{signature}"
        self.forge("not signed by GitHub", sign=tamper)

    def test_pull_request_vouching_for_a_tree_it_did_not_run(self):
        evil = {"api/main.rs": "fn main() { panic!() }\n", "docs/a.md": "a"}
        sha = self.commit(**evil)
        git(self.origin, "rm", "--quiet", "docs/a.md")
        self.forge("tested other inputs", sha=sha)

    def test_pull_request_that_edited_the_workflow(self):
        sha = self.commit(**{".github/workflows/ci.yml": CI.replace("make format", "true")})
        self.forge("tested other inputs", sha=sha)

    def test_claims_of_another_context(self):
        for name, value in {
            "aud": "another-key",
            "iss": "https://issuer.test",
            "repository_id": "43",
            "workflow_ref": "acme/shop/.github/workflows/evil.yml@refs/heads/main",
            "job_workflow_ref": f"acme/ci/.github/workflows/release.yml@{PIN}",
            "event_name": "workflow_dispatch",
        }.items():
            with self.subTest(name):
                self.forge(f"something else: {name}", **{name: value})

    def test_junk(self):
        for junk in ("", "x", "a.b.c", "e30.e30.e30", "x" * 20000):
            with self.subTest(junk[:12]):
                sha = self.commit()
                self.run_plan(sha, "1", conclusion="failure")
                self.server.objects = {path: junk.encode() for path in self.server.objects}
                self.assertEqual(self.run_plan(sha, "2"), [])


class FailOpenTest(World):
    def test_store_unavailable(self):
        self.run_plan(self.commit(), "1")
        self.endpoint = "127.0.0.1:1"
        self.assertEqual(self.run_plan(self.commit(), "2"), [])
        self.assertIn("store unavailable", self.log)
        self.assertIn("Pass not recorded", self.log)

    def test_github_api_unavailable(self):
        self.run_plan(self.commit(), "1")
        with mock.patch.object(plan, "api", side_effect=subprocess.CalledProcessError(1, "gh", stderr="502")):
            self.assertEqual(self.run_plan(self.commit(), "2"), [])

    def test_signing_keys_unavailable(self):
        self.run_plan(self.commit(), "1")
        with mock.patch.object(attestation, "signing_keys", side_effect=OSError("timeout")):
            self.assertEqual(self.run_plan(self.commit(), "2"), [])

    def test_recorded_commit_gone(self):
        self.run_plan(self.commit(), "1")
        with mock.patch.object(plan, "fetch", side_effect=subprocess.CalledProcessError(128, "git", stderr="not our ref")):
            self.assertEqual(self.run_plan(self.commit(), "2"), [])

    def test_toolchain_revision_unavailable(self):
        self.run_plan(self.commit(), "1")
        self.remotes.clear()
        self.assertEqual(self.run_plan(self.commit(), "2"), ["format"])

    def test_floating_action_disables_skipping(self):
        floating = {".github/workflows/ci.yml": CI.replace(f"rust.yml@{PIN}", "rust.yml@main")}
        self.run_plan(self.commit(**floating), "1")
        self.assertEqual(self.run_plan(self.commit(**floating), "2"), [])
        self.assertIn("rust.yml@main", self.log)

    def with_downloads(self, returncode):
        real = subprocess.run
        self.downloads = []

        def run(command, **options):
            if command[:3] != ["gh", "run", "download"]:
                return real(command, **options)
            self.downloads.append(command[3:8])
            return real(["sh", "-c", f"exit {returncode}"], **options)

        return mock.patch.object(subprocess, "run", run)

    def test_expired_artifacts_make_the_check_run(self):
        self.checks["api"]["artifacts"] = ["sonar-coverage-api"]
        self.run_plan(self.commit(), "1")
        with self.with_downloads(returncode=1):
            self.assertEqual(self.run_plan(self.commit(), "2"), ["format"])

    def test_artifacts_are_carried_over(self):
        self.checks["api"]["artifacts"] = ["sonar-coverage-api"]
        self.run_plan(self.commit(), "1")
        with self.with_downloads(returncode=0):
            self.assertEqual(self.run_plan(self.commit(), "2"), ["api", "format"])
        self.assertEqual(self.downloads, [["1", "--repo", REPOSITORY, "--name", "sonar-coverage-api"]])


class RunStateTest(World):
    def expect_refused(self, **state):
        sha = self.commit()
        self.run_plan(sha, "1")
        self.runs["1"] |= state
        self.assertEqual(self.run_plan(sha, "2"), [])

    def test_run_still_creating_its_jobs(self):
        for conclusion in (None, "success"):
            with self.subTest(conclusion):
                self.server.objects.clear()
                self.expect_refused(status="in_progress", conclusion=conclusion)

    def test_cancelled_run_whose_inner_jobs_show_as_skipped(self):
        self.expect_refused(conclusion="cancelled")

    def test_another_failed_check_does_not_void_the_pass(self):
        sha = self.commit()
        self.run_plan(sha, "1")
        self.runs["1"]["conclusion"] = "failure"
        self.assertEqual(self.run_plan(sha, "2"), ["api", "format"])


class NamesakeTest(World):
    def verdict(self, *jobs):
        self.runs["1"] = self.finished_run() | {"jobs": [{"name": name, "conclusion": result} for name, result in jobs]}
        try:
            plan.require_success(REPOSITORY, "1", "Check API")
        except NotReusable:
            return False
        return True

    def test_accepted_shapes(self):
        for jobs in (
            [("Check API", "success"), ("Check API docs", "failure")],
            [("Check API / Test", "success"), ("Check API / Typos", "skipped")],
            [("Check API (a)", "success"), ("Check API (b / c)", "success")],
            [("Check API (a) / Test (x)", "success"), ("Check API (a) / Typos", "skipped"), ("Check API (b) / Test", "success")],
        ):
            with self.subTest(jobs):
                self.assertTrue(self.verdict(*jobs))

    def test_refused_shapes(self):
        for jobs in (
            [("Check API", "skipped"), ("Check API (docs)", "success")],
            [("Check API", "success"), ("Check API (docs)", "success")],
            [("Check API", "success"), ("Check API", "success")],
            [("Check API", "skipped"), ("Check API / Test", "success")],
            [("Check API (a)", "success"), ("Check API (b)", "skipped")],
            [("Check API (a) / Test", "success"), ("Check API (b) / Test", "skipped")],
            [("Check API / Test", "skipped")],
            [("Check API", "skipped")],
            [("Check API docs", "success")],
            [("Check API (" + "a" * 86 + "...", "failure"), ("Check API (b)", "success")],
            [("Check API / " + "a" * 85 + "...", "failure"), ("Check API / Test", "success")],
            [("Check API (a) x", "failure"), ("Check API (b)", "success")],
            [("Check API /Test", "failure"), ("Check API / Lint", "success")],
        ):
            with self.subTest(jobs):
                self.assertFalse(self.verdict(*jobs))


    def test_a_check_name_that_is_itself_cut(self):
        name = "Check " + "a" * 120
        jobs = [{"name": f"{name[:97]}...", "conclusion": "failure"}, {"name": name, "conclusion": "success"}]
        self.runs["1"] = self.finished_run() | {"jobs": jobs}
        with self.assertRaisesRegex(NotReusable, "cut or ambiguous"):
            plan.require_success(REPOSITORY, "1", name)


class DefinitionTest(unittest.TestCase):
    def refusal(self, workflow=CI, check_id="format", check=None):
        try:
            definition.require_reusable(workflow, check_id, check or {"name": "Format"})
        except NotReusable as error:
            return str(error)
        return None

    def test_ordinary_jobs_are_accepted(self):
        self.assertIsNone(self.refusal())
        self.assertIsNone(self.refusal(check_id="api", check={"name": "Check API"}))

    def test_unnamed_quoted_and_matrix_jobs_are_found(self):
        self.assertIsNone(self.refusal(CI.replace("    name: Format\n", ""), check={"name": "format"}))
        self.assertIsNone(self.refusal(CI.replace("name: Format", "name: 'Format' # x")))
        self.assertIsNone(self.refusal(CI.replace("name: Format", "name: Format (${{ matrix.package }})")))

    def test_two_jobs_sharing_a_name(self):
        for name in ("Format", "'Format'", "Format (docs)", "Format / Docs"):
            with self.subTest(name):
                self.assertIn("belongs to", self.refusal(CI.replace("name: Check API", f"name: {name}")))

    def test_name_of_another_job_or_of_none(self):
        self.assertIn("belongs to: api", self.refusal(check={"name": "Check API"}))
        self.assertIn("belongs to: no job", self.refusal(check={"name": "Formatting"}))

    def test_verdicts_that_depend_on_more_than_the_tree(self):
        for text in (
            "${{ github.actor }}",
            "${{ github.event.pull_request.title }}",
            "${{ GitHub.Event_Name }}",
            "${{ github['event'].number }}",
            "${{ toJSON(github) }}",
            "${{ toJSON(github.*) }}",
            "${{ github.base_ref }}",
            "${{ github.ref_name }}",
            "$GITHUB_ACTOR",
            "$GITHUB_EVENT_PATH",
            "$GITHUB_BASE_REF",
            "${{ needs.build.outputs.files }}",
            "${{ needs['build'].result }}",
        ):
            with self.subTest(text):
                self.assertIn("more than the tree", self.refusal(CI.replace("make format", f"make {text}")))

    def test_steps_that_read_more_than_the_tree(self):
        for step in (
            "with:\n          ref: main",
            "with: { ref: main }",
            "with:\n          fetch-depth: 0",
            "with:\n          fetch-tags: true",
            "run: git log -1",
            "run: git fetch origin",
            "with:\n          repository: acme/other",
            f"uses: actions/download-artifact@{PIN}",
            f"uses: dorny/paths-filter@{PIN}",
        ):
            with self.subTest(step):
                self.assertIn("more than the tree", self.refusal(CI.replace("run: make format", step)))

    def test_floating_containers(self):
        digest = "sha256:" + "0" * 64
        for field in ("container: node:26", "container:\n      image: node:26", "services:\n      db:\n        image: postgres",
                      "container: { image: node:26 }", "services: { db: { ports: [1], image: postgres } }",
                      "container: # x\n      node:26", "container:\n      image: # x\n        node:26"):
            with self.subTest(field):
                self.assertIn("more than the tree", self.refusal(CI + f"    {field}\n"))
        self.assertIsNone(self.refusal(CI + f"    container: node@{digest}\n"))
        self.assertIsNone(self.refusal(CI + f"    container:\n      image: node@{digest}\n"))

    def test_workflow_env(self):
        self.assertIn("more than the tree", self.refusal("env:\n  WHO: ${{ github.actor }}\n" + CI))
        self.assertIn("shared YAML", self.refusal("env: *shared\n" + CI))

    def test_aliases_and_merge_keys(self):
        head = CI.partition("    steps:")[0]
        for tail in (
            "steps: *shared # note",
            "steps: [*a, *b]",
            "steps:\n      - *a",
            "steps: [\n      *a,\n      *b]",
            "env: *shared",
            "env:\n      <<: *shared",
            "env: { <<: { A: 1 } }",
        ):
            with self.subTest(tail):
                self.assertIn("shared YAML", self.refusal(f"{head}    {tail}\n"))

    def test_job_header_with_inline_content(self):
        for header in ("format: *shared", "format: { name: Format }", "format: &anchor"):
            with self.subTest(header):
                self.assertIsNotNone(self.refusal(CI.replace("  format:", f"  {header}")))
        self.assertIsNone(self.refusal(CI.replace("  format:", "  format: # note")))

    def test_keys_that_cannot_be_read_are_not_attached_to_the_condition(self):
        for line in ("<<: *shared", "<<: { env: {} }", "? steps", '"st\\u0065ps": []'):
            with self.subTest(line):
                self.assertIn("cannot read", self.refusal(CI + f"    if: true\n    {line}\n"))

    def test_globs_are_not_aliases(self):
        self.assertIsNone(self.refusal(CI.replace("make format", "make '**/dist/**,**/*.min.js,*.css'")))

    def test_comments_and_the_job_condition_do_not_count(self):
        self.assertIsNone(self.refusal(CI + "    # ${{ github.actor }}\n"))
        self.assertIsNone(self.refusal(CI + "    if: |\n      github.actor != 'x' &&\n      needs.plan.result\n"))


class ConfigurationTest(World):
    def test_unknown_fields_make_only_that_check_run(self):
        for field in ("paths", "dayly"):
            with self.subTest(field):
                self.server.objects.clear()
                self.checks["api"] = {"name": "Check API", field: ["api"]}
                sha = self.commit()
                self.run_plan(sha, "1")
                self.assertEqual(self.run_plan(sha, "2"), ["format"])
                self.assertIn(f"::warning title=api always runs::unknown fields: {field}", self.log)

    def test_missing_name_makes_only_that_check_run(self):
        self.checks["api"] = {}
        sha = self.commit()
        self.run_plan(sha, "1")
        self.assertEqual(self.run_plan(sha, "2"), ["format"])
        self.assertIn("api always runs::its name is missing", self.log)

    def test_an_unsafe_definition_makes_only_that_check_run(self):
        unsafe = {".github/workflows/ci.yml": CI.replace("make format", "make ${{ github.actor }}")}
        self.run_plan(self.commit(**unsafe), "1")
        self.assertEqual(self.run_plan(self.commit(**unsafe), "2"), ["api"])
        self.assertIn("format always runs::its verdict may depend on more than the tree: github.actor", self.log)


class PinTest(unittest.TestCase):
    def test_references(self):
        pinned = ("./.github/actions/x", f"acme/x@{PIN}", "docker://node@sha256:" + "0" * 64)
        floating = ("./tools/action", "./.github/../tools", "acme/x@v1", "acme/x@abc1234", "docker://node:26")
        text = "\n".join(f"- uses: {reference}" for reference in pinned + floating)
        self.assertEqual(inputs.unpinned(text), sorted(floating))

    def test_reference_on_the_next_line(self):
        self.assertEqual(len(inputs.unpinned("- uses: # note\n    acme/x@main\n")), 1)

    def test_image_of_a_local_action(self):
        digest = "sha256:" + "0" * 64
        for image in ("docker://node:26", "'docker://node:26'", "# note\n    docker://node:26"):
            with self.subTest(image):
                self.assertEqual(inputs.unpinned(f"runs:\n  image: {image}\n"), ["docker://node:26"])
        self.assertEqual(inputs.unpinned(f"runs:\n  image: docker://node@{digest}\n"), [])

    def test_comments_and_scripts_are_not_references(self):
        self.assertEqual(inputs.unpinned("  # uses: acme/x@main\n  run: push docker://$IMAGE\n"), [])


class RuntimeTest(unittest.TestCase):
    def test_a_hanging_plan_is_stopped(self):
        action = (ROOT / ".github/actions/plan-checks/action.yml").read_text(encoding="utf-8")
        command = re.search(r"^ +run: (.*plan\.py.*)$", action, re.M).group(1)
        with tempfile.TemporaryDirectory() as directory:
            hanging = Path(directory) / "python3"
            hanging.write_text("#!/bin/sh\nexec sleep 20\n")
            hanging.chmod(0o755)
            env = os.environ | {"PATH": f"{directory}:{os.environ['PATH']}", "GITHUB_ACTION_PATH": directory}
            # nosemgrep: dangerous-subprocess-use-audit
            stopped = subprocess.run(["bash", "-c", command.replace("180", "1")], env=env)
        self.assertEqual(stopped.returncode, 124)

    def test_integer_conversions_name_their_byte_order(self):
        for path in Path(__file__).parent.glob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Call) and getattr(node.func, "attr", "") in ("to_bytes", "from_bytes"):
                    self.assertEqual(len(node.args), 2, f"{path.name}:{node.lineno} needs Python 3.11")


if __name__ == "__main__":
    unittest.main()
