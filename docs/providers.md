# Model providers

[Home](../README.md) · [简体中文](providers.zh-CN.md) · [Deployment](operations.md)

Start with **Settings → Model providers**. On a wide screen, open the account menu at the bottom of the sidebar. On a phone, use the settings button in the library.

<img src="https://bearea.github.io/Glean/providers-en.png" width="1440" height="864" alt="The five services and the output language on a new installation">

## Choose the smallest setup

- **I already have transcripts.** Import text or audio with matching captions. Glean can quote and search your material without any model service.
- **I record interviews.** Set up file transcription. For text as you speak, enable live speech separately. If you want notes and action items, add text generation.
- **I keep a journal.** Start with text generation. If you want a daily recap, turn on Echo and choose its sources. Vision is useful for illustrated documents.
- **I need names on a transcript.** You can manually name existing speaker labels. Automatic name matching requires consent, voice enrollment and Doubao file transcription.

For each service, choose a supported provider and enter the fields it requests. Save the configuration, then try an innocuous example. Saving validates the settings locally. Your first use checks the credentials with the service and can incur charges.

## Daily Echo

[Watch the 36-second walkthrough](https://bearea.github.io/Glean/?tour=echo&lang=en) to follow a Sunday decision into Monday’s test log. The walkthrough uses fictional notes and scripted model replies. Loading the sample recording alone will not create those reports.

1. Open **Daily Echo** in the sidebar or **Echo** on a phone. You can read existing entries, follow citations and select sources before configuring a service.
2. Open **Echo settings**. Choose the source types and recording folders you want to include. Review exclusions before sending anything. Removing sources can hide older reports that cite them.
3. Choose **Set up text generation** or open **Settings → Model providers → Text generation**. The optional **Notes and Echo model** shares this provider’s URL and key. Leave it blank to use the main text model. Speech, vision and voiceprint credentials are independent.
4. Choose **Review yesterday** and confirm. This one-time review uses the previous calendar day in the library time zone, based on when material was added. It can incur charges. An empty day gets a short status message.
5. In **Echo settings**, save **Generate Echo automatically** with a daily start time if you want a schedule. The schedule starts with the day you enable it. To check earlier open items, enable **Find later updates automatically** separately. Both switches start off.

Follow-ups compare a new review with open items from the preceding seven days. Items from days 8–14 are checked at most once a week. When new evidence supports an update, open **Later updates** on the original day to inspect the linked review. The original plan stays in place.

Removing the text key pauses generation. If you intend to keep automatic work off, switch it off explicitly. Saved preferences can resume when a provider becomes available again. An operator can pause generation with `GLEAN_ECHO_ENABLED=0`. Existing reviews remain available.

## What leaves the server

| Service | Accepted interface | Data sent when used |
| --- | --- | --- |
| Text generation | OpenAI-compatible HTTPS, streaming `POST /chat/completions` with server-sent events | Tasks such as notes can send a full transcript or document in chunks. Questions can send prompts, prior context and selected passages. Echo uses the material in its configured scope. |
| Vision | A separate compatible chat model that accepts image input | Images from the document and surrounding text |
| File transcription | OpenAI-compatible `POST /audio/transcriptions` over HTTPS or Doubao file recognition | The uploaded audio. Direct uploads use multipart form data. Doubao fetches a temporary source URL and can receive enabled voiceprint IDs. |
| Live speech | Doubao streaming recognition over WebSocket | Incoming audio while transcribing or dictating and any recognition hints |
| Voiceprints | Doubao voice enrollment | A consented sample accessible by a temporary URL and the information needed to manage a voiceprint |

A configured generation service may process newly added material automatically. Keep text and vision off if you only want local excerpts. Adding captions avoids a speech recognition call. URL imports separately contact the linked service. A share link exposes its selected content to anyone who has the link until access ends.

**Credentials are independent.** Glean never copies the text key to vision or a streaming key to file transcription. The live recording repair path that requests file recognition also needs a configured Doubao file service. A Glean access key for the [CLI](../server/skills/glean/SKILL.md) belongs in the client.

## OpenAI-compatible services

1. Enter a trusted HTTPS base URL, including the API version path, for example `https://api.openai.com/v1`. Glean appends the endpoint. Omit usernames, passwords, query strings and fragments.
2. Enter a model ID your account can access. The optional report model uses the same base URL and key as the primary text model. A compatible chat model must stream normal content deltas and follow structured output instructions for reports.
3. Enter this service’s API key. A saved key is never sent back to the form. Changing the provider or base URL requires a new key.

For transcription, the direct path accepts up to **25,000,000 bytes** per request. With `whisper-1`, Glean requests `verbose_json` and uses valid segments. For other model names it requests `json`. A text-only response has no reliable playback positions. The general library upload limit is **512 MiB**, including files you keep without a speech service.

For timed import, choose MP3, M4A, WAV or OGG and a plain UTF-8 `.srt` or `.vtt` file, up to 1 MiB and 10,000 cues. Keep the cues in time order and within the audio duration. Use the [example WebVTT](../web/public/examples/release.vtt) as a template. Captions can also be attached to saved audio without an existing transcript.

## Doubao speech and voiceprints

The streaming service uses an API key and one of the resource IDs shown in the UI, `volc.seedasr.sauc.duration` or `volc.seedasr.sauc.concurrent`. It connects outbound from Glean. Your account must have access to the chosen resource.

Doubao file recognition and voice enrollment require [a reachable HTTPS origin](operations.md#https). The service fetches a temporary URL for the relevant file or sample. Treat these URLs as secrets and keep them out of logs. A local-only URL or an authentication gateway that blocks the provider will prevent retrieval.

Get the speaker’s consent before enrolling a sample. Live speech can separate speakers but does not match names to voiceprints. Only new audio imports transcribed through Doubao use enabled voiceprints. Delete enrolled voices in the voice library **before** removing or changing the voiceprint key. Deletion requests a soft delete from the service. It does not redact past transcripts. Check the provider’s retention terms.

## Environment-managed settings

The UI is enough for most installations. To manage selected services outside the UI, copy the [template](../server/.env.example) from the repository root on a fresh installation.

```sh
cp -n server/.env.example server/.env
chmod 600 server/.env
```

Fill complete groups in a private editor. Keep the file out of Git. Use plain values, one `GLEAN_` variable per line. For values containing a dollar sign, use single quotes to avoid Compose interpolation. Restart the source server or run `docker compose up -d --force-recreate` after changing the file.

| Service | Variables |
| --- | --- |
| Text | `GLEAN_LLM_PROVIDER=openai`, `GLEAN_LLM_URL`, `GLEAN_LLM_MODEL`, `GLEAN_LLM_KEY`, optional `GLEAN_LLM_REPORT_MODEL` |
| Vision | `GLEAN_VISION_URL`, `GLEAN_VISION_MODEL`, `GLEAN_VISION_KEY` |
| File | `GLEAN_FILE_PROVIDER=openai`, `GLEAN_FILE_URL`, `GLEAN_FILE_MODEL`, `GLEAN_FILE_KEY`. For `doubao` keep the key, omit URL and model, and configure the public origin. |
| Live | `GLEAN_ASR_PROVIDER=doubao_cloud`, `GLEAN_LIVE_KEY`, optional `GLEAN_LIVE_RESOURCE` |
| Voiceprints | `GLEAN_VOICEPRINT_KEY` and `GLEAN_PUBLIC_ORIGIN` |

Configured environment groups are read-only in the UI. They take precedence over any saved entry in that slot. An older saved entry can become active again if the override is removed. Clear it in the UI before switching management methods. With the source launcher, process variables override `server/.env`.

`GLEAN_OUTPUT_LANGUAGE` accepts `en` or `zh`. The language chosen during first registration and the saved **Output language** preference take precedence. Existing notes keep their original language.

## Storage and removal

Keys entered in Settings are encrypted in `providers.enc` using Fernet. By default `providers.key` is generated with private permissions alongside it. Anyone with both files can recover the credentials. For a separate secret, provide a Fernet key in `GLEAN_MASTER_KEY` through your deployment’s secret management **before** saving your first key. Keep it available across restarts and restores.

Use **Remove key and disable** in the relevant service to remove a saved entry. This does not revoke it at the provider. Revoke a compromised key there too. A running recording or generation job may block configuration changes until it finishes.
