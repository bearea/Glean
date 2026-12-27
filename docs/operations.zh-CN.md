# 部署与备份

[快速开始](../README.zh-CN.md#快速开始) · [English](operations.md) · [模型与服务](providers.zh-CN.md)

网页、API、WebSocket 和后台任务由同一进程提供。每个实例对应一位所有者，使用本地文件系统上的私有数据目录。请勿让多个实例同时写入同一份 SQLite 资料库。

## 首次登录

默认 Compose 配置只发布 `127.0.0.1:8787`。先不要设置 `GLEAN_PUBLIC_ORIGIN`，在本机访问 `http://127.0.0.1:8787` 并注册所有者。能访问空实例的人都可能成为所有者，注册完成前请勿把它开放给别人。

如果服务部署在远程主机，在远程启动 Compose 后，用现有的 SSH 账号从自己的电脑转发回环端口，然后在本机浏览器打开同一地址。

```sh
ssh -N -L 127.0.0.1:8787:127.0.0.1:8787 user@your-server
```

注册前请确认 **资料库时区**。默认使用浏览器建议的时区，也可以选择其他城市或 UTC。日期筛选、补录、对话中的「昨天」和每日回响在所有设备上都用这个时区。界面和生成语言可以独立切换。登录后可在设置中查看时区。

为避免历史录音和回顾跨日，创建账号后资料库时区固定。已有的 0.1.0 资料库升级后仍用 `Asia/Shanghai`。通过 API 创建新资料库时，请在 `timezone` 字段填写 IANA 时区名称，省略时使用 UTC。每日回响的时间如果遇到夏令时跳过的时段，会在时钟拨快后执行，重复出现的时段只执行一次。

请使用独立密码并保存在密码管理器里。当前没有邮件找回服务，登录后可在设置中修改密码。可用以下命令检查服务状态。

```sh
docker compose ps
curl --fail http://127.0.0.1:8787/api/health
curl --fail http://127.0.0.1:8787/api/setup
```

正常情况下 `ok` 为真，注册后 `first_run` 为假。初始化接口还会返回各项能力的启用状态，不返回密钥。

## HTTPS

仅在本机使用时无需公开端点。如需用手机访问，或允许服务商获取临时音频链接，请先完成本机注册。

1. 给独立域名准备可信证书与反向代理，在域名根路径提供服务。8787 端口保持监听本机。
2. 如果还没有 `server/.env`，从[环境模板](../server/.env.example)复制，再执行 `chmod 600 server/.env`。把 `GLEAN_PUBLIC_ORIGIN=https://notes.example.org` 改成自己的域名。外部端口非默认值时带上端口，不要带路径或查询参数。
3. 用 `docker compose up -d --force-recreate --wait` 重建服务，或重启源码进程。此时浏览器会话需要 HTTPS，请到新地址重新登录。
4. 在目标设备上试录并回听一小段。浏览器会请求麦克风权限，远程录音需要安全上下文。

代理要保留原始 `Host` 和浏览器的 `Origin`，包括自定义端口。支持 WebSocket 升级、流式响应和按字节读取音频。请勿缓存已登录的请求或缓冲 SSE 事件流。按预期音频大小设置上传限制和超时。应用接受不超过 512 MiB 的音频，服务商可能有更低上限。

避免记录令牌、请求体和完整 URL。`/api/asr/file-source/…`、`/api/asr/voiceprint-source/…` 和 `/s/…` 等路径包含访问凭据。额外的登录网关可能拦截服务商读取文件，请在启用相关功能前核对访问范围。

## 需要保护的内容

| 位置 | 内容 |
| --- | --- |
| Compose 命名卷 `journal` 挂载到 `/data`，源码默认使用 `server/.data` | SQLite、录音、文档原件、附件、临时样本和服务配置 |
| 数据目录中的 `providers.enc` 和 `providers.key` | 加密的服务配置与默认本地解密密钥。二者同时泄露就能还原凭据 |
| `server/.env` 和外部秘密管理系统 | 部署设置、环境变量管理的密钥，不包含在数据目录备份中 |
| 浏览器站点存储 | 界面偏好、尚未同步完成的录音。更换域名或清理前先确认同步状态 |

服务器没有对整个资料库做应用层加密。请限制访问并加密保存备份。旧备份可能包含后来删除的资料。只留在浏览器里的录音无法通过服务器备份恢复。

## 备份与恢复

等待任务结束、确认原音已同步，再停止服务。在仓库根目录运行以下命令。归档位于仓库外，权限受限但**尚未加密**，请先检查归档再移到受保护的位置。

```sh
umask 077
archive="$HOME/glean-$(date +%Y%m%d-%H%M%S).tar.gz"
docker compose stop glean
docker compose run --rm -T --no-deps --entrypoint tar glean -C /data -czf - . > "$archive"
tar -tzf "$archive" >/dev/null
docker compose start glean
```

记下备份时使用的版本，另行保护配置文件和外部 `GLEAN_MASTER_KEY`。源码运行时先停止进程，再用 `tar -C server/.data -czf "$archive" .` 归档整个数据目录。若自定义了目录，替换对应路径。只复制 SQLite 主文件会漏掉录音，也可能丢失最近的变动。

只把可信归档恢复到**新的空项目**。先准备相同版本与原来的环境密钥。以下命令沿用上面的 `archive` 变量，并假设没有使用过 `glean-restore` 这个项目名。启动恢复的实例前请停止旧服务，避免端口冲突和重复执行后台任务。

```sh
docker compose stop glean
docker compose -p glean-restore build
docker compose -p glean-restore run --rm -T --no-deps --entrypoint tar glean -C /data --no-same-owner -xzf - < "$archive"
docker compose -p glean-restore up -d --no-build --wait
```

用原账号登录，打开一份熟悉的笔记，拖动音频回听并核对服务状态。若出现新账号注册页，先停机检查挂载卷和归档路径。验证成功前保留原始卷。以后用 `docker compose -p glean-restore` 管理恢复后的实例。源码安装可解压到新的私有目录，用 `./start --data` 指定该目录的绝对路径。

## 更新和排查

先备份、阅读[版本记录](../CHANGELOG.md)，再切换到目标版本。运行 `docker compose up -d --build --wait` 重新构建或再次运行 `./start`。需要回退时，使用旧版本和配套备份在新卷恢复。日常更新切勿使用 `docker compose down --volumes`。

| 现象 | 排查方式 |
| --- | --- |
| Compose 不支持 `env_file.required` | 使用 Docker Compose v2.24 或以上版本。没有环境文件也能启动 |
| 启动时要求先在本地完成注册 | 临时移除 `GLEAN_PUBLIC_ORIGIN`，在私有环境完成注册 |
| 主机名无效或经常退出登录 | 检查是否始终使用相同域名，以及 HTTPS 地址、代理的 Host 头和 Cookie 设置 |
| 能播放音频，但无法搜索 | 添加字幕或配置文件转写。只有录音时还没有可供检索的文字 |
| 导入时直接失败 | 检查格式、文件大小、磁盘空间、代理上传限制。源码运行还要检查 ffmpeg 和 ffprobe |
| 无法打开 `providers.enc` | 恢复配套密钥并检查文件权限。生成新的密钥无法恢复已有配置 |
| 录音仍留在设备上 | 在原浏览器和原域名登录原账号，重试同步，或在清除站点数据前导出原音 |
