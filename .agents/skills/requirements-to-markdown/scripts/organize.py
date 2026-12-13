"""Scope each source before resolving links or building work items."""
import re
from collections import defaultdict
from pathlib import Path
from urllib.parse import unquote, urlsplit

from capture import digest

DEFAULT_PRIORITY = [["FS"], ["PRD", "Figma"]]
NUMBER = r"(?:\d+(?:[.．]\d+)*|[一二三四五六七八九十百〇零]+)"
SECTION = re.compile(rf"^\s*(?:第\s*({NUMBER})\s*[章节篇]|({NUMBER})(?=[、．.、\s）)]|$))")
CITATION = re.compile(rf"(?:第\s*({NUMBER})\s*[章节篇]|(?:详见|参见|见|参考|§)\s*(?:章节\s*)?({NUMBER}))")
REQUIREMENT = re.compile(r"(?<![A-Za-z0-9])(?:REQ|FR|BR|FS|UC|PRD|R|需求)[-_ ]?\d+(?:[.-]\d+)*(?![A-Za-z0-9])", re.I)
REFERENCE_TITLE = re.compile(r"数据口径|统计口径|名词解释|字段(?:字典|定义|说明|表)|指标定义|公共规则|通用(?:约束|规则)|修订记录|版本记录|^附录|^目录$|^索引$|^(?:index|table of contents|revision history|list of figures)$", re.I)
SUBPART = re.compile(r"^(?:前置条件|异常(?:流程|处理|分支)?|业务规则|正常流程|主流程|权限|校验规则|后置条件|边界条件|验收(?:标准|条件)?|操作步骤|备注|界面说明)$")
FUNCTION = re.compile(r"新增|新建|创建|审批|审核|导出|导入|查询|查看|编辑|删除|取消|提交|登录|注册|下载|上传|统计|看板|报表|支付|退款|驳回|修改|撤回")
FIGMA = re.compile(r"https://(?:[a-z0-9-]+\.)*figma\.com/[^\s<>，。；）\]]+", re.I)
MARKER = re.compile(r"(?:注[：:①②③\d]|说明[：:]|备注[：:]|^\s*[①②③④⑤])")


def norm(value):
    return re.sub(r"[\s　]+", "", value).casefold().replace("．", ".")


def section_number(value):
    value = norm(value)
    if not value or value[0].isdigit():
        return value
    digits = dict(zip("零一二三四五六七八九", range(10)))
    total = digit = 0
    for c in value:
        if c in "十百":
            total += (digit or 1) * (10 if c == "十" else 100)
            digit = 0
        else:
            digit = digits.get(c, 0)
    return str(total + digit)


def role_from_name(name):
    for role, pattern in (("FS", "功能规格|功能说明书|详细设计说明书"), ("PRD", "产品需求")):
        if re.search(rf"(?<![a-z]){role}(?![a-z])|{pattern}", name, re.I):
            return role
    return "Excel" if name.lower().endswith((".xlsx", ".xlsm", ".xls")) else "DOC"


def scope_sources(docs, options):
    settings = options.get("sources", {})
    names = {d["file"] for d in docs}
    if set(settings) - names:
        raise ValueError("来源配置包含本批以外的文件")
    for doc in docs:
        option = settings.get(doc["file"], {})
        doc["role"] = option.get("role", role_from_name(doc["file"]))
        doc["version"] = option.get("version", "文件快照 " + doc["sha256"][:10])
        if doc["role"] not in ("FS", "PRD", "DOC", "Excel"):
            raise ValueError("未知的来源类型 " + doc["role"])
    def family(doc):
        stem = Path(doc["file"]).stem
        return re.sub(r"[\s_-]*v\d+(?:\.\d+)*$", "", stem, flags=re.I).casefold()

    prds = {family(d) for d in docs if d["role"] == "PRD" and d["blocks"]}
    scopes = {entry["scope"] for entry in settings.values() if "scope" in entry}
    mixed = len(prds) > 1 or len(scopes) > 1
    for doc in docs:
        option = settings.get(doc["file"], {})
        if option.get("scope"):
            if not option.get("basis"):
                raise ValueError("指定归属时需要提供 basis 依据")
            doc.update(scope=option["scope"], basis=option["basis"])
        elif mixed:
            if doc["role"] == "PRD":
                doc.update(scope="PRD-" + family(doc), basis="目录含多份 PRD，按文档名暂分")
            else:
                doc.update(scope="pending-" + doc["id"], basis="待归属")
                doc["issues"].append({"at": doc["file"], "reason": "混放目录内缺少归属依据"})
        else:
            doc.update(scope=next(iter(scopes), "default"), basis="一夹一个业务范围")


def compatible_versions(left, right):
    versions = [v["version"] for v in (left, right) if not v["version"].startswith("文件快照 ")]
    return len(set(versions)) <= 1


def check_priority(value):
    if not isinstance(value, list) or any(not isinstance(g, list) or not g for g in value):
        raise ValueError("source_priority 应由非空来源组构成")
    if sorted(x for group in value for x in group) != ["FS", "Figma", "PRD"]:
        raise ValueError("来源组须各含一次 FS、PRD、Figma")
    return value


def title_level(block):
    if block.get("auxiliary"):
        return int(block.get("level", 0)) if block["kind"] == "heading" else 0
    text = block["text"].strip()
    if block.get("level"):
        return int(block["level"])
    if block["kind"] != "text" or len(text) > 96 or "。" in text or "\n" in text:
        return 0
    match = SECTION.match(text)
    if match:
        value = norm(match[1] or match[2])
        return value.count(".") + 1
    return 0


def add_observations(blocks, entries):
    additions = defaultdict(list)
    for entry in entries:
        source = blocks[entry["source"]]
        category = entry["kind"]
        if category not in ("visual", "figma", "figma-comment") or not entry["text"].strip():
            raise ValueError("观察记录需要类型和原文")
        if not entry.get("evidence", "").strip():
            raise ValueError("观察记录需要证据位置 evidence")
        if category.startswith("figma"):
            links = [link["target"] for link in source.get("links", [])]
            links.extend(FIGMA.findall(source["text"]))
            if entry.get("url") not in links or not FIGMA.fullmatch(entry["url"]):
                raise ValueError("Figma 观察必须对应原始链接")
            if not entry.get("observed_at"):
                raise ValueError("Figma 观察缺少访问时间")
        elif source["kind"] not in ("image", "attachment") and not source.get("page_image"):
            raise ValueError("视觉记录缺少图像来源")
        key = source["id"] + "-v" + str(len(additions[source["id"]]) + 1)
        additions[source["id"]].append({
            "id": key, "doc": source["doc"], "at": source["at"] + " " + entry["evidence"],
            "kind": category, "text": entry["text"], "parent": source["id"],
            "observation": entry, "risk": ["人工或视觉证据"], "assets": source.get("assets", []),
            "page_image": source.get("page_image", "")
        })
        if category == "visual" and entry.get("complete") is True:
            source.pop("needs", None)
    expanded = {}
    for key, block in blocks.items():
        expanded[key] = block
        for note in additions[key]:
            expanded[note["id"]] = note
    return expanded


class Index:
    def __init__(self, documents, records, config):
        self.config = config
        self.docs = {d["id"]: d for d in documents}
        self.files = {norm(d["file"]): d for d in documents}
        self.blocks = add_observations({b["id"]: b for b in records}, config.get("observations", []))
        self.sections = defaultdict(list)
        self.children = defaultdict(list)
        self.by_number = defaultdict(list)
        self.marks = defaultdict(list)
        self.folded_marks = defaultdict(list)
        self.groups = defaultdict(list)
        self.names = defaultdict(list)
        self.edges = defaultdict(list)
        self.reverse = defaultdict(set)
        self.priority = check_priority(config.get("source_priority", DEFAULT_PRIORITY))
        self.index_sections()
        self.resolve_all()

    def index_sections(self):
        stacks = defaultdict(list)
        for key, b in self.blocks.items():
            doc = b["doc"]
            stack = stacks[doc]
            level = title_level(b)
            override = self.config.get("headings", {}).get(key)
            if override is not None:
                level = int(override)
                if not 0 <= level <= 9:
                    raise ValueError("标题层级须为 0 到 9")
                if not level:
                    b.update(kind="text", level=0)
            if level:
                b.update(level=level, kind="heading")
                while stack and stack[-1][0] >= level:
                    stack.pop()
                self.children[stack[-1][1] if stack else doc].append(key)
                stack.append((level, key))
                text = b["text"].strip()
                match = SECTION.match(text)
                if match:
                    number = section_number(match[1] or match[2])
                    self.by_number[doc, number].append(key)
                title = SECTION.sub("", text).lstrip(" 、.．:：")
                b["title"] = title or text or b.get("old", "")
                self.names[doc].append((norm(b["title"]), key))
            b["section"] = stack[-1][1] if stack else doc
            b["ancestors"] = [k for _, k in stack]
            self.sections[b["section"]].append(key)
            if b.get("group"):
                self.groups[doc, b["group"]].append(key)
            for mark in b.get("marks", []):
                if mark:
                    self.marks[doc, mark].append(key)
                    self.folded_marks[doc, mark.casefold()].append(key)

    def bind(self, key, targets, reason, label="", unresolved=False):
        source = self.blocks[key]
        scope = self.docs[source["doc"]]["scope"]
        verified = []
        for target in dict.fromkeys(targets):
            if target == key:
                continue
            other = self.docs[self.blocks[target]["doc"]]
            if other["scope"] != scope or (other["role"] == "PRD" and
                                           self.docs[source["doc"]]["role"] == "PRD"
                                           and other["id"] != source["doc"]):
                unresolved = True
                reason = "跨范围引用，保留原文"
                continue
            verified.append(target)
            self.reverse[target].add(key)
        self.edges[key].append({"to": verified, "reason": reason, "label": label,
                                "unresolved": unresolved})

    def descendants(self, section):
        yield from self.sections[section]
        for child in self.children.get(section, []):
            yield from self.descendants(child)

    def relevant(self, key, destination):
        b = self.blocks[destination]
        if b["kind"] not in ("heading", "sheet"):
            return [destination], False
        pool = (list(self.descendants(destination)) if b["kind"] == "heading"
                else self.groups[b["doc"], b["group"]])
        text = norm(self.blocks[key]["text"])
        rows = [self.blocks[k] for k in pool if self.blocks[k]["kind"] == "row"]
        if not rows:
            definitions = [k for k in pool if self.blocks[k]["kind"] == "text"
                           and re.search(r"[：:]", self.blocks[k]["text"])]
            if definitions:
                exact = [k for k in definitions if norm(re.split(r"[：:]", self.blocks[k]["text"])[0]) in text]
                if exact:
                    return [k for k in pool if k not in definitions or k in exact], len(exact) > 1
                title = norm(b.get("title", ""))
                if not title or title not in text or REFERENCE_TITLE.search(title):
                    return pool, True
            return pool, len(pool) > 40
        matched = []
        for row in rows:
            if row.get("row") == 1 or row["id"] in row.get("header_ids", ()):
                continue
            fields = row.get("cells", [])[:2]
            if any(len(norm(v)) >= 2 and norm(v) in text for v in fields if v):
                matched.append(row["id"])
        if not matched:
            return [destination], True
        required = {destination}
        for row in matched:
            required.update(self.blocks[row]["ancestors"])
            required.update(self.blocks[row].get("header_ids", ()))
            required.add(row)
        groups = {self.blocks[k]["group"] for k in matched}
        for k in pool:
            n = self.blocks[k]
            if n.get("group") in groups and n.get("row") == 1:
                required.add(k)
            if n["kind"] == "text" and n["section"] in required and (MARKER.search(n["text"]) or len(n["text"]) < 300):
                required.add(k)
        return [k for k in pool if k in required], len(matched) > 1

    def resolve_one(self, key, candidates, reason, label):
        if len(candidates) != 1:
            self.bind(key, [], "目标缺失或有歧义", label, True)
            return
        dest = candidates[0]
        targets, uncertain = self.relevant(key, dest)
        if reason == "超链接或交叉引用" and uncertain:
            # The destination of a real bookmark can be certain even when a
            # single metric cannot be chosen from the table at that location.
            self.bind(key, [dest], reason, label)
            self.bind(key, [], "引用范围需核实", label, True)
        else:
            self.bind(key, targets, reason, label, uncertain)

    def resolve_all(self):
        fixed = self.config.get("references", {})
        for key, b in self.blocks.items():
            if b["kind"] in ("figma", "figma-comment", "visual"):
                self.bind(b["parent"], [key], "对应观察")
                continue
            if key in fixed:
                if not fixed[key]:
                    raise ValueError("引用校正清单为空 " + key)
                for rule in fixed[key]:
                    if not rule.get("basis") or not rule.get("to") or (rule.get("quote") and rule["quote"] not in b["text"]):
                        raise ValueError("引用校正需要目标和依据")
                    self.bind(key, rule["to"], rule["basis"], rule.get("quote", ""))
            doc = b["doc"]
            text = b["text"]
            urls = set(FIGMA.findall(text))
            for link in b.get("links", []):
                target = link["target"]
                if FIGMA.fullmatch(target):
                    urls.add(target)
                    continue
                if key in fixed or link.get("prior"):
                    continue
                if target.startswith(("https:", "http:", "mailto:")):
                    self.bind(key, [], "普通外链", target)
                    continue
                location, _, anchor = unquote(target).partition("#")
                other_id = doc
                if location:
                    other = self.files.get(norm(location.replace("\\", "/").rsplit("/", 1)[-1]))
                    if not other:
                        self.bind(key, [], "外部资料未提供", target, True)
                        continue
                    other_id = other["id"]
                if anchor:
                    choices = self.marks.get((other_id, anchor)) or self.folded_marks[other_id, anchor.casefold()]
                else:
                    choices = []
                self.resolve_one(key, choices, "超链接或交叉引用", target)
            for url in sorted(urls):
                evidence = [entry for entry in self.config.get("observations", [])
                            if entry.get("source") == key and entry.get("kind") == "figma"
                            and entry.get("url") == url and entry.get("complete") is True]
                self.bind(key, [], "Figma 交互", url, not evidence)
                b.setdefault("risk", []).append("Figma")
            if key in fixed or b["kind"] == "heading" or b.get("auxiliary"):
                continue
            for match in CITATION.finditer(text):
                number = section_number(match[1] or match[2])
                self.resolve_one(key, self.by_number[doc, number], "章节号", match[0])
            if not CITATION.search(text) and re.search("见|参考|按上述|参照", text):
                titles = [t for name, t in self.names[doc] if len(name) > 1 and name in norm(text)
                          and t != b["section"]]
                if titles or re.search("详见|参见|按上述|见表|见附录", text) and not b.get("links"):
                    self.resolve_one(key, titles, "章节名称", text[:120])
            explicit = [e for e in self.edges.get(key, ()) if e["reason"] == "超链接或交叉引用"]
            numbered = [e for e in self.edges.get(key, ()) if e["reason"] == "章节号"]
            if explicit and numbered:
                linked = {k for e in explicit for k in e["to"]}
                if any(not linked.intersection(e["to"]) for e in numbered):
                    for edge in explicit + numbered:
                        edge["unresolved"] = True
                    self.bind(key, [], "显示文字与实际跳转不一致", text[:160], True)
        unknown = (set(fixed) | set(self.config.get("headings", {}))) - self.blocks.keys()
        if unknown:
            raise ValueError("过期的来源定位 " + str(sorted(unknown)))

    def auto_items(self):
        items = {}
        owners = {}
        active = {}
        numbered = {}
        for key, b in self.blocks.items():
            doc = self.docs[b["doc"]]
            if doc["basis"] == "待归属" or b.get("auxiliary") or doc["role"] == "Excel":
                continue
            context = [self.blocks[k].get("title", "") for k in b["ancestors"]]
            if any(REFERENCE_TITLE.search(name) for name in context):
                continue
            if b.get("requirement_code"):
                owner = doc["scope"], key
                code = b["requirement_code"]
                title = next((v.split(":")[0] for v in b["cells"][1:] if ":" in v),
                             next((v[:80] for v in b["cells"][1:] if v), code))
                items[owner] = self.make_item(code, title[:120], doc["scope"])
            elif b.get("parent") and b["parent"] in owners:
                owner = owners[b["parent"]]
            else:
                title = b.get("title", b["text"]).strip()
                req = REQUIREMENT.search(title[:120]) if b["kind"] == "heading" else REQUIREMENT.match(title)
                parent = next((active[b["doc"], k] for k in reversed(b["ancestors"])
                               if (b["doc"], k) in active), None)
                owner = active.get((b["doc"], b["section"]), parent)
                if req:
                    code = req[0]
                    subject = norm(title[req.end():]).strip(" :：-、")
                    if not owner or norm(items[owner]["code"]) != norm(code):
                        # A matching number alone never establishes cross-file identity.
                        owner = doc["scope"], key
                        if subject and doc["role"] in ("FS", "PRD"):
                            signature = (doc["scope"], norm(code), subject)
                            other = "FS" if doc["role"] == "PRD" else "PRD"
                            peers = numbered.get((signature, other), [])
                            if len(peers) == 1 and not numbered.get((signature, doc["role"])):
                                peer_doc, peer_key = peers[0]
                                if compatible_versions(peer_doc, doc):
                                    owner = peer_key
                            numbered.setdefault((signature, doc["role"]), []).append((doc, owner))
                        items.setdefault(owner, self.make_item(code, title[:120], doc["scope"]))
                elif b["kind"] == "heading":
                    leaf = not self.children.get(key)
                    if parent and not items[parent]["inferred"]:
                        owner = parent
                    elif not SUBPART.fullmatch(title) and (FUNCTION.search(title) or
                                                           (leaf and parent is None)):
                        owner = doc["scope"], key
                        items[owner] = self.make_item(key, title or b.get("old") or b["at"], doc["scope"], inferred=True)
                    else:
                        owner = parent
                elif owner is None and b["section"] == b["doc"] and not self.children.get(b["doc"]):
                    owner = doc["scope"], b["doc"]
                    items.setdefault(owner, self.make_item(b["doc"], doc["file"], doc["scope"], True))
            if owner:
                items[owner]["core"].append(key)
                owners[key] = owner
                active[b["doc"], b["section"]] = owner
        return [v for v in items.values() if v["core"]]

    @staticmethod
    def make_item(code, title, scope, inferred=False):
        return {"code": code, "scope": scope, "title": title, "inferred": inferred,
                "core": [], "include": [], "decisions": []}

    def build_items(self):
        if "items" in self.config:
            items = []
            for spec in self.config["items"]:
                core = spec["core"]
                if not core:
                    raise ValueError("工作项须指向原文")
                scope = self.docs[self.blocks[core[0]]["doc"]]["scope"]
                item = self.make_item(spec["code"], spec["title"], scope, spec.get("inferred", False))
                item.update(core=list(dict.fromkeys(core)), include=spec.get("include", []),
                            facts=spec.get("facts", []))
                items.append(item)
        else:
            items = self.auto_items()
        seen = set()
        for item in items:
            if not item["code"].strip() or not item["title"].strip():
                raise ValueError("工作项需要可定位的编号和标题")
            item["id"] = "I" + digest(item["scope"] + "\0" + item["code"] + "\0" + item["core"][0])[:14]
            if item["id"] in seen:
                raise ValueError("同一业务范围的工作项编号重复 " + item["code"])
            seen.add(item["id"])
            self.expand(item)
            self.decide(item)
        return items

    def expand(self, item):
        """Breadth-first expansion with one copy per evidence block, including cyclic refs."""
        core = item["core"]
        queue = list(core) + list(item["include"])
        roots = set(queue)
        parents = set()
        for key in core:
            for parent in self.blocks[key]["ancestors"]:
                if parent in parents:
                    continue
                parents.add(parent)
                queue.append(parent)
                for other in self.sections[parent]:
                    info = self.blocks[other]
                    if info["kind"] == "text" and re.search("本章|本节|所有|均须|均需|通用|统一适用", info["text"]):
                        queue.append(other)
        seen = set()
        position = 0
        while position < len(queue):
            key = queue[position]
            position += 1
            if key in seen:
                continue
            seen.add(key)
            b = self.blocks[key]
            doc = self.docs[b["doc"]]
            if doc["scope"] != item["scope"] or doc["basis"] == "待归属":
                raise ValueError("工作项包含其他业务范围的内容 " + key)
            if b["kind"] == "row":
                group = self.groups[b["doc"], b["group"]]
                queue.append(group[0])
                queue.extend(b.get("header_ids", ()))
                if self.blocks[group[0]]["kind"] == "sheet" and len(group) > 1:
                    queue.append(group[1])
            for edge in self.edges.get(key, ()):
                if edge["unresolved"]:
                    continue
                # A glossary or generic "see also" link on a definition is useful
                # for navigation, but should not pull in its entire link graph.
                if key not in roots and edge["reason"] == "超链接或交叉引用" and not (
                    b["kind"] == "row" or "note-" in edge["label"]
                    or re.search(r"按|口径|公式|除外|适用|条件|另见|见表|取值|定义|依赖|单位|参照|详见|"
                                 r"\b(?:must|shall|unless|requires?|defined by|specified in)\b",
                                 b["text"], re.I)
                ):
                    continue
                queue.extend(edge["to"])
        direct = set(core)
        item["include"] = list(dict.fromkeys(k for k in queue if k not in direct))

    def decide(self, item):
        groups = defaultdict(list)
        included = set(item["core"] + item["include"])
        for key in item["core"] + item["include"]:
            block = self.blocks[key]
            if block["kind"] in ("figma-comment", "heading") or (block["kind"] == "figma" and
                    block["observation"].get("complete") is not True):
                continue
            for line in block["text"].splitlines():
                match = re.fullmatch(r"\s*([^：:\n|]{1,32})[：:]\s*(.{1,240})", line)
                if match:
                    groups[match[1].strip()].append((key, match[2].strip()))
        for fact in item.get("facts", []):
            values = []
            for entry in fact["candidates"]:
                key, value = entry["block"], entry["value"]
                if key not in included or value not in self.blocks[key]["text"]:
                    raise ValueError("裁决值必须逐字来自当前工作项 " + key)
                candidate = self.blocks[key]
                if candidate["kind"] == "figma-comment" or (candidate["kind"] == "figma" and
                        candidate["observation"].get("complete") is not True):
                    raise ValueError("评论或未核实的原型不能参与裁决")
                values.append((key, value))
            groups[fact["name"]] = values
        for field, entries in groups.items():
            if len({v for _, v in entries}) < 2:
                continue
            records = []
            for key, val in entries:
                block = self.blocks[key]
                role = "Figma" if block["kind"] == "figma" else self.docs[block["doc"]]["role"]
                records.append({"source": key, "value": val, "role": role})
            chosen = None
            versions = {self.docs[self.blocks[key]["doc"]]["version"] for key, _ in entries}
            confirmed = {v for v in versions if not v.startswith("文件快照 ")}
            contexts = {tuple(norm(self.blocks[parent].get("title", "")) for parent in self.blocks[key]["ancestors"])
                        for key, _ in entries}
            scoped_fact = any(f["name"] == field for f in item.get("facts", []))
            comparable = len(confirmed) <= 1 and (len(contexts) == 1 or scoped_fact)
            applicable_groups = self.priority if comparable else ()
            for group in applicable_groups:
                applicable = [r for r in records if r["role"] in group]
                if not applicable:
                    continue
                if len({r["value"] for r in applicable}) == 1 and not any(
                    self.blocks[r["source"]].get("pending") for r in applicable
                ):
                    chosen = applicable[0]
                break
            item["decisions"].append({"name": field, "chosen": chosen, "candidates": records})
