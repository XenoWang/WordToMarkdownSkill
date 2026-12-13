# ToMarkdownSkill

`requirements-to-markdown` 是一个给 AI 编程助手使用的文档转换技能。它把产品需求文档（PRD）和功能规格说明书（FS）转成 Markdown，保留原文章节，并为每个工作项生成一份可以单独交给 AI 的文件。适合需求评审、开发前澄清规则和按功能准备验收用例。

[快速开始](#快速开始) · [同类工具对比](#同类工具对比) · [命令行用法](#命令行用法) · [实测与限制](#实测与限制) · [构建安装包](#构建独立安装包)

## 一个工作项里能读到什么

假设一份几百页的 FS 里，`REQ-202 导出` 只写了“退款成功率详见第 8 章”。在核实引用后，负责导出的开发人员可以把这个工作项的单文件版发给 AI。即使 AI 无法打开相对链接，也能读到下面的要求。

| 原文位置 | 带入工作项的内容 |
| --- | --- |
| 第 1 章「订单管理」章首 | 本章所有操作仅管理员可用 |
| REQ-202「导出」 | 导出退款成功率 |
| 第 8 章指标表「退款成功率」行 | 分母按有效申请号去重 |
| 同表表注 | 排除测试单，分母为零时显示 `—` |

同表里的“支付率”有自己的分母，拆项时只摘录匹配的指标行。若表中有商户和平台两种退款成功率，正文却没指明适用对象，就要把两条候选列为待确认。[查看示例对应的验收用例](tests/test_requirements_to_markdown.py)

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

## 同类工具对比

如果目标是把一批不同格式的文件转为 Markdown，通用转换工具通常更直接。如果下游还要判断某个功能采用哪条规则、证据在哪里、哪些条件有争议，本技能把这些判断放到工作项里。下表依据各项目官方文档比较典型用法，未对转换速度或准确率进行横向测试。

| 工具 | 推荐使用场景 | 处理 PRD、FS 时，本技能提供的便利 |
| --- | --- | --- |
| MarkItDown | 把 Word、Excel、PDF、网页等多种资料统一转成便于模型阅读的 Markdown。[项目说明](https://github.com/microsoft/markitdown) | 按需求编号或功能组织材料，同时输出章节版和单文件版，减少把一个功能的依赖手工拼到一起的工作。 |
| Pandoc | 在文档格式间转换，按选项接受、拒绝或保留 Word 修订。[修订选项](https://pandoc.org/MANUAL.html#option--track-changes) | 将未决修改的前后文本、批注原文、回复和状态关联到所指条款或表格位置，便于判断哪些规则仍在讨论。 |
| Docling | 按文档层级和分词预算切片，跨片保留表头，用于检索或入库。[分片说明](https://docling-project.github.io/docling/concepts/chunking/) | 以工作项组织上下文，再为回验生成短片段。每个片段都有来源和核验状态，能查出哪些条款尚未覆盖、哪些需要复核。 |
| MinerU | 处理扫描件和含复杂版面、公式、表格、图片的文档，输出 Markdown 或 JSON。[项目说明](https://github.com/opendatalab/MinerU) | 将图中规则、可核实的原型行为与 FS 条款放在同一工作项里，记录冲突来源和采用依据。 |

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

`review` 生成队列，`packet` 按序号取出一包。模型核验由宿主调度。为减少长文中段漏读和切分处的语义丢失，队列按模块和预算分包，相邻包保留重叠上下文。每包交给一个独立的只读 Agent，只对核心单元提交回执。

| 参数 | 默认值 | 作用 |
| --- | ---: | --- |
| `--shallow` | 6,500 | 高匹配、低风险片段的单包预算 |
| `--deep` | 4,200 | 低匹配、关键差异或复杂证据的单包预算 |
| `--overlap` | 240 | 前后各自可携带的上下文预算 |
| `--threshold` | 0.96 | 文字匹配度低于该值时进入深验 |

默认按 UTF-8 字节数保守估算 token 预算。若 `doctor` 只提示缺少 `custom_tokenizer`，默认流程可直接使用。需要按模型分词表计数时，安装可选的 `tokenizers`，向 `review` 传入 `--tokenizer` 和本地 `tokenizer.json` 路径。

即使整段高度相似，数字、单位、否定词或引用目标变化也会触发深验。例如“不得导出”少了一个“不”，仍要回查原文。深验时先查看对应原件，再与 Markdown 逐条比对。

将 Agent 的真实回执保存为 `answers/<packet>.json`，文件名用包内的 `packet` 哈希值。也可以用 JSONL，每行一份回执。[回执格式与升级方法](.agents/skills/requirements-to-markdown/references/review.md)

```bat
"%reqPython%" -B -X utf8 "%entry%" report "%job%\final" --queue "%job%\review" --answers "%job%\answers" --out "%job%\report"
```

尚无回执时可省略 `--answers` 和它的目录参数，未核验的包会显示为 `PENDING`。浅验中出现 `ESCALATE` 时，沿用原快照，给 `review` 加上 `--promote "%job%\report\summary.json"` 并指定新队列目录。

转写是否忠实与业务口径是否确定分别记录。即使转写通过，也要留意 `open_evidence` 中的未决项。

## 实测与限制

项目曾用 3 份 14–17 MB 的公开 Word 原件做验收。其中一份 [3GPP TS 23.502 V18.13.0](https://portal.3gpp.org/desktopmodules/Specifications/SpecificationDetails.aspx?specificationId=3145) 为 16.90 MB，经本机 Word 导出为 933 页。自动检查覆盖变更表的 2,519 条数据行，逐行核对 Markdown 和对应章节回验包是否保留八列字段名。[真实文档用例](tests/test_published_documents.py)

三份文档共生成 16,375 个回验包。独立 Agent 从中抽查了 5 包的 12 个核心单元，11 个通过，1 个流程图 OCR 单元出现字段漏字和步骤错序。这个抽样范围很小，无法据此推算整份文档的准确率。

涉及箭头方向、分支先后或精确字段名时，应对照原图或内嵌对象确认。大工作项也可能超过模型的单次输入预算，可按回验包分段阅读。

## 构建独立安装包

在仓库根目录运行 `python tools/build_skill.py`，生成 `dist/requirements-to-markdown.zip`。构建只依赖 Python 标准库，Git 忽略发布产物。支持导入的客户端可以直接选择 ZIP，手工部署时复制完整的 `requirements-to-markdown/` 目录，在目标环境将 `reqSkill` 指向该目录，再按上文安装依赖并运行 `doctor`。[宿主适配说明](.agents/skills/requirements-to-markdown/references/harness.md)
