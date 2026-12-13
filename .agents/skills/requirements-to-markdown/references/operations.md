# 运行方式

## 环境与快照

从 [宿主适配](harness.md) 确定完整技能目录。把下面的变量换为当前任务的绝对路径，`skillRoot` 为完整技能目录，`workspace` 为用户的工作区，`inputRoot` 为原件或目录，`job` 为本次输出父目录。输出子目录由脚本新建。用新目录发布下一版，避免覆盖人工修改或并发任务。

Windows 宿主优先直接启动 Python 可执行文件，并逐个传入脚本路径和参数。若宿主提供命令提示符，可以用下面的 CMD 示例。示例从项目根运行，原件目录和本次输出目录需按实际任务替换。独立安装时将 `skillRoot` 换成宿主提供的完整技能目录。已有指定解释器时直接指定 `py`。仅在需要重新编排且备好编排文件时执行 `compose`。

```bat
set "skillRoot=%CD%\.agents\skills\requirements-to-markdown"
set "py=%CD%\.venv\Scripts\python.exe"
if not exist "%py%" set "py=python"
set "entry=%skillRoot%\scripts\convert.py"
set "inputRoot=%CD%\input"
set "job=%CD%\outputs\job"
"%py%" -B -X utf8 "%entry%" doctor
"%py%" -B -X utf8 "%entry%" convert "%inputRoot%" --out "%job%\capture"
"%py%" -B -X utf8 "%entry%" compose "%job%\capture" --config "%job%\decisions.json" --out "%job%\final"
```

在 macOS、Linux 或容器的 POSIX shell 中，先设置实际的 `workspace`、`skillRoot`、`inputRoot` 和 `job`，再用同一套参数。

```sh
entry="$skillRoot/scripts/convert.py"
py="$workspace/.venv/bin/python"
if [ ! -x "$py" ]; then
    py=python3
fi
"$py" -B -X utf8 "$entry" doctor
"$py" -B -X utf8 "$entry" convert "$inputRoot" --out "$job/capture" --no-office
"$py" -B -X utf8 "$entry" compose "$job/capture" --config "$job/decisions.json" --out "$job/final"
```

- 先读取 `doctor` 返回的 JSON，核对 `python_supported`、`installed` 与 [requirements.txt](../requirements.txt) 的版本要求。按所需输入检查 `missing` 中的 `docx_xlsx` 和 `pdf`，再检查对应的 `ole`、`ocr`、`word_com`、`excel_com` 和 `windows_ocr`。只有传入自定义分词表时才需要 `tokenizers`。`doctor` 列出已注册的发行包，Office 实际调用、图像识别效果和宿主权限按本次执行结果记录。
- 迁移时复制完整技能包，并在目标机器复用可用的 Python 3.11+ 环境。依赖确实缺失时，使用已获准的内部包源或离线轮子在目标环境安装。安装前确认当前授权范围。脚本本身只访问本地文件，所需的联网 Agent 和浏览器由 harness 提供。
- Windows 上的 Office 辅助进程直接用 Python 和 pywin32 调用本机 Office。Word 导出版面及区域统计，存在审阅记录时另存原始状态、无标记和所有标记视图。Excel 读取工作表范围，抽取首尾行的显示值供核对。OCR 优先使用随 RapidOCR 安装的本机模型，记录识别文字、位置和置信度。模型不可用时，Windows 上通过 PyWinRT 调用系统 OCR。缺少组件或语言包时保留预览，明确列出待核内容。人工复核须按原图同时检查文字、数字和符号。原始公式和缓存取自工作簿内的 XML。对旧版内嵌 Excel 兼容转换的读数单独注明。独立旧版 Word `.doc` 记录为不支持。仅处理指定文件或目录第一层。
- 执行环境禁止桌面 Office 或 OCR 时可用 `--no-office`、`--no-ocr` 并记录缺口。扫描与混合页须结合原图复核。遇到 Office 调用失败、不可读附件或 OCR 受限，查看来源清单和图片，保留实际问题及其影响。
- `sources.jsonl` 保存原始块，`documents.json` 记录文件哈希、各区库存、工作表及图像。编排后在 `blocks.jsonl` 查找块 ID、位置、段落层级及原始值。在 `manifest.json` 按 ID 查正文与反向引用。通过宿主文件搜索、`rg -F` 或 Python 逐行查找 ID 或标题，分段读取大表。不要把整份 JSONL 放进模型上下文。
- 无需人工补充时直接回验首次快照。重新编排时以原快照的 `config.json` 为起点，保留 `source_hashes`，另存 UTF-8 JSON 到快照外。更换原件后重新清点源 ID。文件名、日期或编号接近只能作为检索线索。

## 工作项与视觉取证

下面的片段展示配置中的字段形状，实际使用须换成清单中的原文 ID。所有路径是当前批次文件名。未提供的字段使用自动判定。提供 `items` 时它是完整工作项清单，先从 `manifest.json` 复制现有项的 code、title、core、include，再逐项修正。可用 `headings` 将标题层级设置为 1 到 9，或用 0 撤销错误标题。设定 `references` 时列齐该来源的全部业务引用，保留可回查的依据。

```json
{
  "sources": {
    "订单FS.docx": {"role":"FS","scope":"订单","version":"V3","basis":"封面与 REQ-07"},
    "口径.xlsx": {"role":"Excel","scope":"订单","basis":"FS 8.2 明确引用同名附件"}
  },
  "source_priority": [["FS"],["PRD","Figma"]],
  "headings": {"Dexample-1":2},
  "references": {
    "Dexample-2":[{"to":["Dsheet-4","Dsheet-5"],"basis":"8.2 指标行及表注","quote":"退款成功率"}]
  },
  "items": [
    {"code":"REQ-07","title":"退款看板","core":["Dexample-1","Dexample-2"],"include":["Dsheet-4","Dsheet-5"]}
  ]
}
```

阶段内的工作要点如下。

- 检查所有功能章节与工作项的正反向关系。对单节多功能、跨节同功能和没有可靠标题的扫描文档，在配置中显式列出各项的原文块。共享段、表格、父级规则可多项复用。按需求编号及适用条件判断，避免按同号直接串项。没有归属依据的文件先独立保存。
- 核对指标适用人群、时间、分子分母、去重键、单位、舍入和例外。原文只提到章时，找出实际定义行、分组表头和表注。遇到同名候选并列、断链或原文所写章号与超链接不符，保存两方依据。未能确定的内容保留待确认。按章节原文始终保留各来源表述。
- 仅对同一版本和条件的同一条款适用来源优先级。默认 FS 优先，PRD 与 Figma 同级。配置数组可按项目或本批改序。脚本能识别简单的“字段名：值”。复杂表述在对应 item 增加 `facts`，例如 `[{"name":"审批时限","candidates":[{"block":"Dfs-3","value":"5 天"},{"block":"Dprd-7","value":"10 天"}]}]`。每个值须逐字见于该项的原文。最高组内不一致或涉及实质未决修订时保留分歧。Word 批注及其回复随锚点走，已解决讨论也单列。
- 通过 `documents.json` 的 Office 版面、原 Word/Excel 与 PDF 页图独立核对结构。逐表对比预览范围和实际工作簿、合并格、隐藏行、公式缓存以及跨页续表。页图需要检查阅读顺序、脚注、相邻两栏和连接箭头。标注批注原文、回复和审阅状态，特别关注整段拟删或跨段锚点。
- 图片按原图读取，保留一条记录对应的起点、动作、分支条件、异常及终点。把每条可定位的规则作为 `observations` 数组元素。示例为 `{"source":"Dexample-9","kind":"visual","text":"金额超过 500 元 → 复核，其他 → 放行","evidence":"图 3 右侧条件菱形与两条箭头","complete":true}`。只有本对象相关规则均已核实才写 complete。无法查看或只识别到部分文字时保持未核实。嵌入表的预览范围也可这样关联。
- Figma 仅通过 harness 内置浏览器打开原文指向的目标。遵循在用浏览器工具的内置浏览器入口、标记与移交规则。沿本工作项的可见原型交互检查弹层、跳转、返回和失败条件，记录起点、操作、落点、可见版本及访问时间。遇到登录或内网权限限制，保留链接并报告具体缺口。不要编辑设计、发布评论或调用未获准的外部服务。
- Figma 观察示例为 `{"source":"Dexample-2","kind":"figma","url":"https://www.figma.com/design/example","text":"点击驳回后出现原因输入框","observed_at":"2026-12-12T10:00:00+08:00","evidence":"审批页 12:3 → 驳回弹层 12:8","complete":true}`。链接须逐字来自该块。评论使用 `figma-comment` 单列。动态画框再次交付前重查版本和状态。若有多次观察，complete 仅在全部关键状态核对后填写。
- 单个工作项超长时，仍交付完整单文件。借助索引中的字节数和回验分片给出读取顺序与单次上下文限制。报告里明确哪些规则仍需原件或业务确认。
