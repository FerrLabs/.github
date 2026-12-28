# Skip a check that already passed on the same tree

`.github/actions/plan-checks` runs first in a CI workflow and tells the other jobs which of them already passed on exactly the same repository content. The main case is a merge: the pull request tested the tree that lands on `main`, so `main` does not test it again.

## Caller

```yaml
jobs:
  plan:
    name: Plan
    runs-on: ferrlabs-k8s-light
    timeout-minutes: 10
    permissions:
      contents: read
      actions: read
      id-token: write
    outputs:
      skip: ${{ steps.plan.outputs.skip }}
    steps:
      - id: plan
        uses: FerrLabs/.github/.github/actions/plan-checks@<sha> # main
        with:
          s3-key: ${{ secrets.SCCACHE_S3_KEY }}
          s3-secret: ${{ secrets.SCCACHE_S3_SECRET }}
          checks: |
            {
              "check-format": { "name": "Check formatting" },
              "check-api": {
                "name": "Check API",
                "daily": true,
                "remotes": ["https://static.rust-lang.org/dist/channel-rust-stable.toml.sha256"],
                "artifacts": ["sonar-coverage-api"]
              }
            }

  check-api:
    name: Check API
    needs: plan
    if: ${{ !cancelled() && !contains(fromJSON(needs.plan.outputs.skip || '[]'), 'check-api') }}
    uses: FerrLabs/.github/.github/workflows/reusable-ci-rust.yml@<sha> # main
    with:
      working-directory: api

  all-passed:
    name: All passed
    if: always()
    needs: [plan, check-format, check-api]
    uses: FerrLabs/.github/.github/workflows/reusable-all-passed.yml@<sha> # main
    with:
      needs: ${{ toJSON(needs) }}
      allow-skipped: ${{ join(fromJSON(needs.plan.outputs.skip || '[]'), ' ') }}
```

| Field | Meaning |
|---|---|
| `name` | The job's `name:`, without the matrix part in parentheses. All the jobs of a matrix or a reusable workflow must have passed. Only jobs inside a reusable workflow may have been skipped. |
| `daily` | The verdict depends on a database that changes daily (cargo audit, cargo deny, pnpm audit). A pass counts until midnight UTC. |
| `remotes` | URLs whose content is part of the key, for a toolchain that floats. |
| `artifacts` | Artifacts a later job needs. They are republished under the name given in `carry-as`, and the check runs if they have expired. |

Any other field makes the check run, with a warning. The key always covers the whole repository: there is no way to declare a subset.

Rules the caller has to follow:

- Every id listed in `checks` is in the `needs` of All passed, and not in its `must-run`: a skipped check would fail there.
- `!cancelled()` in the `if:` of a check, so a broken plan runs everything.
- A job that needs a skippable check (SonarQube, a release guard) has a status function such as `!cancelled()` in its `if:`. GitHub skips it with the check otherwise.
- `Plan` is the only job of the workflow with `id-token: write` that runs on pull requests, and it runs no code from the repository.

Release commits (`chore(release):`) and manual runs are never skipped and never recorded. "Re-run all jobs" on the run that recorded the pass executes everything again.

The action needs Python 3.9 and stops after 180 seconds. An older Python or a timeout skips nothing.

## What not to list

Do not list a job that has an effect (release, publishing, deployment) or whose verdict depends on something other than the tree:

- the author, any `github.event.*` field, the event name, the branch or the base ref
- an organization variable (`vars`) or a secret that changes the result, and not only gives access to something
- the git history (secret scans, SonarQube), a changed-path filter, a dynamic matrix
- an explicit checkout `ref:` or another repository
- outputs or artifacts of another job
- the network, unless `remotes` or `daily` covers it (`osv-scanner`)

The plan reads the job in the calling workflow and runs the check, with a warning, when it finds one of these contexts, a `ref:`, `repository:` or `fetch-depth:` input, `git log` or `git fetch`, a downloaded artifact, a known path filter, a YAML alias, merge key or inline job, or a container image without a digest. The job's own `if:`, `needs:` and `concurrency:` do not count, since they decide whether it runs and not what it finds.

**A job the guard accepts is not thereby safe to list.** The guard catches common mistakes in the calling workflow only. The workflows, actions and scripts the job calls must be audited by hand against the list above. A reusable CI workflow called with `enable-sonar: true` is accepted and must not be listed.

## Observe first

Add the `plan` job and leave the `if:` of the checks and `allow-skipped` as they are. Do not add `plan` to the `needs` of All passed yet, so that it cannot block a merge. Leave `artifacts` out: the action would upload the old copies next to the ones the checks produce, and a later job could read either. Everything still runs, and the job summary of `Plan` lists the checks that had "already passed" with a link to the run that proves it. Compare it with the real results: a check listed there that fails has a verdict that depends on more than the tree, or is flaky. Use `skip` once none is left.

## What the key covers

Changing any of these gives another key, so the check runs:

- the git tree id of the whole repository: every file, file mode, symlink, submodule commit, LFS pointer, lockfile and workflow. The tree is compared, never the commit: a squash commit on `main` and the merge commit a pull request tested have the same tree.
- the runner image: packages, tool cache and `*_VERSION` variables, read in the plan job, which must use the same image as the checks.
- the content of `remotes`, and the UTC day for `daily` checks.
- the repository and the job id.

Nothing is skipped when a `uses:` anywhere in `.github` is not pinned to a commit, or a `docker://` image to a digest. A `uses:` with its reference on the next line counts as not pinned. Local references count as pinned only under `./.github/`. `uses:` inside third-party actions, and inside workflows called from other repositories, is not inspected, and neither is the base image of a Dockerfile.

Every pass expires after 7 days whatever the key says. That bounds what the key cannot see: secrets, organization variables, test databases, packages and tools installed by a job without a pinned version.

## Who can write a pass

The plan records, for each check that is about to run, an OIDC token issued by GitHub whose audience is the key. It says which commit, workflow and run asked. The record is stored next to the build cache, which CI jobs can write, so nothing in it is trusted. Before a skip, the plan verifies that:

1. GitHub signed the token, for this key, repository, workflow file and a push or pull request event, less than 7 days ago.
2. the commit in the token, fetched from GitHub, produces the same key. A pull request that edited anything, workflows included, gets another key.
3. GitHub reports that the run is complete and was not cancelled, and that the check succeeded in it. Failures, cancellations and unfinished runs are never passes. A name shared by several jobs, or cut by the runner at 100 characters, is refused.

```mermaid
flowchart LR
  plan[Plan] -->|token for the key| bucket[(cache bucket, untrusted)]
  bucket --> verify{signed by GitHub?<br/>commit gives the same key?<br/>check succeeded in that complete run?}
  verify -->|yes| skip[skip the check]
  verify -->|no, or any error| run[run the check]
```

Someone who can write to the bucket can delete records, which only makes checks run.

What this does not protect against:

- a poisoned build cache. The shared sccache already reaches every branch. A cache scoped to a pull request (actions/cache) did not reach `main` before, because `main` ran the check again without it. A pass earned with such a cache is now reused.
- a flaky check. One lucky pass in the pull request is no longer retried on `main`.
- a compromised runner host.
- a job of the same run that uploads an artifact under the name of a skipped check's artifact. It can change the coverage that is carried over, not a verdict.

## Tests

`python3 -B -m unittest discover -s scripts/skip-unchanged`
