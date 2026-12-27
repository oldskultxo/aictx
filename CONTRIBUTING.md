# Contributing to AICTX

Use Python 3.11 or newer, Git and a POSIX shell. Run `make test` to create the development environment and run the test suite. Use `make impacted BASE=origin/main` for focused checks. Run `make ci` before submitting a pull request. CI also checks integration drift and installs a wheel into a separate environment.

Keep runtime dependencies in the standard library. Include regression tests and update the relevant guide. Use temporary Git worktrees and synthetic data for tests. Never commit private databases, credentials or session transcripts.

Edit `integrations/templates/agent-guidance.md` and regenerate with `python scripts/generate-agent-integrations.py`. Stage regenerated files before the integration check. When changing the version, update pyproject.toml and src/aictx/_version.py together and regenerate the manifests.

Report security issues through [the security policy](SECURITY.md).

After editing the public guides or agent guidance, run `python scripts/generate-agent-docs.py`. CI checks all three plain-text files and runs the collision example from the README in a disposable repository.
