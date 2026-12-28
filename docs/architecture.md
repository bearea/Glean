# From a recording to a cited passage

[Home](../README.md) · [Provider boundaries](providers.md) · [Contributing](../CONTRIBUTING.md)

Glean is a single-owner web application. One Python process serves the compiled React client, authenticated HTTP routes, WebSockets and background work. The default runtime needs SQLite, a private directory and FFmpeg. A separate model server, vector database and message broker are unnecessary for local search.

```mermaid
flowchart LR
    A[Microphone or audio file] --> B[Original audio]
    A --> C[Timed captions or speech provider]
    C --> D[Versioned transcript]
    T[Text or document] --> D
    D --> E[Local excerpts and search]
    D --> F[Optional model reports]
    E --> G[Source citation]
    F --> G
    G --> D
    G -->|When timing exists| B
```

## One example, end to end

1. **Capture or import.** The browser can journal unsynced audio on the device. Finishing a recording saves the original to the server. A file import can also pair existing audio with a subtitle file. Try the [sample loader](../web/src/CaptionImport.tsx) to exercise the same upload API.
2. **Build the transcript.** The [caption parser](../server/glean/captions.py) validates UTF-8, cue order, file size and timing. The direct [transcription adapter](../server/glean/transcription.py) accepts usable provider segments. If timing is missing, preserve the text without inventing positions.
3. **Index and generate.** With no model service, [extractive search](../server/glean/extractive.py) normalizes terms, ranks passages and prefers original transcripts. It quotes existing text. A configured text model can generate structured notes and answers. The original source remains distinct from the generated material.
4. **Resolve a citation.** A search result links a source version and an excerpt. The visible position in the results can change after filtering. The reference ID and its URL must stay paired. Opening a source should show the evidence as cited, subject to current access rights.
5. **Play the matching audio.** For the example query `offline`, the source spans 6,360–10,440 ms. The client plays only that interval. A text edit can remove reliable timing, in which case the UI should offer the text without promising exact playback.

## Boundaries worth preserving

| Area | Entry point | Contract |
| --- | --- | --- |
| Startup | [Server entry](../server/glean/__main__.py) | Private data lives outside the static root. A new owner is registered before configuring a public origin. |
| Sessions and routing | [Application](../server/glean/simple_asr.py) | Authenticated account actions, scoped client access and public token routes are separate. |
| Credentials | [Provider store](../server/glean/providers.py) | Each task has its own secret. Changes require the owner. Read responses exclude keys. |
| Import and querying | [Knowledge API](../server/glean/knowledge_api.py) | Scopes limit query selection. The server rechecks owner access to evidence. |
| Daily review | [Echo scheduler](../server/glean/echo/scheduler.py) | The owner enables the schedule. Jobs and source revisions persist across restarts. The library time zone defines each day from one local midnight to the next. |
| Language | [Interface](../web/src/i18n.ts) and [generation](../server/glean/core/llm.py) | Localize controls and future generated prose separately. Preserve user material, quoted words and stable API identifiers. |
| Public demonstration | [Static build](../scripts/build-showcase.mjs) | The viewer, static images and fictional sample are independent of the application. The manual Pages build also checks the release films and captions against [pinned hashes](../showcase/tours.sha256). It has no access to a live Glean library. |

## Extending a provider

Decide what data the new adapter needs, when it will run and whether it uploads directly or issues a temporary URL. Add it to the appropriate service in the provider store and validate both UI and environment configuration. Use task-specific credentials, bounded responses and a clear retry policy for billable requests. Handle interrupted jobs without silently resubmitting them.

Update the capability response, settings form, English and Chinese copy, [example environment](../server/.env.example) and both provider guides. Add a fake transport test covering the outgoing request shape, failure without secret disclosure and the unconfigured path. Include a real-provider result in a pull request only when you have permission to use the sample and have removed request IDs, credentials and personal data.
