# Running Glean

[Quick start](../README.md#quick-start) · [简体中文](operations.zh-CN.md) · [Providers](providers.md)

Glean serves its web client, API, WebSockets and background workers from one process. Give each installation a single owner and a private data directory on a local filesystem. Avoid running multiple instances against one SQLite library.

## First sign-in

The default Compose configuration publishes only `127.0.0.1:8787`. Leave `GLEAN_PUBLIC_ORIGIN` unset. Visit `http://127.0.0.1:8787` on the host and register the owner. Anyone who can reach a new instance can claim it, so keep reverse proxies and tunnels closed to others during this step.

On a remote host, start Compose there, forward the loopback port through your existing SSH account and open the same URL on your computer.

```sh
ssh -N -L 127.0.0.1:8787:127.0.0.1:8787 user@your-server
```

Check **Library time zone** before you create the account. Glean suggests the browser's time zone. Choose a city or UTC. Date filters, backdated imports, chat references to “yesterday” and daily Echo reports follow this calendar across devices. The interface and generated text languages are independent. You can check the time zone in Settings.

The zone stays fixed after registration so old recordings and reports stay on the same day. Existing 0.1.0 libraries retain `Asia/Shanghai`. API clients creating a new library should pass an IANA identifier in `timezone`. Omitting it selects UTC. If a schedule falls in a skipped hour, it runs after the clock moves forward. A repeated hour runs only once.

Choose a unique password and store it in your password manager. There is no email recovery service. The owner can change the password in Settings. Verify the deployment locally.

```sh
docker compose ps
curl --fail http://127.0.0.1:8787/api/health
curl --fail http://127.0.0.1:8787/api/setup
```

Expect `ok` to be true and `first_run` to be false after registration. The setup endpoint also reports whether each capability is enabled, without returning credentials.

## HTTPS

Local use needs no public endpoint. To use a phone or give a provider access to temporary audio links, first finish local registration.

1. Prepare a reverse proxy with a trusted certificate on a dedicated hostname. Run Glean at the origin root. Keep port 8787 bound to loopback.
2. Copy [the environment template](../server/.env.example) to `server/.env` if it doesn't already exist, then run `chmod 600 server/.env`. Set `GLEAN_PUBLIC_ORIGIN=https://notes.example.org` with your own hostname. Include the external port when it is nonstandard. Omit paths and query strings.
3. Recreate the service with `docker compose up -d --force-recreate --wait` or restart the source process. The browser session now requires HTTPS. Sign in again at your configured address.
4. Check a short recording and replay it on your target device. Browsers require permission for the microphone. Use a secure context for remote capture.

Pass the original `Host`, including any custom port, and let the browser's `Origin` reach the app unchanged. Support WebSocket upgrades, streaming responses and byte ranges. Avoid caching authenticated requests and buffering server-sent events. Set proxy upload limits and timeouts to fit your expected audio files. The app accepts up to 512 MiB of audio. A provider may have a smaller limit.

Keep tokens, request bodies and full URLs out of proxy logs. Paths such as `/api/asr/file-source/…`, `/api/asr/voiceprint-source/…` and `/s/…` contain secrets. An external login gateway can block provider downloads. Review access before enabling a feature that requires them.

## What to protect

| Location | Contents |
| --- | --- |
| Compose volume `journal` at `/data` or source install `server/.data` | SQLite, recordings, original documents, assets, temporary samples and provider settings |
| `providers.enc` plus `providers.key` in the data directory | Encrypted provider settings and the default local key. Protect both together. |
| `server/.env` and external secrets | Deployment settings and any environment-managed credentials. These live outside the data backup. |
| Browser site storage | Interface preferences and audio awaiting synchronization. Check sync before clearing browser storage or changing domains. |

These files may contain personal information. Use private storage, restrict access and encrypt backups separately. Glean does not encrypt the full library. A backup can contain items you later delete. A snapshot of the server cannot restore audio that never left a browser.

## Back up and restore

For a consistent backup, finish pending work, confirm recordings are synced and stop the server. Run these commands from the repository root. They create a private, **unencrypted** archive outside the checkout. Check the archive before moving it to protected storage.

```sh
umask 077
archive="$HOME/glean-$(date +%Y%m%d-%H%M%S).tar.gz"
docker compose stop glean
docker compose run --rm -T --no-deps --entrypoint tar glean -C /data -czf - . > "$archive"
tar -tzf "$archive" >/dev/null
docker compose start glean
```

Keep the matching settings and any external `GLEAN_MASTER_KEY` in separate protected storage. Record the release you backed up. For source installations, stop the process, archive the entire chosen data directory with `tar -C server/.data -czf "$archive" .` and restart. Copying only the main SQLite file omits recordings and may miss recent changes.

Restore only trusted archives into a **new, empty** project. Use the same release, build the image and restore the original environment secrets first. The example assumes the archive variable from the previous block and a previously unused project name. Stop the old instance before starting the restored copy to free the port and avoid duplicate background work.

```sh
docker compose stop glean
docker compose -p glean-restore build
docker compose -p glean-restore run --rm -T --no-deps --entrypoint tar glean -C /data --no-same-owner -xzf - < "$archive"
docker compose -p glean-restore up -d --no-build --wait
```

Sign in, check a known note, seek through its audio and verify provider status. A restored instance should **not** ask for a new owner. If it does, stop it and check the volume and archive path. Keep the original volume intact until verified. Continue using `docker compose -p glean-restore` to manage the new project. For source installs, extract to a fresh private directory and pass the absolute path to `./start --data`.

## Updates and common problems

Back up first, check [release notes](../CHANGELOG.md) and switch to the intended release. Rebuild with `docker compose up -d --build --wait` or run `./start` again. For a rollback, restore the previous release and its matching backup into a fresh volume. Never use `docker compose down --volumes` for a routine update.

| Symptom | Check |
| --- | --- |
| Compose rejects `env_file.required` | Use Docker Compose v2.24 or later. You can start without creating an environment file. |
| First start asks for local setup | Remove `GLEAN_PUBLIC_ORIGIN` temporarily. Keep the service private and finish registration. |
| Invalid host or frequent sign-outs | Use one hostname consistently. Check the configured HTTPS origin, the proxy’s Host header and cookie settings. |
| Audio plays but search is unavailable | Add captions or configure file transcription. A raw recording has no searchable words. |
| File import fails before processing | Check format, size, free disk space and proxy limits. For source installs ensure both ffmpeg and ffprobe are installed. |
| Cannot open `providers.enc` | Restore the matching key and check file permissions. Generating a new key will not recover existing entries. |
| Recording stayed on the device | Sign in to the original account in the same browser and origin, then retry sync or export the audio before clearing site data. |
