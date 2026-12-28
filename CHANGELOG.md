# Changelog

## 0.1.2

- Keep Daily Echo visible on desktop and mobile before provider setup and after a text key is removed. Existing reviews, citations and follow-ups stay readable when generation is paused.
- Set up text generation directly from Echo. Review yesterday once with confirmation. Scheduling and cross-day follow-ups remain opt-in.
- Refresh a day’s card when a background review finishes. Show the linked review once in the interface and describe the two-week follow-up window accurately.
- Watch [search and replay](https://bearea.github.io/Glean/?tour=recording&lang=en) and [Daily Echo](https://bearea.github.io/Glean/?tour=echo&lang=en) in English or Simplified Chinese. Both films use fictional material and synthetic English audio.
- Watch the [portrait walkthrough](https://bearea.github.io/Glean/?tour=echo&lang=en&view=phone) on a phone. Switch between phone and desktop views or change languages without losing your place.

Back up your library before upgrading. Existing schedules and provider preferences are preserved.

## 0.1.1

- Choose the library time zone during first setup. Glean suggests the browser’s zone. Daily Echo, chat, date filters and backdated imports use the same calendar across devices.
- Keep local day boundaries across daylight saving changes. Preserve the original instant when editing a time that occurs twice.
- Respect the selected output language in Echo fallback messages and on explicit regeneration. Existing transcripts and past report text keep their original language.
- Show the stored time zone in Settings. The bundled CLI reads it from the server when resolving yesterday.

Back up before upgrading. Existing 0.1.0 libraries keep `Asia/Shanghai`. No changes to the owner account or model configuration are needed.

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
