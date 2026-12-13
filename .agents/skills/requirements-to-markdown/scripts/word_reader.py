"""WordprocessingML reader. Keep review markup even when the editor hides it."""
import posixpath
import re
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import unquote
from zipfile import ZipFile

from lxml import etree as ET

from capture import attr, local, parts, xml
from workbooks import embedded


REVISION = {"ins", "del", "moveFrom", "moveTo", "rPrChange", "pPrChange", "tblPrChange",
            "tblGridChange", "trPrChange", "tcPrChange", "sectPrChange",
            "cellIns", "cellDel", "cellMerge", "numberingChange", "conflictIns", "conflictDel"}
STORIES = re.compile(r"word/(?:document|footnotes|endnotes|header\d+|footer\d+)\.xml$")
WORD_REFERENCE = re.compile(
    r'\b(?P<field>REF|PAGEREF|HYPERLINK)\s+'
    r'(?:(?P<local>\\l)\s+)?'
    r'"?(?P<target>[^"\s\\]+)',
    re.IGNORECASE,
)
FORMAT_ONLY = {"rPrChange", "pPrChange", "tblPrChange", "trPrChange", "tcPrChange", "sectPrChange"}


def element_text(node):
    return "".join(n.text or "" for n in node.iter() if local(n.tag) in ("t", "delText"))


def comments(archive, names):
    extension = {}
    for name in sorted(names):
        if name.endswith("commentsExtended.xml"):
            for item in xml(archive.read(name)):
                extension[attr(item, "paraId")] = (attr(item, "paraIdParent"), attr(item, "done", "0"))
    result, paragraphs = {}, {}
    if "word/comments.xml" not in names:
        return result, {}
    for item in xml(archive.read("word/comments.xml")).findall("{*}comment"):
        paras = item.findall(".//{*}p")
        pid = attr(paras[-1], "paraId") if paras else ""
        cid = attr(item, "id")
        if pid:
            paragraphs[pid] = cid
        parent, done = extension.get(pid, ("", ""))
        result[cid] = {"id": cid, "author": attr(item, "author"), "date": attr(item, "date"),
                       "text": "\n".join(element_text(p) for p in paras), "parent": parent,
                       "state": {"1": "已解决", "true": "已解决", "0": "未解决",
                                 "false": "未解决"}.get(done, "未知")}
    children = defaultdict(list)
    for entry in result.values():
        if entry["parent"]:
            entry["parent"] = paragraphs.get(entry["parent"], "缺失父批注")
            children[entry["parent"]].append(entry["id"])
    return result, children


def revision(node):
    change = {"type": local(node.tag), "id": attr(node, "id"),
              "author": attr(node, "author"), "date": attr(node, "date")}
    if change["type"].endswith("Change"):
        change["prior_properties"] = [
            [local(child.tag), {local(k): v for k, v in child.attrib.items()}]
            for child in node.iterdescendants()
        ]
    return change


def paragraph_ranges(root):
    """Track bookmarks/comments and move spans whose delimiters sit outside a paragraph."""
    active, moves, pending_marks = set(), {}, []
    namespace = ET.QName(root).namespace
    for node in root.iter():
        tag = local(node.tag)
        if tag == "p" and ET.QName(node).namespace == namespace:
            if not any(local(ancestor.tag) == "Fallback" and
                       ancestor.getparent().find("{*}Choice") is not None for ancestor in node.iterancestors()):
                yield node, set(active), list(moves.values()), list(pending_marks)
                pending_marks.clear()
        elif tag == "commentRangeStart":
            active.add(attr(node, "id"))
        elif tag == "commentRangeEnd":
            active.discard(attr(node, "id"))
        elif tag in ("moveFromRangeStart", "moveToRangeStart"):
            moves[(tag.split("Range")[0], attr(node, "id"))] = attr(node, "name")
        elif tag in ("moveFromRangeEnd", "moveToRangeEnd"):
            moves.pop((tag.split("Range")[0], attr(node, "id")), None)
        elif tag == "bookmarkStart" and not any(local(n.tag) == "p" for n in node.iterancestors()):
            pending_marks.append(attr(node, "name"))


def relationship_table(archive, names, name):
    folder, base = posixpath.split(name)
    rels = posixpath.join(folder, "_rels", base + ".rels")
    result = {}
    if rels in names:
        for rel in xml(archive.read(rels)):
            target = rel.get("Target", "")
            external = rel.get("TargetMode") == "External"
            if not external:
                target = posixpath.normpath(posixpath.join(folder, unquote(target))).lstrip("/")
            result[rel.get("Id")] = (target, external)
    return result


class ParagraphStyles:
    def __init__(self, archive, names):
        self.styles = {}
        self.sequences = {}
        self.numbers = {}
        self.counts = defaultdict(dict)
        if "word/styles.xml" in names:
            for style in xml(archive.read("word/styles.xml")).findall("{*}style"):
                self.styles[attr(style, "styleId")] = style
        if "word/numbering.xml" in names:
            root = xml(archive.read("word/numbering.xml"))
            for group in root.findall("{*}abstractNum"):
                for level in group.findall("{*}lvl"):
                    self.sequences[attr(group, "abstractNumId"), int(attr(level, "ilvl", "0"))] = level
            for num in root.findall("{*}num"):
                self.numbers[attr(num, "numId")] = attr(num.find("{*}abstractNumId"), "val")

    def describe(self, p):
        props = p.find("{*}pPr")
        if props is None:
            return 0, "", ""
        sid = attr(props.find("{*}pStyle"), "val")
        style = self.styles.get(sid)
        name = attr(style.find("{*}name"), "val") if style is not None else sid
        match = re.search(r"(?:heading|标题)\s*(\d+)", name, re.I)
        level = int(match[1]) if match else 0
        num = None
        seen = set()
        while props is not None:
            outline = attr(props.find("{*}outlineLvl"), "val")
            if outline.isdigit() and int(outline) < 9:
                level = int(outline) + 1
            if num is None:
                num = props.find("{*}numPr")
            if sid in seen or style is None:
                break
            seen.add(sid)
            props = style.find("{*}pPr")
            sid = attr(style.find("{*}basedOn"), "val")
            style = self.styles.get(sid)
        if num is None:
            return level, "", name
        vid = attr(num.find("{*}numId"), "val")
        depth = int(attr(num.find("{*}ilvl"), "val", "0"))
        template = self.sequences.get((self.numbers.get(vid), depth))
        if template is None:
            return level, "", name
        start = int(attr(template.find("{*}start"), "val", "1"))
        counters = self.counts[vid]
        counters[depth] = counters.get(depth, start - 1) + 1
        for key in list(counters):
            if key > depth:
                del counters[key]
        pattern = attr(template.find("{*}lvlText"), "val")
        prefix = re.sub(r"%(\d+)", lambda m: str(counters.get(int(m[1])-1, 1)), pattern)
        return level, prefix + " " if prefix else "", name


def word_headers(rows):
    """Keep merged title rows as evidence and repeat the real field labels."""
    start = 0
    while start < len(rows):
        row = rows[start]
        width = len(row["cells"])
        if width < 2 or not any(s["span"] == width for s in row["spans"]):
            break
        row["header"] = []
        start += 1
    if start == len(rows):
        return

    labels = [v.strip() for v in rows[start]["cells"]]
    end = start
    # Subheadings may sit below a group spanning several columns. Use the
    # lower row only if it names previously blank or merged columns and
    # leaves the leading row-label column vacant.
    if start + 1 < len(rows) and len(labels) >= 3 and labels[0]:
        lower = [v.strip() for v in rows[start + 1]["cells"]]
        empty = {"", "〔合并延续〕", "〔纵向延续〕"}
        if (len(lower) == len(labels) and lower[0] in empty
                and sum(v not in empty for v in lower) >= 2
                and any(x in empty and y not in empty for x, y in zip(labels, lower))):
            group = ""
            for column, label in enumerate(labels):
                if label not in empty:
                    group = label
                child = lower[column]
                if child not in empty:
                    labels[column] = " / ".join(part for part in (group, child) if part)
            end += 1

    sources = [row["id"] for row in rows[:end+1]]
    for row in rows[start:]:
        row["header"] = labels
        row["header_ids"] = sources


class WordReader:
    def __init__(self, cap, archive):
        self.cap = cap
        self.zip = archive
        self.names = parts(archive)
        self.styles = ParagraphStyles(archive, self.names)
        self.threads, self.children = comments(archive, self.names)
        self.attached = set()
        self.embeddings = set()
        self.object_types = {}
        self.alternatives = {}
        self.seen_images = {}
        self.relations = {}

    def read(self):
        inv = self.cap.info["inventory"]
        inv["comment_threads"] = sum(not c["parent"] for c in self.threads.values())
        inv["comments"] = len(self.threads)
        inv["embeddings"] = sorted(n for n in self.names if n.startswith("word/embeddings/"))
        if "word/settings.xml" in self.names:
            setting = xml(self.zip.read("word/settings.xml")).find("{*}trackRevisions")
            inv["tracking"] = setting is not None and attr(setting, "val") not in ("false", "0", "off")
        stories = [n for n in sorted(self.names) if STORIES.fullmatch(n)]
        if "word/document.xml" not in stories:
            raise ValueError("缺少 Word 正文")
        for name in stories:
            root = xml(self.zip.read(name))
            self.relations = relationship_table(self.zip, self.names, name)
            self.index_objects(root)
            counts = Counter(local(n.tag) for n in root.iter())
            inv[name] = {k: v for k, v in counts.items() if k in REVISION | {"p", "tbl", "tr", "tc", "commentReference", "drawing", "hyperlink", "bookmarkStart"}}
            self.read_story(name, root)
        move_pairs = defaultdict(lambda: {"moveFrom": [], "moveTo": []})
        for b in self.cap.blocks:
            for change in b.get("changes", []):
                for label in change.get("move_names", []):
                    if label:
                        move_pairs[label][change["type"]].append(b["id"])
        for label, pair in move_pairs.items():
            if not pair["moveFrom"] or not pair["moveTo"]:
                self.cap.issue("移动 " + label, "无法对应移动前后的全部范围")
            for origin in pair["moveFrom"] + pair["moveTo"]:
                record = self.cap.blocks[int(origin.rsplit("-", 1)[1]) - 1]
                record.setdefault("moves", {})[label] = pair
        self.cap.info["comments"] = list(self.threads.values())
        inv["object_types"] = self.object_types
        inv["compatibility_copies"] = self.alternatives
        for cid in self.threads.keys() - self.attached:
            self.cap.issue("批注 " + cid, "找不到可靠锚点或父批注")
        for name in inv["embeddings"]:
            if self.alternatives.get(name) in self.embeddings:
                continue
            if name not in self.embeddings and not name.endswith("/"):
                self.cap.issue(name, "嵌入对象位置待核")
                self.read_object(name, name)

    def index_objects(self, root):
        """Read ProgID without activating OLE. Pair only byte-identical fallback objects."""
        def target(node):
            name, external = self.relations.get(attr(node, "id"), ("", True))
            return name if not external and name in self.names else None

        for node in root.iter("{*}OLEObject"):
            name = target(node)
            if name:
                self.object_types[name] = attr(node, "ProgID")
        for alternative in root.iter("{*}AlternateContent"):
            chosen = alternative.find("{*}Choice")
            fallback = alternative.find("{*}Fallback")
            if chosen is None or fallback is None:
                continue
            for first, second in zip(chosen.iter("{*}OLEObject"), fallback.iter("{*}OLEObject")):
                primary, other = target(first), target(second)
                if (primary and other and primary != other
                        and self.object_types[primary] == self.object_types[other]
                        and self.zip.read(primary) == self.zip.read(other)):
                    self.alternatives[other] = primary

    def read_story(self, name, root):
        # Each paragraph belongs to its innermost table or text box. Never read it twice.
        title = Path(name).stem
        special = title != "document"
        if special:
            self.cap.add(name, title, "heading", level=1, auxiliary=True)
        rows = {}
        tables = {}
        order = []
        self.ranges = {}
        for index, (p, active, moves, marks) in enumerate(paragraph_ranges(root), 1):
            self.ranges[p] = (active, moves, marks)
            ancestor = next((n for n in p.iterancestors() if local(n.tag) in ("tc", "txbxContent")), None)
            if ancestor is None or local(ancestor.tag) != "tc":
                order.append(("p", p, index))
            else:
                row = ancestor.getparent()
                while row is not None and local(row.tag) != "tr":
                    row = row.getparent()
                if row is None:
                    order.append(("p", p, index))
                    continue
                table = next((t for t in row.iterancestors() if local(t.tag) == "tbl"), None)
                if row not in rows:
                    tables.setdefault(table, len(tables) + 1)
                    rows[row] = defaultdict(list)
                    order.append(("tr", row, tables[table]))
                rows[row][ancestor].append(p)
        table_rows = defaultdict(list)
        for kind, node, index in order:
            if kind == "tr":
                group = f"{title}/表{index}"
                current = table_rows[group]
                current.append(self.table_row(node, rows[node], group, len(current) + 1))
                continue
            data = self.paragraph(node)
            level, prefix, style = self.styles.describe(node)
            at = f"{title}/段{index}"
            if any(local(n.tag) == "txbxContent" for n in node.iterancestors()):
                data["risk"].append("浮动文本框")
            for parent in node.iterancestors():
                if local(parent.tag) in ("footnote", "endnote"):
                    data["marks"].append(local(parent.tag) + "-" + attr(parent, "id"))
            if not data["text"] and not data["old"] and not any(data[k] for k in ("notes", "changes", "marks", "links", "objects")):
                continue
            if prefix and data["text"] and not data["text"].startswith(prefix.strip()):
                data["text"] = prefix + data["text"]
                if data["old"]:
                    data["old"] = prefix + data["old"]
            data["level"] = level
            data["style"] = style
            data["auxiliary"] = special or style.lower().startswith(("toc", "目录"))
            self.emit(at, "heading" if level and not data["auxiliary"] else "text", data)
        for contents in table_rows.values():
            word_headers(contents)

    def table_row(self, row, members, group, number):
        cells, old_cells, spans = [], [], []
        data = {k: [] for k in ("marks", "notes", "links", "changes", "objects", "risk")}
        offset = int(attr(row.find("{*}trPr/{*}gridBefore"), "val", "0"))
        cells.extend([""] * offset)
        old_cells.extend([""] * offset)
        if number == 1:
            table = next((n for n in row.iterancestors() if local(n.tag) == "tbl"), None)
            if table is not None:
                for prop in ("tblPr", "tblGrid"):
                    for child in table.findall("{*}" + prop + "/*"):
                        if local(child.tag) in REVISION:
                            data["changes"].append(revision(child))
        for node in row.findall("{*}trPr/*"):
            if local(node.tag) in REVISION:
                data["changes"].append(revision(node))
        for cell, paragraphs in members.items():
            start = len(cells) + 1
            span = int(attr(cell.find("{*}tcPr/{*}gridSpan"), "val", "1"))
            if not 1 <= span <= 16384:
                raise ValueError("异常 Word 表格跨度")
            merge = cell.find("{*}tcPr/{*}vMerge")
            if span > 1 or merge is not None:
                spans.append({"col": start, "span": span, "vertical": attr(merge, "val", "continue") if merge is not None else ""})
                data["risk"].append("合并单元格")
            new, previous = [], []
            for p in paragraphs:
                part = self.paragraph(p)
                for key in data:
                    if key in ("notes", "changes"):
                        for note in part[key]:
                            note["column"] = start
                    data[key].extend(part[key])
                new.append(part["text"])
                previous.append(part["old"])
            for node in cell.findall("{*}tcPr/*"):
                if local(node.tag) in REVISION:
                    data["changes"].append({**revision(node), "column": start})
            current, former = "\n".join(new), "\n".join(previous)
            if merge is not None and attr(merge, "val", "continue") != "restart" and not current:
                current = former = "〔纵向延续〕"
            if cell.find("{*}tcPr/{*}cellIns") is not None:
                former = "〔原无此格〕"
            if cell.find("{*}tcPr/{*}cellDel") is not None:
                current = "〔拟删除单元格〕"
            cells.extend([current] + ["〔合并延续〕"] * (span - 1))
            old_cells.extend([former] + ["〔合并延续〕"] * (span - 1))
        row_changes = {local(n.tag) for n in row.findall("{*}trPr/*")}
        data.update(group=group, row=number, cells=cells, spans=spans,
                    text="" if "del" in row_changes else " | ".join(cells),
                    old="" if "ins" in row_changes else " | ".join(old_cells))
        return self.emit(f"{group}/行{number}", "row", data)

    def thread(self, cid):
        todo, seen, messages = [cid], set(), []
        while todo:
            key = todo.pop()
            if key in seen or key not in self.threads:
                self.cap.issue("批注 " + key, "回复关系或正文缺失")
                continue
            seen.add(key)
            self.attached.add(key)
            messages.append(self.threads[key])
            todo.extend(reversed(self.children[key]))
        return messages

    def paragraph(self, p):
        data = {k: [] for k in ("marks", "notes", "links", "changes", "objects", "risk")}
        active, moves, outside_marks = self.ranges[p]
        data["marks"].extend(outside_marks)
        excerpts = {c: [] for c in sorted(active)}
        before, after, commands = [], [], []
        ancestors = [n for n in p.iterancestors() if local(n.tag) in REVISION]
        data["changes"].extend(revision(n) for n in ancestors)

        def visit(node, omit_old=False, omit_new=False):
            tag = local(node.tag)
            if tag in ("txbxContent", "p") and node is not p:
                return
            if tag == "Fallback" and node.getparent().find("{*}Choice") is not None:
                return
            if tag in REVISION:
                data["changes"].append(revision(node))
                omit_old |= tag in ("ins", "moveTo", "conflictIns")
                omit_new |= tag in ("del", "moveFrom", "conflictDel")
            if tag in ("t", "delText", "tab", "br", "cr", "noBreakHyphen"):
                word = {"tab": "\t", "br": "\n", "cr": "\n", "noBreakHyphen": "-"}.get(tag, node.text or "")
                if not omit_old:
                    before.append(word)
                if not omit_new and tag != "delText":
                    after.append(word)
                for cid in active:
                    excerpts.setdefault(cid, []).append(word)
            elif tag == "bookmarkStart":
                data["marks"].append(attr(node, "name"))
            elif tag in ("commentRangeStart", "commentRangeEnd", "commentReference"):
                cid = attr(node, "id")
                excerpts.setdefault(cid, [])
                if tag == "commentRangeStart":
                    active.add(cid)
                elif tag == "commentRangeEnd":
                    active.discard(cid)
            elif tag in ("footnoteReference", "endnoteReference"):
                target = tag.replace("Reference", "") + "-" + attr(node, "id")
                data["links"].append({"label": target, "target": "#" + target})
            elif tag in ("instrText", "fldSimple"):
                if tag == "fldSimple":
                    commands.append(attr(node, "instr") + " ")
                else:
                    commands.append(node.text or "")
            elif tag == "fldChar":
                commands.append(" ")
            elif tag in ("moveFromRangeStart", "moveToRangeStart"):
                moves.append(attr(node, "name"))
            elif tag == "hyperlink":
                anchor = attr(node, "anchor")
                target = self.relations.get(attr(node, "id"), ("", True))[0]
                if anchor:
                    target += "#" + anchor
                data["links"].append({"label": element_text(node), "target": target,
                                      "prior": omit_new})
            elif tag in ("blip", "imagedata", "OLEObject"):
                rid = attr(node, "embed") or attr(node, "id") or attr(node, "link")
                target, external = self.relations.get(rid, ("", True))
                if external:
                    data["links"].append({"label": "外链对象", "target": target})
                else:
                    data["objects"].append(target)
            for child in node:
                visit(child, omit_old, omit_new)

        types = {local(n.tag) for n in ancestors}
        visit(p, bool(types & {"ins", "moveTo"}), bool(types & {"del", "moveFrom"}))
        data["old"] = "".join(before)
        data["text"] = "".join(after)
        for cid, quote in excerpts.items():
            data["notes"].append({"id": cid, "quote": "".join(quote), "thread": self.thread(cid)})
        if moves:
            for change in data["changes"]:
                if change["type"] in ("moveFrom", "moveTo"):
                    change["move_names"] = sorted(set(moves))
        instructions = "".join(commands)
        for match in WORD_REFERENCE.finditer(instructions):
            dest = match["target"]
            if match["field"].upper() != "HYPERLINK" or match["local"]:
                dest = "#" + dest
            data["links"].append({"label": data["text"], "target": dest})
        return data

    def emit(self, at, kind, data):
        objects = data.pop("objects")
        if data["changes"] or data["old"] != data["text"]:
            data["risk"].append("Word 修订")
            if data["text"] != data["old"] or any(c["type"] not in FORMAT_ONLY for c in data["changes"]):
                data["pending"] = True
        else:
            data.pop("old")
        if data["notes"]:
            data["risk"].append("Word 批注")
        block = self.cap.add(at, kind=kind, **data)
        for target in dict.fromkeys(objects):
            if target.startswith("word/embeddings/"):
                self.read_object(at, target, block["id"])
            elif target in self.names:
                if target in self.seen_images:
                    block.setdefault("assets", []).append(self.seen_images[target])
                    block["risk"].append("复用图像")
                else:
                    image = self.cap.image(at + " " + target, self.zip.read(target), Path(target).suffix)
                    image["parent"] = block["id"]
                    self.seen_images[target] = image["assets"][0]
            else:
                self.cap.issue(at, "附件缺失 " + target)
        return block

    def read_object(self, at, name, parent=None):
        self.embeddings.add(name)
        if name not in self.names:
            self.cap.issue(at, "缺失附件 " + name)
            return
        raw = self.zip.read(name)
        asset = self.cap.asset(raw, Path(name).suffix)
        label = f"{at} / {Path(name).name}"
        program = self.object_types.get(name, "")
        caption = f"内嵌对象 {program or Path(name).suffix}，页面预览范围需与原文核对"
        block = self.cap.add(label, caption, "attachment", object_type=program,
                             assets=[asset], parent=parent, risk=["内嵌对象"], needs="visual")
        # Keep native drawing/document bytes and the preview at the source
        # location. Unknown Package objects can still contain an Excel stream.
        if program.casefold().startswith(("visio.", "word.", "pbrush", "mscgen.", "powerpoint.")):
            return
        start = len(self.cap.blocks)
        try:
            embedded(self.cap, raw, label)
        except Exception as error:
            self.cap.issue(at, f"{name} {error}")
        for child in self.cap.blocks[start:]:
            child["parent"] = block["id"]
            child["auxiliary"] = True


def read_word(cap):
    with ZipFile(cap.path) as archive:
        WordReader(cap, archive).read()
    cap.office_preview("word", cap.path)
