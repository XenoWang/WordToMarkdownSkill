"""Project a single immutable source inventory into navigable and portable Markdown."""
from collections import defaultdict
from html import escape
from pathlib import Path
from urllib.parse import quote

from capture import digest, encode, file_digest, write_json
from organize import Index


def plain(text):
    # Preserve literal source values, including IDs with underscores.
    value = escape(str(text), quote=False).replace("\r", "")
    return value.replace("\\", "\\\\").replace("|", "\\|").replace("\n", "<br>")


def mdrow(cells):
    return "| " + " | ".join(plain(c) for c in cells) + " |"


def row_table(block):
    data = block["cells"]
    header = list(block.get("header", ()))
    width = max(len(header), len(data), 1)
    header.extend("列 " + str(i+1) for i in range(len(header), width))
    return [mdrow(header), mdrow(["---"] * width), mdrow(data + [""] * (width-len(data)))]


def block_body(b, index, files, portable=False):
    doc = index.docs[b["doc"]]
    text = plain(b["text"])
    label = f'{plain(doc["file"])} · {plain(b["at"])} · {b["id"]}'
    lines = [f'<a id="{b["id"]}"></a>', "", f"**{label}**", ""]
    if b.get("pending"):
        lines += ["**待确认的 Word 修订**", "", "- 修订前　" + (plain(b.get("old", "")) or "〔新增〕"),
                  "- 修订后（未接受）　" + (text or "〔拟删除〕")]
    elif b["kind"] == "row":
        lines.extend(row_table(b))
    elif b["kind"] == "heading":
        lines.append("#" * min(b.get("level", 1) + 1, 6) + " " + text)
    elif b["kind"] in ("figma", "figma-comment", "visual"):
        obs = b["observation"]
        caption = {"figma": "原型观察", "figma-comment": "Figma 评论（旁证）", "visual": "图中规则"}[b["kind"]]
        lines += [f"**{caption}**　{text}", "", plain(obs.get("observed_at", "") + " " + obs.get("url", ""))]
    elif text:
        lines.append(("**识别文字（待原图核对）**　" if "OCR" in b.get("risk", []) else "") + text)
    if b.get("spans"):
        lines += ["", "合并范围　" + plain(encode(b["spans"]))]
    for change in b.get("changes", []):
        col = " 列" + str(change["column"]) if change.get("column") else ""
        lines += ["", "修订　" + plain(" ".join([change["type"], change["id"], change["author"], change["date"]]) + col)]
        if change.get("prior_properties"):
            lines.append("原属性　" + plain(encode(change["prior_properties"])))
    if b.get("moves"):
        lines += ["", "移动前后位置　" + plain(encode(b["moves"]))]
    for note in b.get("notes", []):
        col = " 列" + str(note["column"]) if note.get("column") else ""
        lines += ["", f'**批注 {plain(note["id"])}{col}**　{plain(note["quote"]) or "插入点或跨段范围"}', ""]
        for msg in note["thread"]:
            parent = " 回复 " + msg["parent"] if msg["parent"] else ""
            metadata = " ".join([msg["id"] + parent, msg["author"], msg["date"], msg["state"]])
            lines.append("- " + plain(metadata) + "　" + plain(msg["text"]))
    for file in b.get("assets", []):
        if portable:
            lines += ["", "原始证据　" + file]
        else:
            prefix = "!" if file.lower().endswith((".png", ".jpg", ".jpeg", ".gif")) else ""
            lines += ["", f"{prefix}[原始证据](../{file})"]
    if b.get("needs"):
        lines += ["", "**图中条件或预览范围待核对**"]
    if b.get("ocr_issue"):
        lines += ["", "OCR　" + plain(b["ocr_issue"])]
    for link in b.get("links", []):
        target = link["target"]
        if target.startswith(("https://", "http://")):
            url = quote(target, safe=":/?&%=#-._~+")
            lines += ["", f"[{plain(link['label']) or '外链'}]({url})"]
        else:
            lines += ["", "原引用　" + plain(target)]
    for edge in index.edges.get(b["id"], []):
        targets = []
        for dest in edge["to"]:
            if portable:
                targets.append(dest)
            else:
                targets.append(f"[{dest}](../{files[dest]}#{dest})")
        status = "待确认 · " if edge["unresolved"] else ""
        lines += ["", f'{status}{plain(edge["reason"])}　{plain(edge["label"])} ' + " ".join(targets)]
    return "\n".join(lines).rstrip()


def decision_lines(item):
    lines = []
    for decision in item["decisions"]:
        chosen = decision["chosen"]
        value = (f'{plain(chosen["value"])}（{chosen["role"]} · {chosen["source"]}）'
                 if chosen else "待确认")
        lines += ["", f'**{plain(decision["name"])}　采用口径　{value}**', ""]
        for choice in decision["candidates"]:
            lines.append(f'- {choice["role"]} · {choice["source"]}　{plain(choice["value"])}')
    return lines


def gaps(block, index):
    if block.get("pending"):
        yield "Word 修订尚未确认"
    if block.get("needs"):
        yield "视觉证据待补"
    for edge in index.edges.get(block["id"], []):
        if edge["unresolved"]:
            yield edge["reason"] + " " + edge["label"]


def heading(item, index):
    parts = [f'# {plain(item["code"])}　{plain(item["title"])}', "",
             "业务范围　" + plain(item["scope"])]
    if item["inferred"]:
        parts += ["", "此工作项按功能推定，编号由转换生成，边界待核。"]
    parts += decision_lines(item)
    for key in item["core"] + item["include"]:
        for problem in gaps(index.blocks[key], index):
            parts += ["", f"待确认　{key} · {plain(problem)}"]
    return "\n".join(parts)


def publish(folder, docs, records, config):
    index = Index(docs, records, config)
    items = index.build_items()
    for name in ("work-items", "chapters", "standalone"):
        (folder / name).mkdir()
    files = {k: "chapters/" + b["section"] + ".md" for k, b in index.blocks.items()}
    nav = ["# 需求文档索引", "", "[复验记录](verification.md)", "", "## 工作项", ""]
    issues = ["# 转换与复验", "", "转换已生成。Agent 尚未回验，最终状态以本快照的回验汇总为准。", "",
              "## 需处理的来源及引用", ""]
    binding = defaultdict(list)
    for d in docs:
        for error in d["issues"]:
            issues.append(f'- {plain(d["file"])} · {plain(error["at"])}　{plain(error["reason"])}')
        for comment in d.get("comments", []):
            if any(e["at"] == "批注 " + comment["id"] for e in d["issues"]):
                issues.append(f'- 待定位批注 {plain(comment["id"])}　{plain(comment["text"])}')
    for key, block in index.blocks.items():
        for reason in gaps(block, index):
            issues.append(f"- [{key}]({files[key]}#{key})　{plain(reason)}")
    for item in items:
        for key in item["core"] + item["include"]:
            binding[key].append(item["id"])
    outputs = {}
    # Expected segments stay separate from the bytes re-read during the review pass.
    with (folder / "projection.jsonl").open("w", encoding="utf-8") as mapping:
        def write_view(relative, module, segments):
            target = folder / relative
            with target.open("w", encoding="utf-8", newline="\n") as handle:
                for key, content in segments:
                    handle.write("<!-- evidence " + key + " -->\n" + content + "\n\n")
                    mapping.write(encode({"key": key, "file": relative, "module": module,
                                          "expected": content}) + "\n")
            outputs[relative] = file_digest(target)

        def item_segments(item, portable):
            yield item["id"], heading(item, index)
            for key in item["core"]:
                yield key, block_body(index.blocks[key], index, files, portable)
            if item["include"]:
                yield item["id"] + "-refs", "## 适用的上文与引用原文"
                for key in item["include"]:
                    b = index.blocks[key]
                    if portable:
                        yield key, block_body(b, index, files, True)
                    else:
                        yield key, f'[{plain(b["at"])} · {key}](../{files[key]}#{key})'

        for item in items:
            ident = item["id"]
            local = "work-items/" + ident + ".md"
            single = "standalone/" + ident + ".md"
            write_view(local, ident, item_segments(item, False))
            write_view(single, ident, item_segments(item, True))
            size = (folder / single).stat().st_size
            item["portable_bytes"] = size
            nav.append(f'- [{plain(item["code"])} · {plain(item["title"])}]({local}) · '
                       f'[{plain(item["scope"])} 单文件]({single}) · {size} 字节')
            for decision in item["decisions"]:
                status = decision["chosen"]["value"] if decision["chosen"] else "待确认"
                issues.append(f'- [{ident}]({local}) · {plain(decision["name"])}　{plain(status)}')
        nav += ["", "## 章节和来源", ""]
        for doc in docs:
            nav.append(f'- {plain(doc["file"])} · {plain(doc["version"])} · {plain(doc["scope"])} · {plain(doc["basis"])}')
            for extra in doc.get("office", []):
                if extra.get("render"):
                    nav.append(f'  - [Word {extra.get("view", "版面")}]({extra["render"]})')
                for view, path in extra.get("views", {}).items():
                    nav.append(f'  - [Word {view}]({path})')
            for section, keys in index.sections.items():
                first = index.blocks[keys[0]]
                if first["doc"] != doc["id"]:
                    continue
                path = files[keys[0]]
                name = first.get("title") or first["at"]
                nav.append(f"  - [{plain(name)}]({path})")
                write_view(path, section, ((key, block_body(index.blocks[key], index, files)) for key in keys))

    (folder / "index.md").write_text("\n".join(nav) + "\n", encoding="utf-8")
    issues += ["", f"共 {len(docs)} 份来源记录，{len(index.blocks)} 个原文或观察块，{len(items)} 个工作项。"]
    if not items:
        issues += ["", "工作项尚未划定，需依据章节和业务归属补充划分。"]
    (folder / "verification.md").write_text("\n".join(issues) + "\n", encoding="utf-8")
    with (folder / "blocks.jsonl").open("w", encoding="utf-8") as handle:
        for b in index.blocks.values():
            handle.write(encode(b) + "\n")
    hashes = {name: file_digest(folder / name) for name in
              ("documents.json", "sources.jsonl", "blocks.jsonl", "projection.jsonl", "config.json")}
    manifest = {"schema": 1, "source_priority": index.priority, "items": items,
                "sources": docs, "edges": index.edges, "chapters": files,
                "reverse": {k: sorted(v) for k, v in index.reverse.items()}, "work_items": binding,
                "outputs": outputs, "hashes": hashes}
    write_json(folder / "manifest.json", manifest)
    return {"documents": len(docs), "blocks": len(files), "items": len(items),
            "issues": sum(len(d["issues"]) for d in docs),
            "open_blocks": sum(bool(list(gaps(b, index))) for b in index.blocks.values())}
