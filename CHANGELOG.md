# Changelog

## 0.1.0

First public release of Glean, a single-owner voice notebook for the web.

- Record and replay audio, import matching SRT or WebVTT captions, search for phrases and open cited versions. A fictional 21-second recording is included.
- Import text, Markdown, HTML, DOCX and illustrated archives. Keep the original alongside excerpts and generated notes.
- Configure text, vision, file transcription, live speech and optional voice enrollment independently. Start with all five off.
- Switch between English and Simplified Chinese. Select the language for newly generated reports separately.
- Read existing daily Echo reports and query source evidence with the scoped CLI. Authorize imports separately.
- Install from source or with Docker Compose. The test suite covers first setup, local search, browser playback, restarts and backup restoration.

### Before installing

Use a fresh data directory. Automatic migration from unpublished builds is unsupported. This version ships a browser client. Timed search requires captions or segment timestamps. Live transcription and voiceprint matching use different Doubao workflows. Daily reports use Asia/Shanghai.

See the [quick start](README.md#quick-start), [provider guide](docs/providers.md) and [operations guide](docs/operations.md).
