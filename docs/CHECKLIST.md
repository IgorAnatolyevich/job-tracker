# Done means

A change is done when every point below holds. Most are checked by CI; the rest are what
review is for. A review goes through this list instead of reading for whatever catches the
eye, and anything new it finds becomes a point here, or better, a test.

## Checked by CI

- [ ] `uv run pytest`: every test passes, on Linux and Windows.
- [ ] `uv run ruff check .` and `uv run ruff format --check .`: no findings. This includes
      the size limits: at most 5 parameters, 12 branches, 50 statements and 6 returns per
      function, complexity 10. Only MCP tools may take more parameters: theirs are the
      fields the model sees.
- [ ] `uv run mypy`: no findings (strict).
- [ ] ESLint over `web/static/js`: no findings.
- [ ] Prettier over the page (`js`, `css`, `html`): formatted.
- [ ] `tests/test_architecture.py`:
  - imports only go down: interfaces → services → storage → domain;
  - only the domain decides what is allowed (raises `NotAllowedError` and its kind);
  - every domain module has its own test module;
  - every top-level module has layer rules;
  - every module and class has a docstring;
  - no function is longer than 40 lines (the demo's data excepted);
  - no class has more than 20 public methods;
  - no private name (`_name`) is imported from another module.
- [ ] Every public service method returns local time (`@localized`, checked by a test).
- [ ] `tests/test_docs.py`: the reference names every tool, option, setting and module, and
      quotes the numbers the code uses.
- [ ] Tool descriptions quote limits from their definitions and contain no code.

## Checked by review

Layers:
- [ ] A rule (what is allowed, what a change sets, what counts as quiet) is a function in
      `domain/` with a test in `tests/domain/`; a service only loads, asks and stores.
- [ ] A service checks only the arguments of its own API (ranges, limits, a missing
      timezone) with `InvalidInputError`.
- [ ] Storage stores and finds; it decides no values (keys, sources, defaults).
- [ ] An interface turns arguments into a service call and the result into its format;
      the dashboard script draws what the server sends and keeps no rules of its own
      (which statuses, in what order, how quiet is too quiet).

Code:
- [ ] A value used in more than one place is defined once, where it belongs: data limits
      in `domain/limits.py`, API limits in `services/limits.py`, status groups in
      `domain/statuses.py`.
- [ ] A docstring says what the thing is for, not only that it exists; names say what a
      thing is (no one-letter names outside short lambdas, loops and x/y geometry).
- [ ] A long function is split by meaning, not just to get under the limit.
- [ ] Data that travels together through the layers is one model (`NewApplication`,
      `NewInterview`, `InterviewChanges`), validated once where it is made, not a list of
      loose arguments passed down and checked again.
- [ ] A class has one job: a repository is one table, a service one area, a tool group the
      tools of that area.
- [ ] A bulk edit (rename, search and replace) is read back before it is committed.

Docs and release:
- [ ] `docs/HOW-IT-WORKS.md` says what each module and rule is for, not only that it exists.
- [ ] The README describes what the user sees; a changed tool or option is in it.
- [ ] A release bumps the version, has notes, and is verified from PyPI after publishing.
