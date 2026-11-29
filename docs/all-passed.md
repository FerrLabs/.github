# All passed: one required check per repository

`reusable-all-passed.yml` turns the results of a workflow's jobs into one check, so a branch ruleset requires that check instead of listing every job by name. Renaming, adding or removing a job then changes the caller's `needs:` list, not the ruleset.

## Caller

Add this job to the workflow that already runs the repository's CI jobs:

```yaml
  all-passed:
    name: All passed
    if: always()
    needs: [lint, test, build, docs]
    uses: FerrLabs/.github/.github/workflows/reusable-all-passed.yml@<sha> # main
    with:
      needs: ${{ toJSON(needs) }}
      allow-skipped: docs
      must-run: test build
```

Require this context in the ruleset, from the GitHub Actions app:

```json
{ "context": "All passed / All passed", "integration_id": 15368 }
```

## Rules

| Result of a needed job | Verdict |
|---|---|
| `success` | pass |
| `skipped`, job listed in `allow-skipped` | pass |
| `skipped`, job not listed | fail |
| `failure`, `cancelled`, `timed_out`, anything else | fail |

The check also fails when:

- `needs` is empty, `{}`, malformed, or not a needs context. A job with no needs never passes by default.
- a job id in `allow-skipped` or `must-run` is not in `needs` (a typo or a job that was removed).
- a job id is in both lists.

A skip fails unless it is declared because GitHub reports a skipped job as passing everywhere else: in the UI, the checks API and branch protection. A job that silently stops running (an `if:` that no longer matches, a path filter, a runner gate) would otherwise keep the branch green while testing nothing, which is the failure of FerrLabs/.github#202. Declaring each legitimate skip keeps that decision in review.

`must-run` adds a presence check on top: a job listed there has to be in `needs` and succeed, so dropping it from `needs` fails instead of quietly shrinking the gate. List the jobs that are the point of CI (build, test).

The inputs take job ids, separated by spaces, commas or newlines. A matrix job or a job that calls a reusable workflow has one aggregated result under its job id.

The job summary and the log show a table of job, result and verdict, and the error names the failing jobs.

## Pitfalls

1. **`if: always()` on the caller job.** Without it the job is skipped as soon as a needed job fails or is skipped, and a skipped required check counts as passed. Do not use `!cancelled()` or `success()`: when a run is cancelled the job would be skipped, and the required check would pass. Do not add any other condition to this job.
2. **Triggers.** The hosting workflow must run on every `pull_request` (no `paths`, `paths-ignore` or `branches` filter, no workflow level condition) and on `push` to `main`. If it does not run, the required check stays pending and the PR is blocked; if a job inside it is gated, declare that job in `allow-skipped`. Add `merge_group` when a merge queue is enabled on the repository (none is today).
3. **`needs` only sees the same workflow.** A job in another workflow file cannot be listed. Either move its caller job into the hosting workflow (only when the triggers match: a `pull_request_target` workflow such as the PR title check cannot be merged into a `pull_request` one) or keep its context as a second required check.
4. **Check name.** A job that calls a reusable workflow reports `<caller job name> / <called job name>`. The called job is named `All passed`, and the caller job must be named `All passed` too, which gives the context `All passed / All passed` in every repository. Another caller name gives another context and the ruleset will wait for a check that never comes.
5. **App pin.** Require the context with `integration_id: 15368` (GitHub Actions), so a status posted by another app or a token with the same name cannot satisfy it.

## Migrating a repository

1. Pick the workflow that hosts the CI jobs and check its triggers (pitfall 2).
2. Add the `all-passed` job with every CI job id in `needs`. Find the jobs that can be skipped (`if:` conditions, change detection, event gates) and list them in `allow-skipped`; list build and test in `must-run`.
3. For each context the ruleset requires today, check it is covered: by a job in `needs`, or by a second required context from another workflow (pitfall 3).
4. Open the PR and confirm `All passed / All passed` runs and passes, then push a commit that breaks one job and confirm it fails. Merge.
5. Back up the ruleset (`scripts/rulesets/apply.sh` saves one on every write), then replace its list with `All passed / All passed` (integration 15368) plus any second context kept in step 3.
6. Open a test PR and confirm it can only merge once `All passed` is green.

Rollback: restore the ruleset from its backup (`scripts/rulesets/apply.sh --rollback backup/<file> --apply`). The `all-passed` job can stay in place; it gates nothing until it is required.

## Tests

`scripts/all-passed/test.sh` runs the verdict script extracted from the workflow against each case above (all success, allowed and disallowed skip, failure, cancelled, timed out, unknown result, empty, malformed and partial input, list mismatches). The `All passed self-test` workflow runs it on every change to these files and calls the reusable workflow for real on a passing job and a skipped one.
