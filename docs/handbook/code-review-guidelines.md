# Code Review Guidelines

Code review is how we share knowledge and catch defects early. Every change to a
production repository needs at least one approval from a code owner.

## Authors

- Keep pull requests small: aim for under 400 changed lines. Large refactors should be
  split into a series of PRs behind a feature flag.
- Write a description that explains *why*, not just *what*. Link the issue or ticket.
- Include tests for new behaviour. Bug fixes need a regression test.
- Run `nw lint` and `nw test` locally before requesting review.

## Reviewers

- Respond within one business day. If you can't, reassign the review.
- Prefix optional comments with `nit:` so authors know what blocks merging.
- Approve when the change is an improvement, even if it is not perfect.
- Review for correctness, security and readability first; style is the linter's job.

## Security-sensitive changes

Changes touching authentication, authorisation, cryptography, secrets handling or
payment flows require an additional review from the `@northwind-labs/security`
team. Never commit secrets, API keys or credentials; the pre-commit hook runs
secret scanning and CI will block the merge if a secret is detected.

## Merging

Use **squash merge** so `main` has one commit per PR. The author merges after
approval and green CI. Deployments to production happen automatically from `main`
through the release pipeline.
