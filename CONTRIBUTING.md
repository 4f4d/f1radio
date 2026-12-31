# Contributing to f1radio

You can reproduce bugs, improve examples and test replay or transcript changes with fictional data. No recording, provider account or speech model is needed for the checks below.

## Pick a starting point

Search [open issues](https://github.com/4f4d/f1radio/issues) for related work or browse [good first issues](https://github.com/4f4d/f1radio/labels/good%20first%20issue). For a bug, include a minimal command or Python snippet, the expected result, the actual result, your OS, `python --version` and `f1radio --version`. For a feature, show an example of the task you want to complete.

Use invented driver codes, timestamps and captions. Remove private paths, tokens and recording URLs from logs and screenshots. Keep recordings, real transcripts, caches and local indexes out of issues and pull requests. See the [media notice](NOTICE).

## Set up a checkout

Use Python 3.9 or later. If you plan to open a pull request from a fork, clone your fork instead.

```sh
git clone https://github.com/4f4d/f1radio.git
cd f1radio
python -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
```

In Windows PowerShell, replace the activation line with `.\.venv\Scripts\Activate.ps1`. The development extra includes pytest, API mocks and the terminal UI.

## Run a focused test

From the repository root, choose the test closest to your change.

| Area | Starting point | Command |
| --- | --- | --- |
| Session selection | [Meeting and session matching](f1radio/resolver.py) | `python -m pytest tests/test_resolver.py` |
| Clip filters | [ClipList](f1radio/models.py) | `python -m pytest tests/test_models.py tests/test_utils.py` |
| Caption import and export | [Subtitle parser and renderer](f1radio/subtitles.py) | `python -m pytest tests/test_subtitles.py` |

Add tests for new behavior. For a bug fix, reproduce the failure in a test and run it again after the fix. Use [shared fixtures](tests/conftest.py) or small in-memory examples. Use pytest's `tmp_path` for files and mock provider responses.

Minimize provider requests, reuse cached responses and preserve rate limits. Put optional dependencies in extras so the base install stays small.

Run `python -m pytest` for the full suite. [CI](.github/workflows/tests.yml) runs it on Ubuntu with Python 3.9 through 3.14. In your pull request, explain the change, link any related issue and list the commands you ran, their results and any checks you skipped.

## Verify an installed wheel

For packaging changes, start with a clean output directory. Build and check the distributions from the repository root.

```sh
python -m pip install build twine
python -m build
python -m twine check --strict dist/*
```

Activate a fresh virtual environment. Run `python -m pip install` followed by the exact path to the wheel in `dist/`. From the repository root, use that environment's Python for the checks below. For another release, replace `2.2.0` with the expected version from [the version file](f1radio/_version.py).

```sh
python -I tools/check_install.py 2.2.0
python -I examples/offline_replay.py
python -I examples/offline_transcripts.py
python -I examples/offline_analysis.py
```

The first check compares the installed package, metadata and CLI version. It verifies timeline cutoffs, simultaneous clip IDs, schemas and an empty ranked search. A wrong version must fail. The examples exercise rewinding, caption search, repeated cuts and review of a fictional exchange. All four checks use temporary files and run offline.

## Check the website examples

Run `python -m http.server 8000 --bind 127.0.0.1 --directory site` and open [the local site](http://127.0.0.1:8000/). Compare the search controls with the [offline demo](docs/demo.md). For “box”, literal search finds both instructions and ranked search drops “Do not box, stay out.”

To check caption timing, run the [Python example](docs/integration.md#how-do-i-caption-fuel-saving-calls-in-race-order) in fresh directories. Compare `fuel-cut/fuel.srt` with [the site download](site/assets/fuel.srt). Both should switch from BBB to AAA at 2.5 seconds. Keep generated libraries and output files out of commits.

## License

By contributing, you agree that your contributions will be licensed under the [Apache License 2.0](LICENSE).
