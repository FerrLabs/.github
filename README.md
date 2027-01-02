<div align="center">

<h1><img src=".github/logo.svg" alt="" width="48" height="48" align="absmiddle"> FerrLabs <code>.github</code></h1>

**Organization-level defaults for every FerrLabs repository.**

Community health files, the org profile, shared reusable workflows and config presets,<br />
inherited automatically by any repo that does not ship its own version.

[![License](https://img.shields.io/github/license/FerrLabs/.github)](LICENSE)

[github.com/FerrLabs](https://github.com/FerrLabs)

</div>

## What's in here

| Path | Purpose |
|------|---------|
| `profile/README.md` | The public [organization profile](https://github.com/FerrLabs) page. |
| `.github/workflows/` | **Reusable workflows** (`reusable-all-passed`, the single required check, see [docs/all-passed.md](docs/all-passed.md); `reusable-ci-*` for Astro, Go, Node and Rust, `reusable-docker-build`, `reusable-ferrflow-release`, `reusable-fuzz-rust`, `reusable-locale-parity`, see [docs/locale-parity.md](docs/locale-parity.md), `reusable-pr-title`, `reusable-release-rust`, `reusable-security-scan`, `reusable-sonarqube-scan`, which gates pull requests, see [docs/sonar-pr-gate.md](docs/sonar-pr-gate.md)) called by repos via `workflow_call`. |
| `.github/actions/` | **Composite actions**: `plan-checks` skips a check that already passed on the same inputs, see [docs/skip-unchanged.md](docs/skip-unchanged.md); `setup-sccache`; `sast-external-issues`. |
| `workflow-templates/` | **Starter workflows** shown under *Actions → New workflow* (CI for Astro/Go/Node/Rust, docker-publish, release, scorecard, pr-title, security-scan), each with its `.properties.json`. |
| `snippets/` | Config files to **copy into** repos: `CODEOWNERS`, `renovate.json`, `dependabot.yml`, `deny.toml`, `typos.toml`, `.gitleaksignore`, `.trivyignore`. Not inherited; these are templates to drop in. |
| `default.json` / `renovate.json` | Shared **Renovate** config. `default.json` is the global config of the self-hosted Renovate (a CronJob in FerrLabs/Infra, `platform/renovate`); `renovate.json` is the org-wide preset. |
| `SECURITY.md`, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, `SUPPORT.md` | Community health files inherited org-wide. |
| `.github/ISSUE_TEMPLATE/`, `.github/PULL_REQUEST_TEMPLATE.md` | Default issue and PR templates inherited by repos without their own. |

## Blocking by default

Warnings, audits and security findings fail the reusable workflows. See [docs/blocking-checks.md](docs/blocking-checks.md) to accept a finding or turn a gate off.

## How inheritance works

GitHub falls back to this repo when a target repo is missing a given file:

- **Inherited org-wide:** health files (`SECURITY`, `CONTRIBUTING`, `CODE_OF_CONDUCT`,
  `SUPPORT`), issue templates, the PR template, and the profile page.
- **Opt-in per repo:** reusable workflows (referenced explicitly with `uses:`),
  starter workflows (picked from the UI), and everything in `snippets/` (copied in).

A repo overrides any inherited file simply by committing its own.

## Conventions

- Commits and PR titles follow [Conventional Commits](https://www.conventionalcommits.org/);
  versioning and changelogs are automated with
  [FerrFlow](https://github.com/FerrLabs/FerrFlow).
- See [CONTRIBUTING.md](CONTRIBUTING.md) before opening a pull request.

## License

[MPL-2.0](LICENSE).
