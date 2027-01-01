# Working on DeltaTrack

DeltaTrack compares versions of legislation. Preserve the source text and
structure so readers can verify changes in context.

## Contributing

Follow [CONTRIBUTING.md](CONTRIBUTING.md) for setup, issue ownership and review.
Claim a task before starting work. Keep its assignment and board status current.
Branch from `develop` and target `develop` with a focused pull request.
Leave merges and release decisions to maintainers.

Run `uv sync` in your checkout. Choose local checks that exercise the change
and report what you verified and any limitations. CI runs the required checks.
For changes to diff output, inspect a representative real bill. See
[TESTING.md](TESTING.md) for commands, fixtures and validation methods.

## Project constraints

- Read the [bill structure guide](docs/bill-structure.md) before changing
  parsing or matching. Keep comparisons deterministic and preserve source
  identity. Check the [architecture](docs/architecture.md) and relevant
  [decisions](docs/decisions/) before changing a contract or method.
- Use committed fixtures for required tests. Preserve independent validation,
  frozen research inputs and holdout restrictions.
- Keep user-provided bill content on the user's machine. Flag changes to the
  public service or deployment with the `security` label. Report vulnerabilities
  privately through [SECURITY.md](SECURITY.md).
- Keep required checks running on merge groups. See the
  [release guide](docs/release.md) for deployment boundaries.
