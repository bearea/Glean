# 一份资料库，换个 Agent 接着做

[English](agents.md)

## 先试三条记录，不用服务器

在运行 Agent 的 macOS 或 Linux 电脑上准备 Python 3.12 和带 npx 的 Node.js。只装一个客户端时，把命令中的目标改为 `-a codex` 或 `-a claude-code`。装好后新开会话。

```sh
npx -y skills@1.12.2 add bearea/Glean -g -a codex claude-code --skill glean-notebook glean-sync -y
skills="$HOME/.agents/skills"
book="$skills/glean-notebook"
cli="$book/scripts/glean.py"
batch="$skills/glean-sync/examples/launch.jsonl"
python3 "$book/scripts/sync.py" "$batch" --source meeting --source codex --source email
```

预览应列出三条虚构笔记，不会联网。预览会打印正文，别让日志收集它。下面的命令在同一个终端里运行。

## 连接自己的 Glean

先启动服务器。在设置 → Glean 访问密钥里创建只读密钥。远程部署时把地址换成可信的 HTTPS 地址。只在终端隐藏提示处输入密钥。每个客户端使用独立配置文件，文件以 0600 权限明文保存。让 Agent 使用对应的配置路径。模型密钥留在服务端。

```sh
export GLEAN_CLI_CONFIG="$HOME/.config/glean-reader/credentials.json"
python3 "$cli" auth configure --base-url http://127.0.0.1:8787
python3 "$cli" auth status
```

## 写入测试库，再切回只读

先在「模型与服务」配置文本模型，以便导入后完成摘要。用同一账号另建一把有导入权限的密钥。写入可能触发付费处理，内容可能发给已配置的服务商。再次核对地址。只想离线体验可跳过后续联网步骤。

```sh
(
  export GLEAN_CLI_CONFIG="$HOME/.config/glean-writer/credentials.json"
  python3 "$cli" auth configure --base-url http://127.0.0.1:8787 &&
  python3 "$cli" import capabilities &&
  python3 "$book/scripts/sync.py" "$batch" --source meeting --source codex --source email --apply --wait
)
python3 "$cli" scope --date-from 2025-05-04 --date-to 2025-05-05
```

复制 scope_id，用 `python3 "$cli" search offline --scope SCOPE_ID` 查找，再用 `python3 "$cli" read EVIDENCE_ID --before 1 --after 1` 读上下文。查询范围只限制本次查询，只读密钥能访问该账号的资料库。

> 请用 glean-notebook 先只对照 5 月 4 日会议和 5 日 Codex 的记录，再加入 Maya 的邮件。每条结论给出来源、日期和原话。复测还要催谁？发布有人批准吗？

第一次只能确认单测，第二次知道 20 条全部同步。两次都缺发版批准。换到 Claude Code 新会话，用同一资料库继续找审批依据。声称查全时要翻完 scan 的所有页，直到 scan_complete。来源缺失就标出缺口。

## 把本次开发留给下个会话

连好资料库后，在 Codex 里输入下列指令。用自己的项目名替换示例。先给 Agent 明确范围，读取时用只读配置，确认写入时才给它导入配置。不要把访问密钥粘贴到对话里。

> $glean-notebook 查 Glean 项目最近两周关于图文导入的原话和未决问题。对照当前仓库的测试，列出已经解决和仍缺证据的地方。先别改代码。

> $glean-sync 只整理这次会话里已经确认的决定、放弃整目录上传的原因、实际运行的测试和没验过的场景。保留提交号（如果有），别带源码、日志和私有路径。先离线预览，等我确认。

> 确认把刚才这份预览写入指定测试库。返回记录编号，再读回来，核对为什么不能把整个目录打包。

在 Claude Code 的新会话里使用同一资料库，另配一把只读密钥。

> /glean-notebook 查上次图文导入留下的记录。对照 server/tests/test_rich_documents.py 里 private.png 的测试，解释为什么不能直接上传整个图片目录。找不到当时的理由就把推断单列出来。

检查点是新会话能给出 Glean 里的原文和当前测试文件，两者分开标明。只看到代码时不能声称找到了历史决定。

## 把图文教程连同原图一起存进去

随技能附一篇带一张截图的虚构示例。换成自己的教程时，在对应步骤下写 `![重连后的队列](images/queue.png)`。用单独文件夹，文件名用简单的 PNG、JPEG 或 WebP。先核对正文、授权、画面隐私及元数据。缺图或引用远程图片会停止。下面第一段只在本地打包，检查清单后再运行第二段。

```sh
python3 "$book/scripts/illustrate.py" "$book/examples/review.md" review.zip
```

```sh
(
  export GLEAN_CLI_CONFIG="$HOME/.config/glean-writer/credentials.json"
  python3 "$cli" import illustrated review.zip --id demo-review-01 --wait &&
  python3 "$cli" import status --illustrated-id demo-review-01
)
```

检查 import_complete 和 image_coverage.complete，打开笔记核对图片位置。可让 Agent 翻译图注并保留界面按钮原名。需要搜索的文字写进正文。

## 定时任务只接你选的来源

在自己的调度器中使用下面的提示词，按资料库时区运行。技能按需执行，连接器、各来源的同步进度和调度由外部任务管理。

> 18:30，预览 Beta 项目各来源上次成功以来的新材料。只用选中的 Codex 或 Claude 工作结论、我收藏的 Chrome 摘录、指定 OA 单据、标记邮件和我手动转交的短信。留下负责人、事件时间、结果与来源编号。排除密钥、验证码、签名和无关人员。等我确认再写。只推进已成功导入来源的进度。

> 09:00，阅读昨天的每日回响，对照未决事项和新证据。给出处，标出缺失的日期，只报上次回顾以来的变化，建议今天追问一句什么。没有回响就查原始笔记。不要联系任何人。

生成回响需要文本模型，定时生成和跨日跟进分别开启。示例是历史日期，要按日期范围查。自己的批次按[同步格式](../server/skills/glean-sync/SKILL.md)准备。重试保持编号与内容不变，冲突时停止。批次中途失败，前面成功的笔记仍会保留。
