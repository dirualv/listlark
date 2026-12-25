# Working on Listlark with an AI agent

Listlark is a job-search organizer that runs on the user's own computer: a Python server (`listlark/`) and a page in plain JavaScript (`web/`). `packaging/` makes the programs that people download, and `site/` is the page where they do. Read [CONTRIBUTING.md](CONTRIBUTING.md) first: branches, titles and versions work the same for everybody.

## Commands

```bash
python3 -m unittest discover -s tests -t .                   # the server's tests
node --test tests/js/                                        # the page's tests
python3 -m listlark --data-dir ~/listlark-test --port 8766   # try it, away from the user's data
```

## Rules

- Never commit on `main`. One branch per change, and one checkout per session (`git worktree`), so that two sessions never edit the same files.
- Never read, print or copy the user's real data folder, and never use the default port (8765): their own Listlark is there.
- Never run `python tests/trial.py` or `python packaging/try_it.py` with `--with-the-system` outside GitHub Actions: they install and remove the real service.
- No new packages and no build step.
- Public web pages are downloaded through `listlark/http.py`. Text from postings, mails and AI answers is untrusted.
- The server listens on 127.0.0.1 only, and every request passes the checks in `listlark/server/security.py`.
- Markup goes through the `html` template of `web/js/html.js`. No `innerHTML` anywhere else.
- Text people read goes in `web/js/i18n`, with the same keys in the three languages; that of the download page, in `site/texts.js`, and its English also in `site/index.html`.
- Some saved data has keys in Spanish (`empresa`, `puesto`, `estado`). That is the stored format: leave it.
- `.gitignore` lets files in by name. A new kind of file has to be added there, and to its tests, on purpose.
- Commits carry no co-author or "generated with" lines.
- Pushing, merging and publishing need the owner's go-ahead.
