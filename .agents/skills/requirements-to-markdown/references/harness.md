# 宿主适配

## 如何找到入口

本技能目录名为 `requirements-to-markdown`。完整目录中应有 `SKILL.md`、`requirements.txt`、`scripts/` 和 `references/`。使用实际加载位置，优先采用宿主给出的技能资源目录。

| 宿主 | 使用入口 | 工作区内的资源 |
|---|---|---|
| Qoder CLI 或 IDE | 在已信任的项目根打开，使用 `/requirements-to-markdown`。已有 CLI 会话可用 `/skills reload` 刷新 | 本项目的 `.qoder/skills/requirements-to-markdown/SKILL.md` 指向共享技能。单独部署时将完整目录放入目标项目的 `.qoder/skills/`。[CLI 文档](https://docs.qoder.com/cli/Skills) · [IDE 文档](https://docs.qoder.com/extensions/skills) |
| 支持上传技能的 Qoder 客户端 | 在技能管理中导入完整 ZIP，选中已安装的技能 | 使用导入后完整目录内的文件。若同名用户技能遮住项目版本，查看实际来源。[Qoder 导入说明](https://docs.qoder.com/qoder/skills) |
| DeepSeek Harness | 在项目根打开，输入 `/requirements-to-markdown`，以目录型 `resourceBase.path` 为准 | 支持项目 `.agents/skills/`，原生 `.dsh/skills/` 中的同名条目优先。无 Git 根时从当前工作目录发现，项目外使用可将完整目录放入用户的 `.dsh/skills/`。[发现规则](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/subsystems/skills.md) |
| Codex 与其他 Agent Skills 宿主 | 使用已发现的技能或明确指定完整 `SKILL.md` | 在宿主支持的技能目录放入完整文件夹。只支持命令行的宿主按 [运行方式](operations.md) 调用同一 Python 入口。 |

若加载的是独立包，直接使用包内资源。若加载的是项目转接入口，先读取它指向的主文件。脚本目录和输入目录分别定位。宿主在远端或容器运行时，检查那一侧的 Python、可访问文件和可用工具。

从源码生成安装包时，在项目根目录运行 `python tools/build_skill.py`。构建只依赖 Python 标准库，输出为本地的 `dist/requirements-to-markdown.zip`。项目入口可直接使用源码。发布到支持上传的客户端时选择这个 ZIP。

通过 Qoder SDK 接入时，调用方需在已授权的设置来源中包含 `project` 才能发现项目技能。检查工具可用性和技能列表时，沿用当前宿主的信任与权限设置。[Qoder SDK 技能说明](https://docs.qoder.com/cli/sdk/skills)

## 用当前宿主的能力完成工作

- **执行环境**　确认脚本可执行、原件可读、输出位置可写。按 `doctor` 的 `skill_root` 和 `python` 确认调用版本。受限内网使用已有环境或获准的内部包源。脚本执行受限时，说明受阻阶段和缺少的工具。
- **浏览器**　Figma 使用宿主提供且获准的内置浏览器。仅有网页搜索或普通 HTTP 读取时保留原链接，列出未核实的页面、状态和工作项。已在同一原件上取得的观察，可通过版本匹配的编排文件继续使用。
- **独立回验**　Qoder 在提供 `Agent` 的会话中选择具备所需只读能力的独立子任务。DeepSeek Harness 在提供独立 `subagent` 的会话中采用新上下文。先确认子任务能够读取证据，避免继承整个长对话。其他宿主可使用等价的独立只读会话。按照 [回验协议](review.md) 逐包交付。[Qoder 子任务](https://docs.qoder.com/cli/subagent) · [DeepSeek 子任务](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/subsystems/subagent.md)
- **跨宿主接续**　携带完整转换快照、对应队列、已完成回执和可访问的原件。只移交本次授权范围内的材料。原文或输出改变后按新快照重新分片。缺少独立会话时保留待验状态，缺少图像输入时记录具体受阻的图和页面。禁止用同一长对话自评冒充独立 Agent。
