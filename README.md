<p align="center">
  <img src="web/public/brand-shizhen-squirrel-themed.svg" alt="" width="76" height="76">
</p>

<h1 align="center">Glean</h1>
<p align="center"><strong>Find a line. Hear the moment.</strong></p>
<p align="center">
  <a href="https://bearea.github.io/Glean/">Try the recording</a> ·
  <a href="https://bearea.github.io/Glean/?tour=recording&amp;lang=en">Search and replay · 0:20</a> ·
  <a href="https://bearea.github.io/Glean/?tour=echo&amp;lang=en">Daily Echo · 0:36</a> ·
  <a href="#quick-start">Self-host</a> ·
  <a href="README.zh-CN.md">简体中文</a>
</p>
<p align="center">
  <a href="https://github.com/bearea/Glean/actions/workflows/ci.yml"><img src="https://github.com/bearea/Glean/actions/workflows/ci.yml/badge.svg" alt="Build and tests"></a>
  <a href="LICENSE">Apache-2.0</a>
</p>

Glean is a self-hosted voice notebook. Record a thought, collect interview transcripts and keep the original audio next to your notes. Search for a phrase and play the exact passage. Daily Echo connects decisions to later updates and shows the source behind each one. Recording, search and playback work without an API key.

[![Glean loads a sample, searches for offline, plays the matching passage and opens its source](docs/assets/search-en.gif)](https://bearea.github.io/Glean/)

### Why did the beta move?

You remember the new launch date. You need the reason. In the [interactive sample](https://bearea.github.io/Glean/), search **offline** and press **00:06**. You'll hear the four seconds that explain the delay. Search **Maya** to check who took the next action.

[Watch search and replay · 20 seconds](https://bearea.github.io/Glean/?tour=recording&lang=en) · [Sample MP3](web/public/examples/release.mp3) · [Bilingual captions](web/public/examples/release.vtt)

### Daily Echo · Did Maya test the fix?

On Sunday, Maya agreed to test offline saving. On Monday, she wrote down what happened. Open Sunday’s review and expand **Later updates**. The plan is still there, alongside a link to Monday’s test log. All 20 notes synced.

[![Sunday’s Daily Echo shows the launch decision, its sources and Monday’s follow-up](docs/assets/daily-echo-en.png)](https://bearea.github.io/Glean/?tour=echo&lang=en)

**[Watch Daily Echo · 36 seconds](https://bearea.github.io/Glean/?tour=echo&lang=en)** · [Phone walkthrough](https://bearea.github.io/Glean/?tour=echo&lang=en&view=phone) · [中文演示](https://bearea.github.io/Glean/?tour=echo&lang=zh) · [Download the films and subtitles](https://github.com/bearea/Glean/releases/tag/v0.1.2)

The walkthroughs use fictional notes and synthetic English audio. The Daily Echo walkthrough uses scripted model responses. The interactive sample runs in your browser.

Open **Daily Echo** in the sidebar or **Echo** on your phone. Read existing reviews and check their sources without a key. To generate one, choose **Set up text generation** and then **Review yesterday**. Scheduling and cross-day follow-ups are separate, opt-in settings. [Choose sources, a model and a schedule](docs/providers.md#daily-echo).

## Quick start

With Docker and Docker Compose v2.24 or newer, run the following on the machine where you’ll open Glean.

```sh
git clone https://github.com/bearea/Glean.git
cd Glean
docker compose up -d --build --wait
```

1. Open [127.0.0.1:8787](http://127.0.0.1:8787) and create the owner account. Check **Library time zone** first. It sets the day boundary for all devices and is fixed after registration.
2. Select **Load sample recording** in the empty library. Open **Excerpts and search** if necessary, then select **Search**.
3. Enter `offline`. Press **00:06** to listen or **S1** to inspect the cited text.
4. For your own files choose **Import → Audio with optional captions**. An audio file alone is enough for playback. Add SRT or WebVTT captions for timed search.

To stop the app, run `docker compose stop`. Run `docker compose up -d` to resume. The named volume holds your library. **Removing the volume deletes your data.** Back up before upgrading or changing the deployment. See [Operations](docs/operations.md).

<details>
<summary>Run from source on macOS or Linux</summary>

Install Git, Node.js 24 with npm, uv, and FFmpeg with ffprobe. In the cloned directory run the launcher.

```sh
./start
```

It installs locked dependencies, builds the web client and starts a single server using Python 3.12. The default URL is `http://127.0.0.1:8787` and the data directory is `server/.data`. To use another location or port, run `./start --data "$HOME/GleanData" --port 8790`. Stop with Ctrl+C.

</details>

## What you can do

| Workflow | Without a model | Optional provider |
| --- | --- | --- |
| Record | Capture, pause, resume, recover unsynced audio on the same device and replay | Stream speech to Doubao for live text |
| Import | Store audio, attach timed captions or add text, Markdown, HTML, DOCX and illustrated archives | Transcribe files via an OpenAI-compatible endpoint or Doubao. Use a vision model for images |
| Find the source | Search words and phrases, open cited versions and replay timed passages | Ask questions across selected notes and inspect the sources in the answer |
| Review | Read verbatim excerpts and organize notes into folders | Generate minutes, decisions, action items and mind maps |
| Daily Echo | Reopen reviews, check evidence and follow links between days | Review yesterday on demand, schedule a daily review or track what happened to an earlier plan |
| Identify speakers | Edit speaker labels when a transcript contains them | Opt in to voice enrollment for matching during Doubao file transcription |

[Desktop screenshot](docs/assets/desktop-en.png) · [Provider settings](docs/assets/providers-en.png)

### On your phone

Open Glean in your phone’s browser over [HTTPS](docs/operations.md#https). Tap the microphone to record, tap a timestamp to replay a line, or open **Echo** at the top right to follow a decision across days.

<p align="center">
  <a href="docs/assets/mobile-library-en.png"><img src="docs/assets/mobile-library-en.png" width="30%" alt="Mobile library with the microphone at bottom right and Echo at top right"></a>
  <a href="docs/assets/mobile-en.png"><img src="docs/assets/mobile-en.png" width="30%" alt="Playing the line about offline saves at 00:06 in dark mode"></a>
  <a href="https://bearea.github.io/Glean/?tour=echo&amp;lang=en&amp;view=phone"><img src="docs/assets/mobile-echo-en.png" width="30%" alt="Daily Echo on a phone with Monday’s test result under Sunday’s plan"></a>
</p>

**[Watch Daily Echo on a phone · 36 seconds](https://bearea.github.io/Glean/?tour=echo&lang=en&view=phone)**

## Bring your own providers

Open **Settings → Model providers**. Text generation, vision, file transcription, live speech and voiceprints each have independent credentials. Configure only the services you want. A text key alone enables generated notes, while a file transcription key alone can turn uploaded audio into searchable text.

The app follows the browser language for English and Simplified Chinese and defaults to English elsewhere. Change the interface at sign-in or in Settings. **Output language** controls future generated text separately. Existing transcripts and quotes stay in their original language.

- [Provider guide](docs/providers.md) covers supported protocols, data sent to each service and the [environment template](server/.env.example).
- [CLI and agent guide](server/skills/glean/SKILL.md) shows how to give a tool a scoped Glean access key. Keep provider credentials on the server.
- [Architecture](docs/architecture.md) follows a recording from capture to playback.

## Privacy and limits

This release is a single-owner web app. The default install listens on loopback. Keep it private until setup is complete. The browser can hold unsynced audio. The server stores recordings, notes and SQLite data on disk without application-level encryption. Protect the host and its backups.

Model services are optional and may charge for usage. Enabled services receive relevant content, including audio or images when needed. Web imports contact the source site. Enrolling someone’s voice requires their consent. See [data flows](docs/providers.md#what-leaves-the-server) and [security reporting](SECURITY.md).

Time-linked playback needs timestamps. Accuracy depends on the supplied captions or transcription provider. Browser support for capturing system audio varies.

## Contributing

[Development and tests](CONTRIBUTING.md) · [Release notes](CHANGELOG.md) · [Report a bug](https://github.com/bearea/Glean/issues/new/choose)

Glean (拾臻) is an independent open-source project. Licensed under [Apache-2.0](LICENSE). See [NOTICE](NOTICE) for the sample credits.
