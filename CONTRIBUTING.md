# Contributing to gatekeep

Thanks for your interest in contributing. Bug reports, documentation fixes, new examples, tests and code changes are all welcome.

By participating in this project you agree to follow the [Code of Conduct](CODE_OF_CONDUCT.md).

## Ways to contribute

- Report bugs or suggest features by [opening an issue](https://github.com/Princesso/gatekeep/issues/new/choose).
- Improve the README, docstrings or examples.
- Add tests for behaviour that is not covered yet.
- Pick up an issue labelled [`good first issue`](https://github.com/Princesso/gatekeep/issues?q=is%3Aissue+is%3Aopen+label%3A%22good+first+issue%22).

If you want to work on an open issue, leave a short comment so others know it is taken.

## Local setup

gatekeep supports Python 3.9 and newer and has no runtime dependencies.

```bash
git clone https://github.com/<your-username>/gatekeep.git
cd gatekeep
python -m venv .venv
source .venv/bin/activate        # On Windows: .venv\Scripts\activate
pip install -e ".[dev]"
pip install ruff build
```

If you have not forked the repository yet, fork it on GitHub first and clone your fork.

## Running checks

```bash
# Run the test suite
python -m pytest

# Run the tests with coverage
python -m pytest --cov=gatekeep

# Lint
ruff check .

# Build the source distribution and wheel
python -m build
```

You can also try the examples:

```bash
python examples/demo.py
python examples/async_demo.py
python examples/mcp_server.py
```

Please make sure the tests and lint pass before opening a pull request. CI runs the same checks on Python 3.9 to 3.13.

## Branch and pull request workflow

1. Create a branch from the default branch with a descriptive name, for example `fix/approval-timeout` or `docs/cli-examples`.
2. Make your changes in small, focused commits.
3. Add or update tests when you change behaviour.
4. Update the documentation when you add or change a public feature.
5. Push your branch to your fork and open a pull request against the default branch of `Princesso/gatekeep`.
6. Fill in the pull request template and link any related issues.
7. Respond to review comments. It is fine to push follow-up commits to the same branch.

## Commit style

This project uses small commits with [Conventional Commits](https://www.conventionalcommits.org/) style messages, for example:

- `fix(approval): reject decisions for unknown request ids`
- `feat(cli): add --json flag to the stats command`
- `test(viewer): cover empty event logs`
- `docs: explain GATEKEEP_APPROVAL_TOKEN in the README`

Common types are `feat`, `fix`, `docs`, `test`, `style`, `refactor`, `chore` and `ci`.

## Style guidelines

- Keep the core package free of runtime dependencies. It uses only the Python standard library.
- Keep code compatible with Python 3.9.
- Follow the existing code style. `ruff check .` should report no issues.
- Do not use em dashes in documentation, comments or commit messages.

## Reporting security issues

Please do not open a public issue for security problems. See [SECURITY.md](SECURITY.md) for how to report them privately.

## License

By contributing, you agree that your contributions will be licensed under the [MIT License](LICENSE).
