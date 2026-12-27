# Contributing

## Commits

[Conventional Commits 1.0.0](https://www.conventionalcommits.org/en/v1.0.0/): `type(scope)!: description`, with `feat`, `fix`, `docs`, `style`, `refactor`, `perf`, `test`, `build`, `ci`, `chore` or `revert`. One concern per commit.

## Branches

Git-flow: work on `<kind>/<code>[-slug]`, with the kinds `feature`, `bugfix`, `hotfix`, `release`, `chore`, `docs`, `refactor`, `test`, `ci` and `perf`. Never commit on `main`.

## Releases

A release tags a version and deploys nothing. Publishing is the `Publish` workflow, started by hand on a released version.
