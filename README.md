# ToMarkdownSkill

**把长篇 PRD、FS 拆成能单独交给 AI 的工作项，带上适用的权限、数据口径和例外，并标出哪些条款还没核实。**

`requirements-to-markdown` 把 Word、PDF 格式的产品需求文档（PRD）、功能规格说明书（FS）和配套 Excel 整理成 Markdown。评审时沿原章节查证，开发时只拿走一个功能，验收时逐条对照原件。

[快速开始](#快速开始) · [工作项示例](#一个工作项里能读到什么) · [长文漏读](#长文档为什么容易漏读) · [同类工具对比](#同类工具对比) · [正确率与实测](#实测与限制) · [命令行用法](#命令行用法) · [构建安装包](#构建独立安装包)

> 项目曾将一份 **933 页**的技术规格转成 Markdown，逐行核对了 **2,519 行**变更记录的表头。独立抽查还发现一处流程图先后顺序识别错误。[查看实测范围和失败案例](#实测与限制)

## 一个工作项里能读到什么

假设要给 `REQ-202 导出` 写验收用例，功能正文只有一句“退款成功率详见第 8 章”。只读这一段，能确认导出字段的名字。要判断导出的数值对不对，还得找到下面几处依据。

| 验收时要回答的问题 | 原文依据 | 整理后可以据此检查什么 |
| --- | --- | --- |
| 谁能导出？ | 第 1 章章首规定本章所有操作仅管理员可用 | 非管理员也要测，不能只测导出成功 |
| 同一申请重试算几次？ | 第 8 章“退款成功率”这一行规定分母按有效申请号去重 | 同一申请号出现两次，分母只加一 |
| 测试订单算不算？ | 指标表下方的表注要求排除测试单 | 统计前排除测试单 |
| 没有有效申请时显示什么？ | 同一条表注规定分母为零显示 `—` | 导出值应为 `—`，填 `0%` 也算错 |

例如，输入三条有效记录 `A、A、B` 和一条测试单 `C`，按上述规则分母应为 **2**。如果原件没有说明分子怎么算，仍需追问，不能仅凭指标名补出完整公式。

核实引用后，这些依据会随 `standalone/` 下的导出工作项一起交付。相邻的“支付率”用另一套分母，不会因为在同一张表就一并套用。若正文写“第 8 章”而超链接跳到第 9 章，保留两处线索，标为待确认。[查看跨章引用和错链用例](tests/test_requirements_to_markdown.py)

## 长文档为什么容易漏读

**上下文窗口的大小决定了模型一次能接收多少内容。即使整本规格书都放得下，模型也可能漏用其中一行表注。** 排查团队常说的“注意力偏移”时，先分清是哪一步漏了信息。

- **证据没进来。** 按固定长度切片，最后一行指标和下一段表注可能被分开。只搜“退款成功率”，写着“以上均排除测试单”的表注也可能没被选中。Agent 拿到的材料里已经缺了一条规则。
- **证据在中间，却没用上。** 即使问题和答案都没变，只把相关条款从开头或末尾移到长文中间，部分模型在多文档问答和检索任务中的正确率就会下降。[Lost in the Middle](https://aclanthology.org/2024.tacl-1.9/)
- **找到了关键词，仍要连起多条规则。** 从“导出”追到“退款成功率”，再找到“有效申请号”和表注，需要跨几处合并信息。长上下文研究发现，单点检索做得好的模型，在多步追踪、汇总以及问题与证据用词不同时仍会漏掉信息。[RULER](https://arxiv.org/abs/2404.06654) · [NoLiMa](https://arxiv.org/abs/2502.05167)
- **复查沿用了第一次的遗漏。** 如果第二轮只读第一轮的摘要，漏掉的表注依然不可见。两次回答一致，也无法证明查过原表。

### 怎样让 Agent 一次只核对一组相关条件

**工作项决定一个功能需要读什么。** 脚本先在本地清点原件、章节、表格、附件和引用。Agent 按需求编号或独立验收边界确认工作项，补入适用的上级规则、远处的定义行与表注。交给开发者的单文件保留这组内容，无需让模型在几百页里反复找同一批证据。

**回验包决定一次核对多少。** 回验指拿转换结果逐条对照原件。一个工作项本身也可能很长，脚本先按章节或工作项分组，再按 token 预算拆成小包。每包都带上来源位置和实际写出的 Markdown。同一模块内，切点左右保留一段只供理解的上下文（overlap）。Agent 只核对本包的核心内容，防止把重叠文字重复计入验收。

| 容易漏掉的地方 | 回验时怎么处理 |
| --- | --- |
| “允许导出”在上一段，“冻结账户除外”在下一段 | 相邻片段可带入彼此的上下文。相隔几十页的定义通过工作项引用补入 |
| 表格跨了几十页，只看到一行数字 | 每行带上列名和原件位置。过宽的表格可按列拆开，让字段名和值一起出现 |
| 大段正文相同，只有金额、单位或否定词变化 | 浅验逐项检查普通正文是否漏段、串项。关键差异、引用、未决修订和图中规则进入深验，先查原件再看输出 |
| 同一个长对话连续复查，最后只说“整体没问题” | 宿主为每包安排独立只读上下文，逐项提交摘录和证据。未收到回执的包保留 `PENDING`，浅验疑点可升级 |

### 为什么匹配度超过 99% 仍然会判错

假设应写入的一段文字有 1,000 个字符，实际文件只漏了一个“不”，把“不允许导出”变成了“允许导出”。按脚本的[连续三字符匹配算法](.agents/skills/requirements-to-markdown/scripts/review.py)，原来的 998 个片段中至少还有 995 个能匹配。输出有 997 个片段，得分至少为 `2 × 995 ÷ (998 + 997)`，仍超过 **99.7%**。权限含义却完全反了。

**默认的 `0.96` 是分配回验任务的阈值，不能当成 96% 的正确率。** 上例会触发否定词差异，进入深验，汇总时该单元会判为 `FAIL`。如果在第一次提取时就漏掉了“不”，两个文本可能完全一致。这也是深验要回到 Word 原文、PDF 页图或原始单元格的原因。[回验协议](.agents/skills/requirements-to-markdown/references/review.md)

## 同类工具对比

同样要回答“没有有效申请时，退款成功率应该导出什么”，三种做法需要核对的地方不同。

- **整份 Markdown 交给 Agent**，原文都在时，仍要检查它能否找到远处的表注，把 `—` 和 `0%` 区分开。
- **先切块再检索**，可以缩小阅读范围。若只命中指标行，要另查表头和表注是否也被取回。
- **本技能按工作项交付**，把已核实的指标行、表注和原文位置放在一起。测试人员可以直接据此断言导出值应为 `—`，下一个 Agent 也能沿同一出处复查。

只要一份可搜索的 Markdown 时，通用转换器通常更省事。下表比较各工具官方文档中的典型用法。各工具都可以扩展或组合使用。

| 工具和适合的任务 | 处理长篇需求时，还要解决什么 | 本技能为评审多做的一步 |
| --- | --- | --- |
| [MarkItDown](https://github.com/microsoft/markitdown) 将多种格式转成保留标题、列表、表格和链接的 Markdown | 一章写了新建、审批和导出，如何只把导出交给开发？ | 沿用需求编号，无编号时按可独立验收的功能拆分。共享字段可以复用，其他功能的正文留在原章节 |
| [Pandoc](https://pandoc.org/MANUAL.html#option--track-changes) 转换格式，并选择如何处理 Word 修订 | “限额 5 万改为 10 万”还在讨论，哪一版能当验收标准？ | 把修订前后文本、批注、回复和状态关联到条款。实质修改尚未确认时，保留分歧供评审 |
| [MinerU](https://github.com/opendatalab/MinerU) 解析复杂 PDF、表格和扫描件，提供页与内容块定位 | 两个相邻的需求，一个完全符合，一个部分符合，怎么防止把结论贴到另一条需求上？ | 在回验包中一并提供行内容、列名和原件位置，能按需求编号核对符合度和供应商说明分别属于哪一列 |
| [PaddleOCR PP-StructureV3](https://www.paddleocr.ai/latest/en/version3.x/pipeline_usage/PP-StructureV3.html) 识别版面、表格、公式和多栏阅读顺序 | 图里的“通过”和“驳回”都识别出来了，各自指向哪一步？ | 保留原图定位，要求按起点、条件、箭头和落点核对。无法确认方向时把缺口留在对应工作项 |
| [Docling](https://docling-project.github.io/docling/concepts/chunking/) 按层级和 token 预算分片，跨片重复表头 | 能看懂本行，但适用人群和去重条件写在另一章，怎么办？ | 在分包前沿引用补全适用条件，单文件带上已确认的定义行和表注。原文与跳转目标冲突时保留双方依据 |
| [Unstructured](https://docs.unstructured.io/open-source/core-functionality/chunking) 按标题或文档元素分块，并可设置重叠 | 分成几百块以后，怎么知道哪些块已被检查，哪些只是前后文？ | 区分核心内容与重叠部分，核对每包回执是否漏项或重复。汇总时列出失败、待验和需要升级的内容 |
| [OpenAI File Search](https://developers.openai.com/api/docs/guides/tools-file-search/) 按语义和关键词检索文件，按需限制返回结果数 | 每次提问命中的片段可能不同，如何把评审依据稳定地交给下一位同事？ | 把确认过的依据写进可独立传递的 Markdown。指标定义变更时，可以从反向引用查找受影响的功能 |

### 多个来源放在一起时

- **同名指标不一定共用。** 对混放的 PRD、FS 和附件先划定业务范围，归属不明的附件暂不引用。例如销售端的“退款成功率”不能直接套给商户端。
- **Word 里可能只看到 Excel 的前十行。** 能拿到内嵌 Excel 时，另取工作表、公式和文件中已有的缓存值。核对时可以回到具体单元格，交付时只带与功能有关的部分。
- **需求、规格和原型可能互相矛盾。** 对同版本、同条件的条款，默认 FS 优先，顺序可改。Figma 只跟随该功能可见的交互，评论作为旁证。同级来源冲突时保留待确认项。
- **改版后旧结论可能失效。** 回执绑定具体版本和片段。汇总时核对快照、输出和回执，防止把上版已通过的结论直接计入改过的条款。

分包能控制单次阅读量，全量回验会增加调用次数和总耗时。按项目权限，Agent 可能还要打开原图、工作簿或原型。只需要快速浏览时，可以先运行 `convert` 查索引，再选择关键工作项回验。

## 实测与限制

**目前能量化的是指定原件的文字保留、表头关联和抽查结果。** 还没有在同一批企业 PRD、FS 上，用相同模型和相同问题对比整文直读、通用转换器与本技能的最终答题正确率。下列数字来自 2026 年 12 月 13 日的项目验收。

### 十几 MB 的 Word 里面有多少内容

| 公开 Word 样本 | 文件大小 | Word 导出页数 | 段落数（含表格） | 浅验包 / 深验包 |
| --- | ---: | ---: | ---: | ---: |
| [3GPP TS 23.502 V18.13.0](https://portal.3gpp.org/desktopmodules/Specifications/SpecificationDetails.aspx?specificationId=3145) | 16.90 MB | 933 | 37,912 | 10,324 / 5,371 |
| [新西兰环境部评估报告](https://environment.govt.nz/publications/evidence-priorities-report/) | 15.63 MB | 23 | 237 | 183 / 158 |
| [英国 Salford Priors 地方议会申请表](https://salfordpriors.gov.uk/meetings/february-parish-council-meeting/) | 14.21 MB | 23 | 983 | 184 / 155 |

3GPP 规格约有 **272 万个字符**，另外两份文件中，图片等媒体占压缩后文件大小的 **99% 以上**。只看 MB 数很难估算阅读量。文字多的规格重点检查跨章规则和长表，图多的文档还要安排原图核对。队列包含原章节、链接版和单文件版，同一条款可能出现在多个视图里。

### 正确率怎么看

这次验收先用 SHA-256 确认原件版本。对 Word，验收程序独立读取文档内部的 XML，取出原文，与实际写出的 Markdown 比对。文字比对会规范化字符并忽略空白。下面每一行只表示该项检查的结果。[查看真实文档验收代码](tests/test_published_documents.py)

| 核对对象 | 历史结果 | 具体检查了什么 |
| --- | ---: | --- |
| 3GPP 规格和新西兰报告的非空顶层段落 | 13,931 / 13,931 | 在对应段落位置找到原文。英国表单含文本框，未计入这项统计 |
| 三份 Word 表格的非空单元格 | 23,169 / 23,169 | 在对应行按原顺序找到文字。空列位置另查重点行 |
| 3GPP 变更表的数据行 | 2,519 / 2,519 | 每行在 Markdown 和章节回验包中都带有正确的八列字段名 |
| [圣迭戈市 127 页采购 PDF](https://www.sandiego.gov/sites/default/files/2025-01/10090138-b-24.pdf#page=102) 的指定需求 | 4 / 4 | 按第 102–103 页的四个编号查列归属。例如 4.05“表格导出”完全符合，4.09“锁定输出”部分符合，供应商说明另列 |
| 三份 Word 的独立 Agent 抽查 | 11 / 12 | 12 个核心单元中 11 个通过，1 个流程图 OCR 单元失败 |

**为什么不能把 11 / 12 报成全文正确率？** 这 12 个单元来自选定的 5 个包，样本内通过率约 **91.7%**。按三份 Word 的回验包数计算，抽查覆盖 **5 / 16,375**（约 **0.031%**），余下 **16,370** 个包当时未做逐包回验。抽查特意选了长表末行、例外和流程图等位置，结果无法代表全文。

### 独立复查找到了哪些问题

- **文字都在，列名却错了。** 早期一轮 25 个自动用例全部通过后，独立 Agent 仍发现 3GPP 长表的合并总标题遮住了真实列名。只核对数字，很难知道某个值属于哪一列。修正后，验收增加了上表所列的 2,519 行表头检查。
- **流程图可定位，步骤仍可能读反。** 规格图 4.15.3.2.9-1 的 OCR 漏了字段里的下划线和字母，还把第 7 步排在第 6 步前。该单元判为失败，需回到原图和内嵌 Visio 确认。图中规则仅凭识别出的文字无法验收。

### 怎样判断自己的批次能否交付

先从原件列出必须答对的问题，再用工作项逐一作答并核对出处。以上面的退款导出为例，分别检查权限、去重、排除测试单和零分母显示。即使四项都对，仍要单列原件没有定义的分子。

查看 `report/summary.json` 时，先读 `packets` 和 `agent_counts`，确认总包数和待验数。再看 `items` 找到目标工作项，结合 `open_evidence`、`issues` 和 `results.jsonl` 判断缺口。转写准确的条款也可能仍在等业务方定稿。

## 快速开始

### 1. 准备环境

使用源码时，在包含 `.agents/` 的仓库根目录打开终端，无需先打包。独立安装请先看[安装包说明](#构建独立安装包)。

需要 **Python 3.11 或更高版本**。按系统选择下面一组命令。已有可用环境时，跳过创建虚拟环境的步骤，直接把 `reqPython` 指向所用解释器。

**Windows 命令提示符（CMD）**

```bat
python -m venv .venv
set "reqPython=%CD%\.venv\Scripts\python.exe"
set "reqSkill=%CD%\.agents\skills\requirements-to-markdown"
set "entry=%reqSkill%\scripts\convert.py"
"%reqPython%" -m pip install -r "%reqSkill%\requirements.txt"
"%reqPython%" -B -X utf8 "%entry%" doctor
```

`doctor` 会列出当前解释器、技能目录、已安装的依赖和缺失组件。Windows 上的 Python 可直接调用本机 Word、Excel 和系统 OCR，无需 PowerShell。内网环境可从获准的内部源或离线安装包准备依赖。

**macOS / Linux**

```sh
python3 -m venv .venv
reqPython="$PWD/.venv/bin/python"
reqSkill="$PWD/.agents/skills/requirements-to-markdown"
entry="$reqSkill/scripts/convert.py"
"$reqPython" -m pip install -r "$reqSkill/requirements.txt"
"$reqPython" -B -X utf8 "$entry" doctor
```

### 2. 放入需求文档

可以传入单个文件，也可以把同一业务范围的资料放在一个目录里。目录模式只扫描第一层。文件名带上 `PRD`、`FS` 和版本号，方便识别来源。

```text
input/
└── orders/
    ├── 订单PRD-V3.docx
    ├── 订单FS-V3.pdf
    └── 指标口径.xlsx
```

- **Word** 支持 `.docx`，保留修订前后文本、批注及回复。旧版 `.doc` 会列入不支持的文件清单。
- **PDF** 支持文字、扫描和混合页面。识别文字会保留原页或图像位置，便于核对。
- **Excel** 可读取内嵌工作簿和配套的 `.xlsx`、`.xlsm`、`.xls`，对可解析的工作表分别记录公式、已有缓存值和数字格式。旧版 `.xls` 的兼容转换需要本机 Excel。Word 中的预览区域可能只展示几行，核对时要区分页面所示范围和实际工作表。只有预览图时，图外的数据仍需补充原件。

若一个目录混放了多份 PRD，先核对每个 FS 和附件的归属。归属不清的文件标为“待归属”，防止其他项目的同名指标混入。

### 3. 在 AI 助手里调用

在项目根目录打开工作区，选择技能后发送任务。按宿主选择入口即可。

| 宿主 | 调用方式 |
| --- | --- |
| Codex CLI / IDE 扩展 | 输入 `$requirements-to-markdown`，或从 `/skills` 选择。[官方说明](https://developers.openai.com/codex/skills/) |
| Qoder CLI / IDE | 输入 `/requirements-to-markdown`。项目入口位于 `.qoder/skills/`，CLI 已打开时可用 `/skills reload` 刷新。[CLI](https://docs.qoder.com/cli/Skills) · [IDE](https://docs.qoder.com/extensions/skills) |
| DeepSeek Harness | 在项目根目录输入 `/requirements-to-markdown`。可直接发现 `.agents/skills/` 中的共享技能。[发现规则](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/subsystems/skills.md) · [调用方式](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/client/ui-skill/README.md) |
| 其他支持 Agent Skills 的工具 | 将完整技能目录放进宿主的技能目录，或指定 [SKILL.md](.agents/skills/requirements-to-markdown/SKILL.md) 并授予任务需要的文件和执行权限。 |

**可直接复制的任务示例**

```text
把工作区 input/orders 里的 PRD、FS 和 Excel 转成 Markdown，结果放到 outputs/orders-v1。
按需求编号拆分，没有编号时按可独立验收的功能拆分。
先核对 REQ-202 导出，带上权限、指标定义、相关表行、脚注和例外。
若文字写的章号和超链接目标不一致，列出两处来源。
用独立 Agent 回验这个工作项，给我索引、单文件版、已核验范围和待确认项。
```

Python 脚本处理本地文件。AI 助手负责判断业务边界、核对图片和调度独立回验，能访问哪些文档和网站取决于宿主权限。涉及 Figma 时，使用已获准的内置浏览器查看相关画框、弹层和异常状态，评论单列为旁证。遇到权限或工具限制时，结果中会保留链接和受影响的待核项。

### 4. 选择要交付的文件

先打开本次转换目录中的 **`index.md`**，按需求编号或标题找工作项。自动推定的拆分边界会标注为待核。

| 想做什么 | 打开哪个文件 |
| --- | --- |
| 本地查阅原文和上下游引用 | `chapters/` 按原章节保留内容，`work-items/` 提供带链接的工作项 |
| 查询某个指标的变更会影响哪些功能 | 在 `blocks.jsonl` 找到定义块的 ID，再查 `manifest.json` 中的 `reverse` 和 `work_items` |
| 只上传一个功能给聊天 AI | 从索引点「单文件」，取 `standalone/` 下的对应 Markdown。已确认的引用正文会随文件带入 |
| 核对图片、表格和原始附件 | 查看 `assets/`，单文件里会标明证据位置。需要看图时一并提供对应原图 |
| 查找缺失来源、未决修订和歧义 | 查看转换目录的 `verification.md` |
| 查看哪些片段已经由 Agent 核验 | 查看汇总目录的 `verification.md`、`summary.json` 和 `results.jsonl` |

## 命令行用法

在准备环境时使用的同一个终端里运行。以下两组命令任选一组，每次指定一个新的输出目录，避免覆盖已核验的结果。输入也可换成单个文件，如 `input/orders/订单FS-V3.pdf`。

**Windows CMD**

```bat
set "job=%CD%\outputs\orders-v1"
"%reqPython%" -B -X utf8 "%entry%" convert "%CD%\input\orders" --out "%job%\capture"
```

**macOS / Linux**

```sh
job="$PWD/outputs/orders-v1"
"$reqPython" -B -X utf8 "$entry" convert "$PWD/input/orders" --out "$job/capture" --no-office
```

打开 `outputs/orders-v1/capture/index.md` 即可阅读。桌面 Office 核对依赖 Windows 和本机 Office。受限环境可用 `--no-office` 跳过桌面核对，用 `--no-ocr` 跳过图像文字识别。转换目录的 `verification.md` 会列出需要补验的内容。

### 按业务规则重新编排（可选）

需要校正工作项、补充引用或录入图中规则时，把 `capture/config.json` 复制为 `outputs/orders-v1/decisions.json`，保留 `source_hashes`，再编辑副本。以下示例沿用 Windows CMD 变量，其他平台见[运行方式](.agents/skills/requirements-to-markdown/references/operations.md)。

同一版本、同一适用条件下的条款默认 **FS 优先，PRD 与 Figma 同级**。例如同版本下 FS 写审批时限为 5 天，PRD 写 10 天，工作项采用 5 天并保留两处出处。最高优先级来源仍有冲突，或条款涉及未接受的实质修订时，保留待确认状态。

默认的 `source_priority` 是 `[["FS"], ["PRD", "Figma"]]`。若该项目以 PRD 为准，可改为 `[["PRD"], ["FS"], ["Figma"]]`。脚本可识别简单的字段和值，复杂条款需在 `facts` 中指定候选值及原文块。手动指定 `items` 时需要提供完整工作项清单。[查看编排配置示例](.agents/skills/requirements-to-markdown/references/operations.md#工作项与视觉取证)

```bat
"%reqPython%" -B -X utf8 "%entry%" compose "%job%\capture" --config "%job%\decisions.json" --out "%job%\final"
```

`compose` 复用已提取的原件快照。若首次转换已经满足需要，跳过复制配置和编排两步，将后续命令中的 `final` 换成 `capture` 即可。

### 生成回验包并汇总

```bat
"%reqPython%" -B -X utf8 "%entry%" review "%job%\final" --out "%job%\review"
"%reqPython%" -B -X utf8 "%entry%" packet "%job%\review" --index 1
```

`review` 生成队列，`packet` 按序号取出一包。模型核验由宿主调度。每包使用独立的只读上下文，回执覆盖 `core` 中的全部单元。没有独立 Agent 时，先保留待验状态。

| 参数 | 默认值 | 作用 |
| --- | ---: | --- |
| `--shallow` | 6,500 | 高匹配、低风险片段的单包预算 |
| `--deep` | 4,200 | 低匹配、关键差异或复杂证据的单包预算 |
| `--overlap` | 240 | 前后各自可携带的上下文预算 |
| `--threshold` | 0.96 | 文字匹配度低于该值时进入深验 |

默认按 UTF-8 字节数保守估算 token 预算。若 `doctor` 只提示缺少 `custom_tokenizer`，默认流程可直接使用。需要按模型分词表计数时，安装可选的 `tokenizers`，向 `review` 传入 `--tokenizer` 和本地 `tokenizer.json` 路径。

包内预算包括回验说明、来源、Markdown 和重叠文字。选择预算时还要为宿主指令、原图及 Agent 的回复留出空间。单文件过长时，可沿索引按包阅读。

将 Agent 的真实回执保存为 `answers/<packet>.json`，文件名用包内的 `packet` 哈希值。也可以用 JSONL，每行一份回执。[回执格式与升级方法](.agents/skills/requirements-to-markdown/references/review.md)

```bat
"%reqPython%" -B -X utf8 "%entry%" report "%job%\final" --queue "%job%\review" --answers "%job%\answers" --out "%job%\report"
```

尚无回执时可省略 `--answers` 和它的目录参数，未核验的包会显示为 `PENDING`。浅验中出现 `ESCALATE` 时，沿用原快照，给 `review` 加上 `--promote "%job%\report\summary.json"` 并指定新队列目录。

## 构建独立安装包

在仓库根目录运行 `python tools/build_skill.py`，生成 `dist/requirements-to-markdown.zip`。构建只依赖 Python 标准库，Git 忽略发布产物。支持导入的客户端可以直接选择 ZIP，手工部署时复制完整的 `requirements-to-markdown/` 目录，在目标环境将 `reqSkill` 指向该目录，再按上文安装依赖并运行 `doctor`。[宿主适配说明](.agents/skills/requirements-to-markdown/references/harness.md)

## 许可证

本项目原创代码和文档采用 [MITNC-1.0（MIT + NO CLAUDE）](LICENSE)。独立安装包内的许可全文见 `references/LICENSE.md`。第三方依赖和待转换文档的权利归各自权利人所有。
