<h1 align="center"><img src="https://bearea.github.io/Glean/squirrel.svg" width="42" height="42" align="absmiddle" alt=""> Glean</h1>

<p align="center">
  <strong>What happened after the meeting?</strong><br>
  Glean is a self-hosted voice notebook. Find a line in a recording, hear the original words and use Daily Echo to see what happened next. Codex and Claude Code can work from the same notes.
</p>
<p align="center">
  <a href="https://github.com/bearea/Glean/releases/latest"><img src="https://img.shields.io/github/v/release/bearea/Glean?label=&amp;logo=github&amp;color=2563eb" alt="Latest release"></a>
  <a href="https://github.com/bearea/Glean/actions/workflows/ci.yml"><img src="https://github.com/bearea/Glean/actions/workflows/ci.yml/badge.svg?branch=main" alt="Build and tests"></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/bearea/Glean?label=&amp;color=475569" alt="Apache-2.0 license"></a>
</p>
<p align="center">
  <strong>English</strong> &nbsp;·&nbsp; <a href="README.zh-CN.md">简体中文</a>
</p>
<p align="center">
  <a href="https://bearea.github.io/Glean/">Website</a> ·
  <a href="#daily-echo">Daily Echo</a> ·
  <a href="https://bearea.github.io/Glean/#demo">Live demo</a> ·
  <a href="#on-your-phone">Mobile</a> ·
  <a href="#quick-start">Quick start</a> ·
  <a href="#agent-skills">Agent skills</a>
</p>

## Daily Echo

On Sunday, Maya agreed to test offline saving. Did it work? Expand **Later updates** in Sunday’s review. Monday’s test log shows that all 20 notes synced when the connection returned.

<a href="https://bearea.github.io/Glean/?tour=echo&amp;lang=en"><img src="https://bearea.github.io/Glean/daily-echo-en.png" width="1440" height="864" alt="Sunday’s plan and Monday’s test result"></a>

**[Watch · 36s](https://bearea.github.io/Glean/?tour=echo&lang=en)** · [Read the story](https://bearea.github.io/Glean/daily-echo.html) · [Echo settings](docs/providers.md#daily-echo)

Open **Daily Echo** in the sidebar to read existing reviews and check their sources without a key. To create one, choose **Set up text generation**, then **Review yesterday**. Scheduling and cross-day follow-ups are optional and off by default.

## Search and replay

Why did the beta move to Tuesday? Search for **offline** in the [sample recording](https://bearea.github.io/Glean/#demo) and press **00:06**. The next four seconds explain the delay. You can record, search and replay without an API key.

[![Search for “offline” and replay the matching line](https://bearea.github.io/Glean/search-en.gif?width=1440)](https://bearea.github.io/Glean/#demo)

**[Watch · 20s](https://bearea.github.io/Glean/?tour=recording&lang=en)** · [Audio](https://bearea.github.io/Glean/release.mp3) · [Captions](https://bearea.github.io/Glean/release.vtt)

## On your phone

Open Glean in your phone’s browser over [HTTPS](docs/operations.md#https). Tap the microphone to record, a timestamp to replay a line, or **Echo** at the top right to check what happened next.

<a href="https://bearea.github.io/Glean/?tour=echo&amp;lang=en&amp;view=phone"><img src="https://bearea.github.io/Glean/mobile-overview-en.png" width="1872" height="1342" alt="Record, replay and review on a phone"></a>

**[Phone video · 36s](https://bearea.github.io/Glean/?tour=echo&lang=en&view=phone)** · [Full size](https://bearea.github.io/Glean/mobile-overview-en.png)

<details>
<summary>Downloads and credits</summary>

[Library](https://bearea.github.io/Glean/mobile-library-en.png) · [Replay](https://bearea.github.io/Glean/mobile-en.png) · [Daily Echo](https://bearea.github.io/Glean/mobile-echo-en.png) · [Videos and subtitles](https://github.com/bearea/Glean/releases/tag/v0.1.2)

The demos use fictional notes and synthetic English audio. Daily Echo uses scripted model responses. The English and Chinese editions share the narration and have localized screens and captions. The interactive sample runs in your browser.

</details>

## What you can do

| Task | What you need |
| --- | --- |
| Record, pause, resume and play audio | A browser with microphone access |
| Search a transcript and replay a line | Timed captions (SRT or WebVTT) or a transcription service |
| Organize text, Markdown, HTML, DOCX and illustrated notes | Folders in your own library |
| Generate minutes, action items, mind maps and Daily Echo | A text model |
| Read images in documents | A vision model |
| Transcribe files | OpenAI-compatible transcription or Doubao |
| Transcribe live or match enrolled voices in files | Doubao and the speaker’s consent for voice matching |

[Desktop view](https://bearea.github.io/Glean/desktop-en.png) · [Provider settings](https://bearea.github.io/Glean/providers-en.png)

## Quick start

Install Git, Docker and Docker Compose v2.24 or newer. Run these commands locally.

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

## Agent skills

Already running Glean? Install both skills on the computer where you use Codex or Claude Code. You’ll need Python 3.12 and Node.js with npx. To target one agent, keep only its name after `-a`.

```sh
npx -y skills@1.12.2 add bearea/Glean -g -a codex claude-code --skill glean-notebook glean-sync -y
```

In **Settings → Glean access keys**, create a read-only key. [Connect the CLI](docs/agents.md#connect-to-your-own-glean) and open a new chat. Give the importer a separate key with import permission when you’re ready to write.

**In Codex**, try saving the reasoning behind a change.

> $glean-sync Draft a note about this session. Why did we rule out uploading the whole image folder? Include the tests we ran and any checks left open. Show me before saving.

**In Claude Code**, after approving the import, pick up the same task.

> /glean-notebook Find the decision about image uploads in Glean. Compare it with the current test for private.png. What would break if we uploaded the whole folder?

You can also save an illustrated guide with its screenshots, look up a quote in yesterday’s review or prepare a daily batch from selected emails, web pages, tickets and texts. You choose the exports, connectors and schedule. Installing the skills grants no access to those accounts.

[Try three sample notes](docs/agents.md) · [Pack a guide with screenshots](docs/agents.md#pack-an-illustrated-guide-locally) · [Scheduled prompts](docs/agents.md#schedule-only-what-you-choose) · [Interactive example](https://bearea.github.io/Glean/#agents)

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
