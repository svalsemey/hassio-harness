# hassio-harness

Shared harness of my Home Assistant integrations. One repository holds what they
have in common, in three layers:

| Layer | Files | How a change reaches the integrations |
| --- | --- | --- |
| Reusable workflows | `.github/workflows` | Copier update, which moves their pinned commit |
| Copier template | `copier.yml`, `template` | Copier update, proposed by Renovate |
| Renovate preset | `default.json` | At the next Renovate run |

A release of the harness is a `vX.Y.Z` tag. Renovate then opens one pull request
per integration, with the managed files and the commit of the workflows.

## Workflows

| Workflow | Content |
| --- | --- |
| Validate | hassfest, HACS, JSON files, mypy and pytest with coverage on the latest stable and on the minimum Home Assistant versions |
| Preview | mypy and pytest on the development version of Home Assistant |
| Security | Audit of the runtime dependencies, Bandit, zizmor, CodeQL |
| Requirements | Installation and import in the official stable and beta images, on amd64 and arm64 |
| Release | Run by hand: check of the workflows of the commit and of the versions, HACS archive added to the draft release, then publication |

### Tests

Validate runs the tests twice, on every change and every day:

| Check | Home Assistant version |
| --- | --- |
| `Tests (stable)` | Latest production release, found at each run |
| `Tests (minimum)` | `homeassistant` of `hacs.json`, or 2026.11.0 when it is older |

2026.11.0 is the first release of `pytest-homeassistant`. Both environments hold
the packages at the versions Home Assistant pins, whatever `requirements_test.txt`
says: leave `pytest-homeassistant` and those packages unpinned there.

Each content is tested once. A pull request runs every test, and the ruleset only
lets it be merged when it is up to date with the default branch: the merge gives
the very files that were tested, and the run it starts takes their result over
in a few seconds. The tests run in full when the content differs, when its result
is over a day old, and in every nightly or manual run.

A suite that takes long is split in `validate.yml`: the tests the coverage needs,
and the long ones, which then run at the same time on runners of their own. A
ruleset named after the integration requires their checks, such as
`Validate / Long tests (stable)`.

```yaml
    with:
      domain: my_domain
      pytest-args: --cov --cov-report=term-missing -m 'not long'
      long-tests-args: -m long
```

No workflow names a Python version: each environment runs on the one of its
version of Home Assistant, read from the `.python-version` file of its sources.

An integration that depends on cameras lists `PyTurboJPEG` in that file. Validate
and Preview then also install the JPEG library of the system it loads.

The snapshots describe the stable version, and are not compared on the minimum
one. A new Home Assistant release can thus fail `Tests (stable)` without any
change in the integration: fix the code, or update the snapshots after review.

### Preview

Preview runs the tests every Thursday, and on demand, on the development version
of Home Assistant. It never runs on a pull request, so it cannot block one. The
snapshots are not compared: a failure points to a change that breaks a test or
the typing. Such a change can still be reverted before the release: look at it
first, then adapt the integration.

It runs unreleased code, with a read-only token, no secret and no shared cache.

#### Release

A release starts as a draft, as nothing can be added to an immutable release once
it is published:

1. Draft a release whose tag is `v` followed by the `version` of `manifest.json`,
   write its notes, and save it as a draft.
2. Run Release from the Actions tab, on the default branch.

The workflow builds the archive, adds it to the draft, then publishes it, which
creates the tag on the commit of the archive. It publishes nothing when the draft
is missing, when the tag already exists, or when a workflow that the commit
started has not passed. The latest run counts, the nightly ones included: run a
workflow again once its failure is solved. A version with a suffix, such as
`1.2.3-beta.1`, is published as a pre-release. A warning tells when the published
release is not immutable.

## Security

The audit resolves the requirements of `manifest.json` with their transitive
dependencies, under the constraints of the minimum and of the latest stable Home
Assistant versions, then queries [OSV](https://osv.dev). It checks the highest
versions and the lowest ones the manifest accepts, since Home Assistant keeps an
installed package that satisfies the manifest.

- *to fix* fails the job: raise the lower bound in `manifest.json`, and its
  `version`, as the fix only reaches the users with a release.
- *pinned by Home Assistant* is only reported: the integration cannot change it.

A vulnerability assessed as harmless is ignored in `security.yml`:

```yaml
    with:
      domain: my_domain
      ignored-vulnerabilities: PYSEC-2026-0001 CVE-2026-0002
```

A Bandit finding assessed as harmless takes a `# nosec B104` comment, followed by
its reason. A CodeQL alert takes a comment alone on the line before it, after the
ones that give the reason:

```python
    # The devices impose the size of this key.
    # codeql[py/weak-crypto-key]
    return generate_private_key(65537, bits)
```

GitHub does not read this comment by itself: Security leaves the alert out of the
results it sends, and tells it in a notice of the run. This holds for Python only.

Test dependencies are not audited, as they never reach a user; Renovate still
proposes their security fixes.

Settings to check once in each repository, this one included:

- Advanced Security: secret scanning and push protection enabled, private
  vulnerability reporting enabled, as `SECURITY.md` sends the reports there,
  Dependabot alerts enabled for Renovate, and the CodeQL default setup disabled,
  as it conflicts with this workflow.
- General: release immutability enabled, so that a published release keeps its tag
  and its files.
- Actions, General, Approval for running fork pull request workflows from
  contributors: approval required for all external contributors. By default, GitHub
  only asks for it before the first contribution of each of them.

The last one is also set with the GitHub CLI, as an administrator of the
repository:

```shell
gh api --method PUT repos/svalsemey/my-integration/actions/permissions/fork-pr-contributor-approval \
  -f approval_policy=all_external_contributors
```

A pull request from a fork brings the tests and the workflows that judge it. Read
its changes before approving their run. Security then warns when it touches them:
the other checks prove nothing until these changes are read.

## New integration

```shell
uvx copier copy https://github.com/svalsemey/hassio-harness.git my-integration
```

The starter integration polls a device over HTTP, and comes with its tests. Keep
the full address: Renovate does not follow the `gh:` shortcut of Copier.

Once the repository is on GitHub, check its [security settings](#security) and
import its [branch rules](#branch-rules).

## Existing integration

From a clean clone:

```shell
uvx copier copy --overwrite --data skeleton=false https://github.com/svalsemey/hassio-harness.git .
git diff
```

The first copy replaces the managed files: the workflows, `renovate.json`,
`pyproject.toml`, `CONTRIBUTING.md` and `FUNDING.yml`. Restore the additions
specific to the integration (extra jobs, mypy overrides, coverage threshold)
before committing: the later updates keep them. The files owned by the
integration are left alone.

`CONTRIBUTING.md` ends with a section for what only concerns the integration.
Write nothing specific above it, so that the updates of the shared part never
conflict with it.

The checks take new names, such as `Validate / hassfest`: replace the branch rules
that require the former ones with those below.

## Branch rules

`rulesets` holds the rules of the default branch, to import once in each
repository:

| File | Repository | Rules |
| --- | --- | --- |
| `rulesets/default.json` | Each of them | No deletion, no force push |
| `rulesets/integration.json` | An integration | Pull request, checks, CodeQL |
| `rulesets/harness.json` | This repository | Pull request, checks, CodeQL |

The last two require a pull request merged by squash, the checks that run on
every pull request, a branch up to date with the default one, and no CodeQL alert
of high severity or above. Two pull requests that pass apart can break each other:
once the first is merged, the second is updated and tested again before its own
merge. The checks of
Requirements and Preview are left out, as they do not run on every pull request:
a required check that does not run blocks the merge.

Import a file under Settings, Rules, Rulesets, New ruleset, Import a ruleset, or
with the GitHub CLI, from a clone of this repository and as an administrator of
the target one:

```shell
for rules in default integration; do
  gh api --method POST repos/svalsemey/my-integration/rulesets --input "rulesets/${rules}.json"
done
```

A test keeps the required checks in line with the jobs of the workflows. When a
release of the harness renames a check, delete the rule that requires it in each
repository, then import its file again.

## Development

```shell
uv venv .venv --python "$(curl -sS https://raw.githubusercontent.com/home-assistant/core/master/.python-version)"
VIRTUAL_ENV=.venv uv pip install -r requirements_test.txt
.venv/bin/mypy
.venv/bin/pytest
```

The tests of the workflows need `bash` and `jq`. The CI also scans the scripts with Bandit, the workflows with zizmor, and both
with CodeQL.

`requirements_security.txt` is compiled from `requirements_security.in`, with the
command written in its header.
