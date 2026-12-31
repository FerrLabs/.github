# Warnings and findings fail CI

The reusable workflows fail on warnings, audits and security findings. Fix them. A finding with no upstream fix is accepted by name, with its reason, in the tool's own ignore file.

| Check | Accept one finding | Turn the gate off |
|---|---|---|
| rustc, rustdoc, clippy (Cargo 1.97 or later) | `#[allow(<lint>, reason = "...")]`, or `[lints]` in `Cargo.toml` | `fail-on-warnings: false` (clippy also needs `clippy-args: ''`) |
| cargo audit | `.cargo/audit.toml` `[advisories] ignore`, or `audit-ignore` | `fail-on-audit: false` |
| cargo deny | `deny.toml`: `[advisories] ignore` with `reason`, `[bans] skip`, `[licenses] exceptions` | `fail-on-warnings: false`, `deny-fail-on-unused-ignores: false` |
| cargo machete | `[package.metadata.cargo-machete] ignored` | `fail-on-machete: false` |
| govulncheck | `vulncheck-ignore: GO-2026-0000` (the tool has no ignore file) | `fail-on-vulncheck: false` |
| pnpm audit (pnpm 11 or later) | `auditConfig.ignoreGhsas` in `pnpm-workspace.yaml` | `enable-audit: false` |
| knip, madge | `knip.json` `ignore*`, `.madgerc` | `enable-knip: false`, `enable-madge: false` |
| Lint and build warnings (Node, Astro) | the tool's disable directive or config, or `warnings-ignore` (regex on the warning line) | `fail-on-warnings: false` |
| Cargo manifest, config and build script warnings | `warnings-ignore` (regex) | `fail-on-warnings: false` |
| Lighthouse (opt-in) | assertions in `lighthouserc.*` | `enable-lighthouse: false` |
| osv-scanner | `osv-scanner.toml` next to the lockfile, `[[IgnoredVulns]]` with `id`, `reason`, `ignoreUntil` | `fail-on-cve: false` |
| gitleaks | `.gitleaksignore` fingerprint, after revoking a real secret | `fail-on-secret: false` |
| trufflehog | `trufflehog:ignore` on the line | `fail-on-secret: false` |
| OpenGrep | `nosemgrep: <rule-id>` on or above the line, `.semgrepignore` for a path, or `sast-exclude-rules` for a rule | `fail-on-sast: false` |
| zizmor | `.github/zizmor.yml` `rules.<id>.ignore` | `fail-on-actions: false` |
| Trivy | `.trivyignore` with `exp:`, passed as `trivyignores` | `trivy-exit-code: '0'` |

A scanner or audit that cannot run fails the job. Turning a gate off does not change that for gitleaks, trufflehog, osv-scanner, OpenGrep, govulncheck and cargo machete.

Without a `lighthouserc.*` (repository root or `working-directory`), Lighthouse requires 0.9 in accessibility, best practices and SEO, and asserts nothing on performance. A configuration of your own replaces this and needs its own `ci.assert` section.

OpenGrep runs the community rules of the `security` category only, plus the FerrLabs rules. osv-scanner skips `go.mod`, which govulncheck covers in `reusable-ci-go`.

Limits:

- Cargo's own warnings are read from the clippy step, so `check-clippy: false` leaves them unchecked.
- `CARGO_BUILD_WARNINGS` covers the workspace's own crates, not dependencies. A toolchain older than 1.97 fails the job while `fail-on-warnings` is on.
- Lint and build warnings of Node and Astro projects are read from the tool's output. A custom formatter is not detected.
- pnpm audit and Trivy only report from their severity threshold (`audit-level`, `trivy-severity`).
- Pin actions with a full version comment (`# v7.0.1`, not `# v7`): zizmor reports a short one once the major tag moves.
