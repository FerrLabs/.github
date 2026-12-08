# SonarQube pull request gate

sonar.ferrlabs.com runs SonarQube Community Build, which has no pull request analysis. On `pull_request`, `reusable-sonarqube-scan.yml` therefore starts a throwaway SonarQube on the runner, at the same version as sonar.ferrlabs.com, and compares two analyses made on it. Nothing is written to sonar.ferrlabs.com and no token is needed.

```mermaid
flowchart LR
  V[version of sonar.ferrlabs.com] --> S[throwaway SonarQube on the runner]
  S --> B[scan HEAD^1, the base] --> K[record issue keys]
  K --> H[scan the merge commit] --> G{gate}
  G -->|new issue, coverage or duplication| F[job fails]
  G -->|otherwise| P[job passes]
```

## What fails the job

| Condition | Threshold | Measured on |
|---|---|---|
| Issues that the base analysis does not have | 0 | the whole project |
| Coverage | at least 80% | lines added or changed by the pull request |
| Duplication | at most 3% | lines added or changed by the pull request |

- As in the `Sonar way` gate, coverage and duplication are ignored below 20 new lines.
- Coverage is enforced only when the caller passes `coverage-artifact` or `coverage-artifact-pattern`.
- New security hotspots are warnings: they can only be reviewed on sonar.ferrlabs.com after the merge.
- Existing debt does not fail anything.

The job summary lists the issues and uncovered lines, and issues are annotated on the diff.

## Differences with the analysis on `main`

- The built-in `Sonar way` quality profiles are used. Profiles, settings or issue statuses changed on sonar.ferrlabs.com are not copied.
- The SAST and secret import (`sast: true`) does not run on pull requests.
- Duplication against code outside the pull request is detected, but the percentage is computed by the gate, so it can differ slightly from SonarQube's.

SonarQube only looks for secrets and IaC problems in files under a hidden directory. This repository is named `.github`, so its self-test proves that the server starts and an analysis round-trips, not that rules fire.

## False positives

Exclude the rule for the file in the repository's `sonar-project.properties`, so the decision is reviewed with the code:

```properties
sonar.issue.ignore.multicriteria=e1
sonar.issue.ignore.multicriteria.e1.ruleKey=typescript:S1313
sonar.issue.ignore.multicriteria.e1.resourceKey=src/net/fixtures.ts
```

## Making it block a merge

The job fails, but it blocks a merge only if it is part of the required check: the caller job (`sonarqube`, or the `reusable-ci-*` job with `enable-sonar: true`) must be in the `needs:` of [All passed](all-passed.md). A job in a separate `sonarqube.yml` workflow cannot be listed there; move it into the CI workflow or require its context in the ruleset.

## Turning it off

Set the Actions variable `SONAR_PR_GATE` to `off`, on one repository or on the organization. It applies to the next run, without a pin bump.

## Runner

The job needs about 3 GB of memory on top of the scanner (and of clippy for Rust), downloads the SonarQube distribution on each run and scans twice.
