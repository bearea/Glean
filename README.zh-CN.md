<h1 align="center"><img src="https://bearea.github.io/Glean/squirrel.svg" width="42" height="42" align="absmiddle" alt=""> 拾臻 · Glean</h1>

<p align="center">
  <strong>会上说好的事，后来怎么样了？</strong><br>
  拾臻是一款开源的自托管语音笔记工具。每日回响把当时的决定和后来的进展放在一起，点开就能回听原话。换到 Codex 或 Claude Code，也能沿着同一份资料接着查。
</p>
<p align="center">
  <a href="https://github.com/bearea/Glean/releases/latest"><img src="https://img.shields.io/github/v/release/bearea/Glean?label=&amp;logo=github&amp;color=2563eb" alt="最新版本"></a>
  <a href="https://github.com/bearea/Glean/actions/workflows/ci.yml"><img src="https://github.com/bearea/Glean/actions/workflows/ci.yml/badge.svg?branch=main" alt="构建与测试"></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/bearea/Glean?label=&amp;color=475569" alt="Apache-2.0 许可证"></a>
</p>
<p align="center">
  <strong>
    <a href="https://bearea.github.io/Glean/zh.html">官网</a> ·
    <a href="#快速开始">部署</a> ·
    <a href="#每日回响">每日回响</a> ·
    <a href="#智能体技能">智能体技能</a> ·
    <a href="#在手机上用拾臻">手机端</a>
  </strong><br>
  <sub><a href="README.md">English</a> &nbsp;·&nbsp; <strong>简体中文</strong></sub>
</p>

## 每日回响

周日，Maya 答应再测一次离线保存。结果怎么样？打开周日的回响，展开 **后来的消息**，就能在原计划旁看到周一的测试记录。点开原文可以确认，恢复联网后，20 条笔记全部同步成功。

<a href="https://bearea.github.io/Glean/?tour=echo&amp;lang=zh"><img src="https://bearea.github.io/Glean/daily-echo-zh.png" width="1440" height="864" alt="周日的计划和周一的验证结果"></a>

**[观看实录 · 36 秒](https://bearea.github.io/Glean/?tour=echo&lang=zh)** · [图文介绍](https://bearea.github.io/Glean/daily-echo-zh.html) · [回响设置](docs/providers.zh-CN.md#每日回响)

在侧栏打开 **每日回响**，无需密钥就能看已有回响、核对原文。想生成新回响，点 **配置文本模型**，保存后点 **整理昨天**。自动整理和跨日跟进默认关闭，可以分别开启。

## 智能体技能

**「可以发版了吗？」** Codex 的记录说单测过了，Maya 的邮件说 20 条笔记全部同步。谁批准了发布？换到 Claude Code，接着查同一份资料，看看还缺哪条证据。

> 在 Codex 里输入 `$glean-sync`，让它把本次开发为什么放弃一个方案、哪些测试跑过、还有什么没验证整理出来。确认后存入 Glean。下次在 Claude Code 里输入 `/glean-notebook`，让它找回当时的决定，再和现在的代码对照。

在使用 Codex 或 Claude Code 的电脑上，一行安装两个技能。

```sh
npx -y skills@1.12.2 add bearea/Glean -g -a codex claude-code --skill glean-notebook glean-sync -y
```

- **glean-notebook** 查原文、读每日回响，也能导入录音、文本和图文教程。试着说「把操作步骤翻成中文，截图留在每一步下面，缺图就告诉我」。
- **glean-sync** 离线预览选中的会议、Agent 工作记录、网页、邮件、审批和短信。资料来自你提供的导出文件或授权连接器，定时任务由你的调度器执行。安装不会读取这些来源。

先到 **设置 → Glean 访问密钥** 创建只读密钥，需要写入时另开导入权限。[用三条示例、图文教程和两个定时任务上手](docs/agents.zh-CN.md) · [试试补入邮件后答案怎么变](https://bearea.github.io/Glean/zh.html#agents)

## 搜索和回听

测试版为什么改到周二发布？打开[示例录音](https://bearea.github.io/Glean/zh.html#demo)，搜 **断网**，点 **00:06**。听四秒钟，就知道当时为什么延期。录音、搜索和回听都无需密钥。

[![搜索「断网」，回听匹配的原声](https://bearea.github.io/Glean/search-zh.gif?width=1440)](https://bearea.github.io/Glean/zh.html#demo)

**[观看实录 · 20 秒](https://bearea.github.io/Glean/?tour=recording&lang=zh)** · [录音](https://bearea.github.io/Glean/release.mp3) · [双语字幕](https://bearea.github.io/Glean/release.vtt)

## 在手机上用拾臻

用手机浏览器通过 [HTTPS](docs/operations.zh-CN.md#https) 打开拾臻。点右下角的麦克风录音，搜到原话后点时间戳回听。想知道前几天的计划有没有进展，点右上角的 **回响**。

<a href="https://bearea.github.io/Glean/?tour=echo&amp;lang=zh&amp;view=phone"><img src="https://bearea.github.io/Glean/mobile-overview-zh.png" width="1872" height="1342" alt="手机上的录音、回听和每日回响"></a>

**[竖屏实录 · 36 秒](https://bearea.github.io/Glean/?tour=echo&lang=zh&view=phone)** · [查看大图](https://bearea.github.io/Glean/mobile-overview-zh.png)

<details>
<summary>截图、下载与素材说明</summary>

[资料库](https://bearea.github.io/Glean/mobile-library-zh.png) · [原声回听](https://bearea.github.io/Glean/mobile-zh.png) · [每日回响](https://bearea.github.io/Glean/mobile-echo-zh.png) · [视频与字幕](https://github.com/bearea/Glean/releases/tag/v0.1.2)

视频均在拾臻中实录，使用虚构资料和英文合成语音。每日回响使用预设的模型回复。中英文版共用英文旁白，界面和字幕分别本地化。在线搜索示例在浏览器中运行。

</details>

## 快速开始

安装 Docker 和 Docker Compose v2.24 或更高版本后，在本机运行以下命令。

```sh
git clone https://github.com/bearea/Glean.git
cd Glean
docker compose up -d --build --wait
```

1. 打开 [127.0.0.1:8787](http://127.0.0.1:8787)，确认 **资料库时区** 后创建唯一的所有者账号。注册完成后时区固定，所有设备都按这个时区划分日期。
2. 在空资料库点击 **载入示例录音**。如果还没有看到搜索入口，先打开 **摘录和搜索**，再选择 **搜索**。
3. 输入 `断网`，点 **00:06** 回听，或点 **S1** 核对引用的原文。
4. 导入自己的资料时，选择 **导入 → 音频与可选字幕**。只导入音频就能回放，配上 SRT 或 WebVTT 字幕就可以按文字查找并跳转到原音。

用 `docker compose stop` 停止服务，`docker compose up -d` 重新启动。资料库保存在 Docker 命名卷里。**删除数据卷会丢失资料。** 升级和迁移前请先备份，具体步骤见[部署与备份](docs/operations.zh-CN.md)。

<details>
<summary>在 macOS 或 Linux 上从源码运行</summary>

安装 Git、Node.js 24 和 npm、uv，以及包含 ffprobe 的 FFmpeg。在刚刚克隆的仓库目录运行以下命令。

```sh
./start
```

启动脚本会按锁文件安装依赖、构建网页，再用 Python 3.12 启动单进程服务。默认地址为 `http://127.0.0.1:8787`，资料默认存放在 `server/.data`。可以用 `./start --data "$HOME/GleanData" --port 8790` 指定其他目录和端口。按 Ctrl+C 停止。

</details>

## 能做什么

### 无需 API Key

- **录音与回放**　支持暂停、继续和回听，未同步的音频可以在同一设备上恢复。
- **整理资料**　导入音频、带时间轴的字幕、纯文本、Markdown、HTML、DOCX 或图文压缩包。用文件夹归类，给已有的说话人标签改名。
- **核对原文**　搜索文字稿，按时间戳回听，查看引用时的版本，或沿着回响的链接查看不同日期的进展。

### 按需接入模型

- **语音转写**　文件可以交给 OpenAI 兼容接口或豆包转写。豆包还支持实时转写和语音输入。经本人同意录入声纹后，可以在豆包文件转写时匹配姓名。
- **问答与回顾**　选中多份资料提问，生成纪要、待办、决策、思维导图或每日回响。接入视觉模型后，还能理解文档中的图片。

[桌面端](https://bearea.github.io/Glean/desktop-zh.png) · [模型设置](https://bearea.github.io/Glean/providers-zh.png)

## 选择自己的模型服务

打开 **设置 → 模型与服务**。文本生成、图片理解、文件转写、实时语音和声纹识别各有独立凭据。只想生成纪要，配文本模型就够了。只想把文件转成可搜索的文字，也可以只配文件转写。

界面支持英文和简体中文。中文浏览器首次使用中文，其他语言默认使用英文。登录页或设置里都能切换界面。**生成内容的语言** 可以单独选择，只影响今后生成的内容，已有文稿和引用保留原文。

- [模型服务配置](docs/providers.zh-CN.md)列出了支持的协议、发给各服务的内容和[环境变量模板](server/.env.example)。
- [命令行与智能体接入](server/skills/glean/SKILL.md)介绍如何为工具创建有权限范围的 Glean 访问密钥。模型密钥保留在服务端。
- [架构说明](docs/architecture.md)介绍录音从采集到按句回听的全过程。

## 隐私与限制

当前版本是单人使用的网页应用，默认只在本机开放端口。完成账号设置前不要公开访问。浏览器可能暂存未同步的原音。服务器上的录音、文稿和 SQLite 数据没有做应用层加密，请保护好主机与备份。

开启模型服务后，相关内容会按功能发送给服务商，可能包括音频和图片，也可能产生费用。导入网页会访问原站。录入声纹前须征得说话人同意。详见[数据去向](docs/providers.zh-CN.md#哪些数据会离开服务器)与[安全问题反馈](SECURITY.md)。

按句回听需要时间戳，准确度取决于字幕或转写服务。不同浏览器对系统音频采集的支持有所区别。

## 参与开发

[开发与测试](CONTRIBUTING.md) · [版本记录](CHANGELOG.md) · [反馈问题](https://github.com/bearea/Glean/issues/new/choose)

拾臻是独立的开源项目，采用 [Apache-2.0](LICENSE) 许可。示例素材来源见 [NOTICE](NOTICE)。
