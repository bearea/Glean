<p align="center">
  <img src="web/public/brand-shizhen-squirrel-themed.svg" alt="" width="76" height="76">
</p>

<h1 align="center">拾臻 · Glean</h1>
<p align="center"><strong>搜到那句话，回听那一刻。</strong></p>
<p align="center">
  <a href="https://bearea.github.io/Glean/?lang=zh">在线试听</a> ·
  <a href="https://bearea.github.io/Glean/?tour=recording&amp;lang=zh">搜索和回听 · 20 秒</a> ·
  <a href="https://bearea.github.io/Glean/?tour=echo&amp;lang=zh">每日回响 · 36 秒</a> ·
  <a href="#快速开始">自己部署</a> ·
  <a href="README.md">English</a>
</p>
<p align="center">
  <a href="https://github.com/bearea/Glean/actions/workflows/ci.yml"><img src="https://github.com/bearea/Glean/actions/workflows/ci.yml/badge.svg" alt="构建与测试"></a>
  <a href="LICENSE">Apache-2.0</a>
</p>

拾臻是一款可以自己部署的语音笔记应用。随手记下一个想法，或是整理一场访谈，都能把录音和文字放在一起。记得几个词，就能找到当时的原话，点一下回听相关的几秒。「每日回响」把后来的进展放回当初的计划旁，每条都能点开核对来源。录音、搜索和回听无需 API Key。

[![在拾臻载入示例，搜索断网，播放对应片段并查看引用原文](docs/assets/search-zh.gif)](https://bearea.github.io/Glean/?lang=zh)

### 测试版为什么延期了？

你记得发布日期改到了周二，却忘了当时为什么改。打开[在线示例](https://bearea.github.io/Glean/?lang=zh)，搜索 **断网**，点 **00:06**，四秒钟就能听到延期的原因。再搜 **Maya**，核对谁负责验证修复。

[观看搜索和回听实录 · 20 秒](https://bearea.github.io/Glean/?tour=recording&lang=zh) · [示例录音](web/public/examples/release.mp3) · [双语字幕](web/public/examples/release.vtt)

### 每日回响 · Maya 后来验证过修复吗？

周日，Maya 说周一会测离线保存。打开周日的回响，展开 **后来的消息**，当时的计划还在，旁边多了周一的测试记录。点开原文就能确认，她离线保存了 20 条笔记，联网后全部同步成功。

[![周日的每日回响同时显示延期决定、原文来源和周一的跟进结果](docs/assets/daily-echo-zh.png)](https://bearea.github.io/Glean/?tour=echo&lang=zh)

**[观看每日回响实录 · 36 秒](https://bearea.github.io/Glean/?tour=echo&lang=zh)** · [手机竖屏版](https://bearea.github.io/Glean/?tour=echo&lang=zh&view=phone) · [英文版](https://bearea.github.io/Glean/?tour=echo&lang=en) · [下载视频与字幕](https://github.com/bearea/Glean/releases/tag/v0.1.2)

视频均在拾臻中实录，使用虚构资料、英文合成语音和中文字幕。每日回响演示使用预设的模型回复。在线搜索示例在浏览器中运行。

桌面端在侧栏点 **每日回响**，手机端点右上角的 **回响**。不配置密钥也能查看已有回响、核对原文。要生成新回响，点 **配置文本模型**，保存后点 **整理昨天**。自动整理和跨日跟进默认关闭，可以分别开启。[设置模型、资料范围和时间](docs/providers.zh-CN.md#每日回响)。

## 快速开始

准备好 Docker 和 Docker Compose v2.24 或更高版本，在准备使用拾臻的电脑上运行以下命令。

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

| 场景 | 不配置模型 | 按需接入服务 |
| --- | --- | --- |
| 录音 | 录制、暂停、继续、回放，在同一设备恢复未同步的音频 | 用豆包实时转写和语音输入 |
| 导入资料 | 音频、带时间轴的字幕、纯文本、Markdown、HTML、DOCX 和图文压缩包 | 用 OpenAI 兼容接口或豆包转写音频，也可接入视觉模型理解图片 |
| 核对原文 | 按词检索、查看引用时的版本、回听带时间戳的片段 | 对选中的多份资料提问，沿着引用回查原文 |
| 回顾 | 看原文摘录，用文件夹整理资料 | 生成纪要、决策、待办和思维导图 |
| 每日回响 | 查看历史回响、核对来源、跳转到关联日期 | 单次整理昨天的资料、定时整理、跟进先前的计划 |
| 区分说话人 | 对已有说话人标签的文稿手动改名 | 经本人同意录入声纹，在豆包文件转写时匹配姓名 |

[桌面端](docs/assets/desktop-zh.png) · [模型设置](docs/assets/providers-zh.png)

### 在手机上用拾臻

用手机浏览器通过 [HTTPS](docs/operations.zh-CN.md#https) 打开拾臻。点右下角的麦克风录音，搜到原话后点时间戳回听。想知道前几天的计划有没有进展，点右上角的 **回响**。

<p align="center">
  <a href="docs/assets/mobile-library-zh.png"><img src="docs/assets/mobile-library-zh.png" width="30%" alt="手机资料库，右下角是录音键，右上角是回响入口"></a>
  <a href="docs/assets/mobile-zh.png"><img src="docs/assets/mobile-zh.png" width="30%" alt="深色模式下搜索断网，回听 00:06 的原声"></a>
  <a href="https://bearea.github.io/Glean/?tour=echo&amp;lang=zh&amp;view=phone"><img src="docs/assets/mobile-echo-zh.png" width="30%" alt="手机上的每日回响，展开周日的计划，查看周一的验证结果"></a>
</p>

**[观看每日回响手机竖屏实录 · 36 秒](https://bearea.github.io/Glean/?tour=echo&lang=zh&view=phone)**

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
