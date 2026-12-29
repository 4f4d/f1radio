# Contributing

Thanks for your interest in contributing to f1radio.

## Getting Started

```bash
git clone https://github.com/4f4d/f1radio.git
cd f1radio
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
```

## Running Tests

```bash
pytest
```

## Guidelines

- Keep API calls minimal — cache everything you can
- Rate limiting must never be weakened
- New features behind optional extras where possible
- Tests for any new functionality

## Reporting Issues

Use [GitHub Issues](https://github.com/4f4d/f1radio/issues). Include:
- Python version
- f1radio version (`f1radio.__version__`)
- What you expected vs what happened

## License

By contributing, you agree that your contributions will be licensed under Apache 2.0.

## Verify an installed wheel

Build a wheel with `python -m build` and check its metadata with `python -m twine check --strict dist/*`. Install the exact wheel in a fresh virtual environment with its dependencies. From the repository root, use that environment's Python to run the following commands, replacing the example version as needed.

```sh
python -I tools/check_install.py 2.0.0
python -I examples/offline_replay.py
python -I examples/offline_transcripts.py
python -I examples/offline_analysis.py
```

The first check compares the installed package, distribution metadata and command-line version, then checks a timeline cutoff, simultaneous clip IDs and the installed JSON schema. A wrong version must fail. The second prints the visible drivers before and after a rewind. The third checks a fictional caption search and repeated project cut. The fourth ranks opposite calls, reviews one and exports a conversation. All four use temporary files with fictional markers and work without a network connection or audio device.
