"""Local Excel revision report. Never run macros, Office, network services or a model."""
from __future__ import annotations

from collections import Counter, defaultdict
from html import escape

from capture import digest, encode, new_folder, write_json
from excel_history import Grid, clauses, discover, read_book, records, shown, timeline
from excel_metrics import MetricIndex, compare


def md(value):
    text = escape(str(value if value is not None else "未知"), quote=False)
    for c in "\\*_|[]`":
        text = text.replace(c, "\\" + c)
    return text.replace("\r", "").replace("\n", "<br>")


def save_lines(folder, name, lines):
    (folder / name).write_text("\n".join(lines) + "\n", encoding="utf-8")


def save_records(folder, name, rows):
    with (folder / name).open("w", encoding="utf-8") as out:
        for row in rows:
            out.write(encode(row) + "\n")


def build_index(book, choice):
    grids = {n: Grid(n, s) for n, s in book["sheets"].items()}
    name, header = discover(grids, choice)
    logs, ignored = records(grids[name], header)
    return name, logs, MetricIndex(grids, name, ignored)


def pending(action):
    return ("conflict" in action["fields"] or not action["targets"]
            or any(t["role"] == "候选" or t["level"] != "单元格" for t in action["targets"]))


def packets(folder, actions, limit):
    """Write bounded evidence for optional semantic review, never truncate an original clause."""
    pending_dir = folder / "pending"
    pending_dir.mkdir()
    paths, oversized = [], []
    buf = bytearray()

    def flush():
        if buf:
            name = f"pending/{len(paths)+1:04d}.jsonl"
            (folder / name).write_bytes(buf)
            paths.append({"file": name, "bytes": len(buf)})
            buf.clear()

    for action in actions:
        if not pending(action):
            continue
        targets = action["targets"]
        basic = {"id": action["id"], "log": action["log_ref"], "release": action["release"],
                 "query": action["query"], "target_count": len(targets)}
        # One sheet can contain thousands of matching rows. Keep complete evidence on disk.
        groups = defaultdict(list)
        for t in targets:
            groups[t["sheet"]].append(t)
        for name, items in groups.items() or [("", [])]:
            entry = {**basic, "sheet": name, "sheet_matches": len(items),
                     "sample": [{k: t.get(k) for k in ("at", "context", "header", "current", "role")}
                                for t in items[:3]]}
            payload = (encode(entry) + "\n").encode("utf-8")
            if len(payload) > limit:
                oversized.append({"id": action["id"], "sheet": name, "bytes": len(payload)})
                continue
            if len(buf) + len(payload) > limit:
                flush()
            buf.extend(payload)
    flush()
    return paths, oversized


def write_versions(folder, actions):
    content = ["# 按版本查看", "", "[返回目录](index.md) · [按工作表反查](by-sheet.md)", "",
               "历史值只引用日志原文。下表展示本次输入的当前内容，候选位置不代表已修改。", ""]
    current = None
    for a in actions:
        if current != a["release"]:
            current = a["release"]
            group = f"{a['previous']} → {current}" if a["previous"] else current + "（无确定前版）"
            content.extend(["## " + md(group), ""])
        content.extend([f'<a id="{a["id"]}"></a>', "", f'### {md(a["log_ref"])} · {md(a["id"])}', "",
                        f'记录日期　{md(a["date"] or "未填写")}', "",
                        f'原文　{md(a["raw_log"] or "未填写修改说明")}', "",
                        f'定位内容　{md(a["query"])}', "",
                        f'日志改前　{md(a["claimed_before"])}　　日志改后　{md(a["claimed_after"])}', ""])
        if "conflict" in a["fields"]:
            content += ["**待确认**　前后值栏与文字说明不一致，以上展示独立栏，原句另见上方。", ""]
        if not a["targets"]:
            content.extend(["未定位。保留原记录，不能据此推断被删除的旧内容。", ""])
            continue
        content += ["| 当前地址 | 区块与行标题 | 列标题及位置 | 当前内容 | 关联与依据 |",
                    "| --- | --- | --- | --- | --- |"]
        for t in a["targets"]:
            head = " / ".join(x for x in (t.get("parent"), t.get("header"), t.get("header_at")) if x)
            cols = [t["at"] + ("（隐藏行）" if t.get("hidden_row") else ""),
                    t["context"] or "仅表名", head or "未指定列", t["current"] if t["current"] is not None else "未定位到值",
                    t["role"] + " · " + t["reason"]]
            content.append("| " + " | ".join(map(md, cols)) + " |")
        content.append("")
    if not actions:
        content.append("在当前查询范围内未找到对应记录。")
    save_lines(folder, "by-version.md", content)


def write_reverse(folder, book, actions, log_sheet, index):
    refs = defaultdict(list)
    for a in actions:
        for t in a["targets"]:
            refs[t["sheet"]].append((a, t))
    lines = ["# 按工作表反查", "", "[返回目录](index.md) · [按版本查看](by-version.md)", ""]
    for name, sheet in book["sheets"].items():
        if name == log_sheet and not index.by_sheet.get(name):
            continue
        lines += ["## " + md(name) + " · " + sheet["state"], ""]
        if sheet["state"] == "unread":
            lines += ["无法读取，不能判断有无修改。", ""]
        if not refs[name]:
            lines += ["在本次已读日志与查询范围内未找到对应记录。", ""]
            continue
        lines += ["| 记录 | 来源 | 关联 | 位置与场景 | 原句 |", "| --- | --- | --- | --- | --- |"]
        for a, t in refs[name]:
            link = f'[{md(a["log_ref"])}](by-version.md#{a["id"]})'
            pos = " / ".join(x for x in (t["at"], t["context"], t.get("header")) if x)
            lines.append(f'| {md(a["release"])} | {link} | {md(t["role"])} | {md(pos)} | {md(a["clause"])} |')
        lines.append("")
    save_lines(folder, "by-sheet.md", lines)


def write_diffs(folder, changes, old, book):
    lines = ["# 两份工作簿的端点对照", "", "[返回目录](index.md)", "",
             f'{md(old["file"])} → {md(book["file"])}', "",
             "仅比较能够识别表头和行标题的业务区。未对齐项可能来自增删、改名、重复键或读取缺口。"
             "不能把端点差异分摊到中间发布。关联的日志编号只表示当前地址相同。", "",
             "| 类别 | 业务位置 | 左侧地址与内容 | 右侧地址与内容 | 对应日志线索 |",
             "| --- | --- | --- | --- | --- |"]
    for diff in changes:
        columns = [diff["kind"], " / ".join(filter(None, diff["key"]))]
        for side, raw in (("left", "before"), ("right", "after")):
            columns.append("、".join(diff[side]) + " " + (shown(diff.get(raw)) or "未取到或未对齐"))
        columns.append("、".join(diff["related"]) or "无直接定位")
        lines.append("| " + " | ".join(map(md, columns)) + " |")
    save_lines(folder, "comparison.md", lines)
    save_records(folder, "diffs.jsonl", changes)


def write_summary(folder, book, info, actions):
    stats = info["counts"]
    lines = ["# Excel 修订追踪", "", md(book["file"]) + " · [逐段明细](by-version.md) · [按表反查](by-sheet.md)", "",
             f'记录表 **{md(info["log_sheet"])}**　{md(info["order_basis"])}', "",
             f'全表 {stats["records"]} 条日志。本次区间有 {stats["in_range"]} 条，'
             f'当前视图展示 {stats["shown_records"]} 条，共 {stats["actions"]} 项动作，'
             f'其中 {stats["pending"]} 项待定位或需消歧。', "",
             "本次输入的当前值不能证明任一历史版本的改后值。日志原文与当前内容分栏列出。", "",
             "原生修订　" + info["native_history"], ""]
    if info.get("previous"):
        summary = "、".join(f"{k} {n}" for k, n in info["differences"].items())
        lines += ["[查看两端净差异](comparison.md)　" + (summary or "已对齐的区域未发现差异"),
                  "", "端点对照覆盖整份输入的可识别业务区，独立于本次日志筛选。", ""]
    else:
        lines += ["没有提供可比旧版，实际历史差异数量未知。", ""]
    lines += ["## 工作簿清单", "", "| Sheet | 可见性 | 非空行 | 表格块 | 隐藏列范围 |",
              "| --- | --- | --- | --- | --- |"]
    for entry in info["inventory"]:
        cols = [entry["name"], entry["state"], entry["rows"], entry["blocks"], entry["hidden_columns"] or "—"]
        lines.append("| " + " | ".join(map(md, cols)) + " |")
    lines += ["", "## 发布与记录", ""]
    for a in actions:
        lines.append(f'- [{md(a["release"])} · {md(a["id"])}](by-version.md#{a["id"]})　{md(a["clause"] or a["query"])}')
    lines += ["", "## 待确认", ""]
    for a in actions:
        if pending(a):
            reason = ("未找到对应位置" if not a["targets"] else "需核对范围、字段或冲突")
            lines.append(f'- [{md(a["id"])}](by-version.md#{a["id"]})　{reason} · {md(a["query"])}')
    if not stats["pending"]:
        lines.append("没有进入定位疑点队列的动作。这不代表历史值均可验证。")
    lines += ["", f'可选复核材料 {len(info["packets"])} 份。超过字节上限的分组 {len(info["oversized"])} 个。'
              "完整位置见 changes.jsonl。", "", "## 覆盖限制", ""]
    for issue in info["issues"]:
        lines.append(f'- {md(issue["at"])}　{md(issue["reason"])}')
    lines += ["- 本地规则识别表头与文字。未核实图片、批注、富文本样式、外部引用和真实编辑时间。",
              "- 标题路径、表名或场景缺失时需回看原件。单个地址的命中不证明实际修改。",
              "- 不运行宏、外部连接、重算或模型。疑点包使用 UTF-8 字节计量。"]
    save_lines(folder, "index.md", lines)


def trace_workbook(args):
    if args.packet_bytes < 1:
        raise ValueError("疑点材料字节上限必须大于零")
    with new_folder(args.out) as folder:
        book = read_book(args.input, folder)
        log_name, logs, index = build_index(book, args.log_sheet)
        if args.sheet and args.sheet not in book["sheets"]:
            raise ValueError("未找到指定工作表：" + args.sheet)
        selected, basis, order = timeline(logs, args.from_version, args.to_version)
        actions = []
        for entry in selected:
            for a in clauses(entry, index.names):
                a["targets"] = index.match(a["query"])
                if args.sheet and not any(t["sheet"] == args.sheet for t in a["targets"]):
                    continue
                actions.append(a)
        issues = list(book["issues"])
        counts = {"sheets": len(book["sheets"]), "records": len(logs), "in_range": len(selected),
                  "shown_records": len({a["log_ref"] for a in actions}), "actions": len(actions),
                  "pending": sum(pending(a) for a in actions),
                  "unlocated": sum(not a["targets"] for a in actions)}
        info = {"source": book["file"], "source_sha256": book["sha256"], "snapshot_sha256": digest(encode(book)),
                "log_sheet": log_name, "order_basis": basis, "order": order, "counts": counts,
                "native_history": ("发现修订部件，未解析其内容" if book["revision_parts"]
                                   else "未发现标准修订部件，未查询云端历史"),
                "scope": {"start_exclusive": args.from_version, "end_inclusive": args.to_version, "sheet": args.sheet},
                "inventory": [{"name": n, "state": s["state"], "rows": len(s["data"]),
                               "blocks": len(index.blocks[n]), "hidden_columns": s.get("hidden_columns", [])}
                              for n, s in book["sheets"].items()],
                "issues": issues, "packet_bytes": args.packet_bytes, "model_calls": 0}
        if args.previous:
            old = read_book(args.previous, folder)
            old_name, _, old_index = build_index(old, log_name if log_name in old["sheets"] else None)
            info["previous"] = {"file": old["file"], "sha256": old["sha256"], "log_sheet": old_name}
            issues.extend({"at": "旧版 " + item["at"], "reason": item["reason"]} for item in old["issues"])
            direct = defaultdict(list)
            for a in actions:
                for t in a["targets"]:
                    if t["role"] in ("上下文定位", "日志点名") and t["level"] == "单元格":
                        direct[t["at"]].append(a["id"])
            changes = list(compare(old_index, index))
            for item in changes:
                item["related"] = sorted({x for addr in item["right"] for x in direct.get(addr, [])})
            info["differences"] = dict(Counter(item["kind"] for item in changes))
            write_diffs(folder, changes, old, book)
        info["packets"], info["oversized"] = packets(folder, actions, args.packet_bytes)
        write_json(folder / "snapshot.json", book)
        write_json(folder / "manifest.json", info)
        save_records(folder, "changes.jsonl", actions)
        write_versions(folder, actions)
        write_reverse(folder, book, actions, log_name, index)
        write_summary(folder, book, info, actions)
    return {"log_sheet": log_name, "counts": counts, "issues": len(issues),
            "pending_packets": len(info["packets"]), "oversized": len(info["oversized"])}
