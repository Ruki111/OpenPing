# Contributing to OpenPing

Thank you for helping. This guide shows how to propose a change.

By taking part, you agree to follow the [Code of Conduct](CODE_OF_CONDUCT.md).

## Report a bug or ask for a feature

- Search the [existing issues](https://github.com/Ruki111/OpenPing/issues) first.
- Open a new issue. For a bug, give the steps to reproduce it, what you
  expected, what happened, and your version or commit.
- For a large feature, open an issue first so we can agree on the design
  before you write code.
- Report security problems privately. See [SECURITY.md](SECURITY.md).

Never post access tokens, app secrets, or real customer phone numbers in an
issue or log.

## Set up

Follow [Local setup](README.md#local-setup) in the README.

## Make a change

1. Fork the repository and create a branch from `main`.
2. Keep the change small and on one topic.
3. Reuse existing helpers and patterns. Do not add unrelated refactors.
4. Add or update tests for behavior you change. API tests live in
   [`api/tests/`](api/tests/README.md).
5. Run the checks:

   ```bash
   pnpm --dir frontend lint
   pnpm --dir frontend build
   cd api && uv sync --frozen
   uv run python -m tests.<feature>.<test_module>
   ```

   Run the API tests for the feature you changed. Integration tests need
   isolated test databases. Never point them at production data.

6. Open a pull request against `main`. Describe what changed and why. Link
   the related issue.

## Commit messages

Use short, [Conventional Commits](https://www.conventionalcommits.org)
style titles, for example `fix(auth): revoke tokens on password change` or
`feat(sidebar): lock Enterprise-only pages`.

## Comments and code style

Write comments only for a non-obvious reason, in one or two lines. Do not
narrate what the code does. Match the style of the code around your change.

## License

By submitting a contribution, you agree that it is licensed under the
[Apache License 2.0](LICENSE), the same as the project.
