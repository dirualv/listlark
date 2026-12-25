# Contributing

Ideas and problems are welcome in the [issues](https://github.com/dirualv/listlark/issues). For anything bigger than a small fix, open one before writing code. Security problems go [somewhere else](SECURITY.md).

## A change, from start to end

1. Start a branch from `main`: `feature/…` for something new, `fix/…` for something broken, `docs/…` for texts, `chore/…` for everything else. Lower case, with hyphens: `fix/empty-salary`.
2. Make one change per branch, with its tests.
3. Open a pull request. Label it `enhancement`, `bug` or `documentation`, so that it lands in the right part of the release notes.
4. It is merged when the tests have run on Windows and Linux, it is up to date with `main`, and every review comment is resolved. It becomes a single commit, and the branch is deleted. A test that fails is a warning in the summary of the run, not a reason to stop: read the warnings before merging.

Nobody pushes to `main` directly, the owner included. `main` always works.

## Commits and titles

Write them in English, as an order, saying what changes for whoever uses it: "Show the salary in the calendar", not "Update calendar.js". The title of the pull request becomes the commit in `main` and a line in the release notes.

## What to keep in mind

- **Privacy comes first.** Settings, keys and data live in the user's data folder, never in the repository. People, companies and addresses in tests and screenshots are invented.
- **Nothing to install.** The server uses only Python's standard library (`pypdf` and `anthropic` are optional), and the page is plain JavaScript with no build step.
- **Three systems, three languages.** It has to work on macOS, Windows and Linux, and text people read goes in `web/js/i18n` (in `site/texts.js` for the download page), in English, German and Spanish.

How to run it and its tests is in the [README](README.md#development).

## Versions

Versions are `MAJOR.MINOR.PATCH`, as in [Semantic Versioning](https://semver.org). While it starts with 0, new things raise the middle number and fixes raise the last one. It becomes 1.0.0 when it has been tried on real Windows and Linux computers and the format of the saved data is settled.

To publish one, first start the tests and the downloads by hand (Actions › Tests and Actions › Downloads, Run workflow), which try macOS too, and see that there are no warnings. Then:

1. In a pull request, change the number in `listlark/__init__.py`, `config.example.json` and `README.md`. A test checks that they agree.
2. Once merged, tag that commit of `main` as `vX.Y.Z`. GitHub makes the downloads, tries them, and leaves them in a draft of the release with the notes it generates. If one of them didn't work there is no draft: the warnings of the run say why.
3. Read the draft, and publish it. The buttons of the README then lead to its files. From then on neither the tag nor its files can change: a mistake is fixed in the next version.
