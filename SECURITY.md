# Security Policy

## Supported versions

Only the latest release receives security fixes.

## Reporting a vulnerability

Please do not open a public issue. Report it privately through
[GitHub security advisories](https://github.com/svalsemey/hassio-harness/security/advisories/new),
with the steps to reproduce it and its impact.

## Scope

The reusable workflows and the scripts of this repository run in the
repositories of the integrations, and the template writes their managed files. A
flaw here reaches each of them: a workflow that grants its token too much, a
script that trusts what a repository or a pull request holds, a managed file that
weakens an integration.

A flaw in the code of an integration is reported in its own repository.
