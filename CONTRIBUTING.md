# Contributing to Glean

Bug reports, translations, accessibility fixes and provider adapters are welcome in English or Chinese. Start with a small reproducible example. Please use invented text and synthetic audio. For sensitive findings, follow [SECURITY.md](SECURITY.md).

## Run a development copy

Use Git, Node.js 24, npm, Python 3.12 through uv, and FFmpeg with ffprobe. Run `./start` once from the repository root. It installs the locked dependencies, builds the web bundle and serves the full app at `http://127.0.0.1:8787`. Use a separate data directory while developing.

```sh
./start --data "$HOME/.glean-development"
```

In another terminal, run `cd web && npm run dev`. Vite serves the client at `http://127.0.0.1:5178` and proxies API calls to the local server. Use one origin consistently for a recording session. Restart the backend after Python changes.

## Before opening a pull request

From the repository root, run the same checks as [CI](.github/workflows/ci.yml).

```sh
(
  cd server
  uv sync --locked --python 3.12 --extra test
  uvx ruff@0.17.8 check --config pyproject.toml glean tests skills ../scripts/smoke.py
  uvx ruff@0.17.8 format --check --config pyproject.toml glean tests skills ../scripts/smoke.py
  uv run --locked --extra test python -m pytest -q --tb=short
  uv build --wheel
)
(
  cd web
  npm ci
  npm run check
  npm test
  npm run build
  npx prettier --config .prettierrc --check ../showcase ../scripts/build-showcase.mjs
)
```

Use `npm run format` in `web` to format client changes. Avoid hand-editing dependency locks. Keep generated files and private state out of commits.

## Browser and container checks

The [browser test](web/tests/browser.mjs) creates a temporary owner, checks the sample citation and exercises provider management with a fake key. Use an **empty disposable server** with no enabled services. In a fresh checkout without a `server/.env` file, run the following after the build above.

```sh
node scripts/build-showcase.mjs
(cd web && npx playwright install --only-shell chromium)
server/.venv/bin/python -m glean --data "$(mktemp -d)" --port 18787
```

From a second terminal at the repository root, run the browser test. Stop the test server afterwards.

```sh
cd web
npm run browser -- --disposable-origin http://127.0.0.1:18787
```

For the standalone viewer, use `python3 -m http.server 8080 --bind 127.0.0.1 --directory site-build`. The [sample publishing workflow](.github/workflows/pages.yml) is manual. It uploads only that build directory.

The browser tests use a generated WebM clip so they can run offline without a particular MP4 decoder. For real video playback, download the ten MP4 and WebVTT files from the [0.1.2 release](https://github.com/bearea/Glean/releases/tag/v0.1.2) to a separate directory. The desktop and phone versions of Daily Echo share one subtitle file per language. Use `node scripts/build-showcase.mjs --tours /path/to/tours`. Only the expected files matching [the published hashes](showcase/tours.sha256) are copied. Without the films, a fresh build supports the interactive recording and offers release download links in the player.

CI also builds the Docker image, runs [a separate smoke test](scripts/smoke.py) against an empty instance, restarts the server and validates a backup in a fresh volume. Use CI or a fresh Compose project for these checks. Never point installation tests at a personal library.

## Translation and design

- The app uses Chinese source messages as typed keys and [the English catalog](web/src/locales/en.ts) as the translation table. Add both at the same time. Preserve numbered placeholders, localize accessible names, and cover the loading, error and empty states.
- Respect the distinction between the browser language and model output. Never translate an original transcript in place. Test the English default, Simplified Chinese and a narrow phone viewport.
- Describe the data flow and cost implications of any new network feature. Preserve core capture, caption import and local search without credentials.
- For an architectural change, explain what behavior needs to change, how existing data is protected and how you tested it. See [Architecture](docs/architecture.md).

By contributing, you agree to license your contributions under the repository’s [Apache-2.0 license](LICENSE).
