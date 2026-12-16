---
name: requirements-to-markdown
description: 将长篇 Word DOCX、PDF、扫描页中的 PRD 和 FS 转为章节与工作项 Markdown。支持同批 Excel、跨表更新记录追踪、修订批注、数据口径引用、Figma 和分片独立回验。
---

# 需求文档转 Markdown

这是 Qoder 项目入口。用文件读取工具打开 [工作区内的完整技能](../../../.agents/skills/requirements-to-markdown/SKILL.md)，依照其中的转换和回验流程执行。把该文件所在的目录当作技能根目录，脚本、依赖清单、引用文件都从那里解析。直接读取文件，避免再次调用同名斜杠命令。

若宿主只提供项目根目录，完整技能文件位于项目下的 `.agents/skills/requirements-to-markdown/SKILL.md`。若文件缺失或访问受限，说明缺少的路径。需要独立安装包时，在有完整源码的项目根目录运行 `python tools/build_skill.py`，使用生成的 `dist/requirements-to-markdown.zip`。
