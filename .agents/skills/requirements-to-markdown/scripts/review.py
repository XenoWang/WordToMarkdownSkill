"""Prepare independent, bounded review packets from the actual Markdown files."""
from collections import Counter, defaultdict
from html import unescape
from itertools import groupby, islice
import json
import re
from pathlib import Path

from capture import digest, encode, file_digest, load_json, new_folder, read_json, read_lines, write_json

ANCHOR = re.compile(r"^<!-- evidence ([A-Za-z0-9-]+) -->\n", re.M)
CRITICAL = re.compile(
    r"(?:https?://|[.][.]/)[^\s)]+|[<>=≥≤≠±%‰＋+−-]+|\d+(?:[.,]\d+)*"
    r"|未|否|严禁|禁止|不得|不能|不含|不可|非|不|无|仅|必须|允许|禁止|排除|除外|否则|或|且|至多|至少|大于|小于|等于"
    r"|工作日|自然日|日|年|月|季度|周|天|小时|分钟|毫秒|秒|万元|元|笔|次|人|千克|公斤|克|米"
    r"|\b(?i:not|unless|and|or|must|except|kg|ms|days?|hours?)\b"
)
SEAMS = re.compile(r"\n|[。！？!?；;](?:[”’])?|[.]\s")
RULES = {
    "shallow": "浅验。逐项比较原文、输出、归属和关键条件。疑点标 ESCALATE，禁止依据命中率直接通过。",
    "deep": "深验。先独立读取原文位置及所列证据，再核对条件、例外、数值、表头、修订、链接目标与适用范围。证据缺失标 BLOCKED 或 INCONCLUSIVE。",
}


def canonical(value):
    return unescape(value.replace("<br>", "\n").replace("\\|", "|").replace("\\\\", "\\")).strip()


def match_score(left, right):
    """Ordered local 3-gram Dice, linear in length even for repeated page content."""
    if left == right:
        return 1.0
    if min(len(left), len(right)) < 3:
        return 0.0
    def grams(text):
        return Counter(text[i:i+3] for i in range(len(text)-2))
    common = sum((grams(left) & grams(right)).values())
    return 2 * common / (len(left) + len(right) - 4)


class Tokens:
    def __init__(self, tokenizer_file=None):
        self.encoder = None
        self.method = "utf8-byte-upper-bound"
        if tokenizer_file:
            from tokenizers import Tokenizer
            source = Path(tokenizer_file)
            self.encoder = Tokenizer.from_file(str(source))
            self.encoder.no_padding()
            self.encoder.no_truncation()
            self.method = "tokenizer.json:" + file_digest(source)

    def size(self, text):
        if self.encoder is None:
            return len(text.encode("utf-8"))
        return len(self.encoder.encode(text, add_special_tokens=False).ids)

    def take(self, text, limit, tail=False, semantic=True):
        """Choose the last complete clause that fills at least half the window."""
        if limit < 1 or not text:
            return ""
        if self.encoder is None:
            sample = text[-limit:] if tail else text[:limit]
            raw = sample.encode("utf-8")
            picked = (raw[-limit:] if tail else raw[:limit]).decode("utf-8", "ignore")
        else:
            lo, hi = 0, min(len(text), max(4096, limit * 16))
            while lo < hi:
                mid = (lo + hi + 1) // 2
                candidate = text[-mid:] if tail else text[:mid]
                if self.size(candidate) <= limit:
                    lo = mid
                else:
                    hi = mid - 1
            picked = text[len(text)-lo:] if tail else text[:lo]
        if semantic and not tail and len(picked) < len(text):
            boundary = max((m.end() for m in SEAMS.finditer(picked)), default=0)
            if boundary >= len(picked) / 2:
                picked = picked[:boundary]
        return picked


def parse_view(path):
    if not path.is_file():
        return {}, ["文件缺失"]
    text = load_json(path)
    markers = list(ANCHOR.finditer(text))
    issues = []
    found = {}
    if not markers or text[:markers[0].start()].strip():
        issues.append("存在无来源标记的内容")
    for i, marker in enumerate(markers):
        key = marker[1]
        if key in found:
            issues.append("重复证据段 " + key)
        end = markers[i+1].start() if i+1 < len(markers) else len(text)
        found[key] = text[marker.end():end].rstrip()
    return found, issues


def check_capture(folder, manifest, assets=True):
    paths = dict(manifest["hashes"])
    if assets:
        for doc in manifest["sources"]:
            paths.update(doc["assets"])
    for name, expected in paths.items():
        if not (folder / name).is_file() or file_digest(folder / name) != expected:
            raise ValueError("来源证据已变化，请从原件重新生成 " + name)


def source_excerpt(block):
    parts = [block["text"]]
    if "old" in block:
        parts.insert(0, "修订前 " + block["old"] + "\n修订后")
    for name in ("notes", "changes", "spans", "links", "values", "observation"):
        if block.get(name):
            parts.append(name + " " + encode(block[name]))
    return "\n".join(parts)


def view_records(folder, manifest, issues, outputs):
    projected = read_lines(folder / "projection.jsonl")

    for filename, group in groupby(projected, lambda x: x["file"]):
        target = folder / filename
        view, errors = parse_view(target)
        outputs[filename] = file_digest(target) if target.is_file() else None
        parts = list(group)
        if list(view) != [entry["key"] for entry in parts]:
            errors.append("证据段缺失、新增或顺序改变")
        for reason in errors:
            issues.append({"at": filename, "reason": reason})
        for record in parts:
            record["actual"] = view.get(record["key"], "")
            record["structural"] = bool(errors)
            yield record


def comparisons(folder, manifest, issues, outputs, threshold, promote):
    blocks = {b["id"]: b for b in read_lines(folder / "blocks.jsonl")}
    docs = {d["id"]: d for d in manifest["sources"]}
    items = {i["id"]: i for i in manifest["items"]}
    supplement = {key: set(item['include']) for key, item in items.items()}
    for record in view_records(folder, manifest, issues, outputs):
        key, module = record["key"], record["module"]
        expected, actual = record["expected"], record["actual"]
        left, right = canonical(expected), canonical(actual)
        score = match_score(left, right)
        critical = CRITICAL.findall(left) != CRITICAL.findall(right)
        flags, gaps, pictures = [], [], []
        if not actual or record["structural"]:
            flags.append("文件结构异常")
        if score < threshold:
            flags.append("低匹配")
        if left != right:
            flags.append("落盘内容差异")
        if critical:
            flags.append("关键字符或目标差异")
        b = blocks.get(key)
        item = items.get(module)
        binding = manifest["work_items"].get(key, [])
        if b:
            doc = docs[b["doc"]]
            if b["kind"] == "row" and expected != actual:
                critical = True
                flags.append("表格内容或转义差异")
            where = doc["file"] + " · " + b["at"]
            source = source_excerpt(b)
            flags.extend(b.get("risk", []))
            if b.get("needs"):
                gaps.append("视觉证据未完成")
            if b.get("pending"):
                gaps.append("未决修订")
            edges = manifest["edges"].get(key, [])
            if edges:
                flags.append("引用核对")
                source += "\n引用 " + encode(edges)
                gaps += [e["reason"] for e in edges if e["unresolved"]]
            if b.get("page_image"):
                pictures.append(b["page_image"])
            if b.get("changes") or b.get("notes") or b.get("needs"):
                for office in doc.get("office", []):
                    if office.get("render"):
                        pictures.append(office["render"])
                    pictures.extend(office.get("views", {}).values())
            pictures += b.get("assets", [])
            header = " | ".join(b.get("header", []))
            if b["kind"] == "row" and header and (b.get("spans") or len(b.get("cells", [])) != len(b["header"])):
                flags.append("表头与行关系")
            # Link-only excerpts still need the actual reference and source locator.
            link_only = bool(item and key in supplement[module] and record["file"].startswith("work-items/"))
            if link_only:
                source = "引用目标 " + key + " " + where
            elif b["text"].strip() and b["kind"] not in ("row",) and b["text"].strip() not in right:
                flags.append("原文片段未直接命中")
            version = doc["sha256"]
        else:
            where = "工作项 " + module
            header = ""
            source = encode({"code": item["code"], "title": item["title"], "scope": item["scope"],
                             "decisions": item["decisions"], "core_count": len(item["core"])})
            binding = [module]
            flags.append("工作项边界与裁决")
            if any(not d["chosen"] for d in item["decisions"]):
                gaps.append("口径待确认")
            version = digest(encode(item))
        table = b if b and b["kind"] == "row" and not link_only else None
        if item:
            binding = [module]
        ident = record["file"] + "#" + key
        if ident in promote:
            flags.append("浅验升级")
        level = "deep" if flags or gaps else "shallow"
        yield {"module": module, "level": level, "id": key, "target": ident, "at": where,
               "source": source, "markdown": actual, "header": header, "table": table, "score": round(score, 6),
               "risk": list(dict.fromkeys(flags)), "gaps": sorted(set(gaps)),
               "assets": list(dict.fromkeys(pictures)), "related": binding, "version": version,
               "difference": expected != actual, "critical": critical or not actual or record["structural"]}


def table_sections(record, tokens, capacity):
    """Pair each wide-table column with its actual heading and value within the budget."""
    table = record.get("table")
    if not table or tokens.size(encode([record["source"], record["markdown"]])) < capacity * .7:
        yield record
        return
    lines = record["markdown"].splitlines()
    start = next((i for i, line in enumerate(lines) if line.startswith("| ")), None)
    if start is None or len(lines) < start + 3:
        yield record
        return
    def cells(line):
        return re.split(r"(?<!\\)\|", line.strip()[1:-1])

    headers, dividers, values = [cells(line) for line in lines[start:start+3]]
    if len(headers) != len(dividers) or len(values) != len(headers):
        yield record
        return
    original = table["cells"]
    heading = table.get("header", [])
    if len(values) < len(original):
        yield record
        return
    # Keep annotations and formula details as evidence even when the row is split.
    metadata = record["source"][len(table["text"]):].strip()
    rest = "\n".join(lines[:start] + lines[start+3:]).strip()
    if rest or metadata:
        yield {**record, "header": "", "source": metadata or record["at"], "markdown": rest,
               "part": "locator"}
    for index, (name, sep, val) in enumerate(zip(headers, dividers, values)):
        source_name = heading[index] if index < len(heading) else f"列 {index+1}"
        body = original[index] if index < len(original) else ""
        yield {**record, "header": f"列 {index+1} · {source_name}",
               "source": body, "part": f"column-{index+1}",
               "markdown": f"|{name}|\n|{sep}|\n|{val}|"}


def split_record(row, tokens, capacity):
    """Split oversized source/output pairs at boundaries. No silent truncation of core text."""
    base = {k: row[k] for k in ("id", "at", "risk", "gaps", "assets", "score")}
    source, result = row["source"], row["markdown"]
    if row["header"]:
        if tokens.size(encode(row["header"])) < capacity // 2:
            base["header"] = row["header"]
        else:
            base["header"] = "超宽表头，按 id 对照 blocks.jsonl 中完整 header，逐列深验"
            source = "完整表头 " + row["header"] + "\n" + source
    prefix = digest(row["target"] + row.get("part", ""))[:16]
    size = tokens.size(encode(base))
    if size + 192 >= capacity:
        raise ValueError("证据定位超过单片预算，请调大预算 " + row["id"])
    # Keep the complete pair together whenever it fits, including Markdown
    # punctuation that follows a literal match at the end of a table row.
    if len(source) + len(result) <= capacity * 12:
        whole = {**base, "unit": prefix + "-1", "source": source,
                 "markdown": result, "offsets": [0, 0]}
        if tokens.size(encode(whole)) <= capacity:
            yield whole
            return
    i = a = b = 0
    while a < len(source) or b < len(result) or i == 0:
        budget = (capacity - size - 96) // 2
        # Align long literal source text with the actual Markdown body. Metadata
        # preceding it must not offset every subsequent sentence by a whole line.
        literal = result.find(source) if i == 0 and source and len(source) > 128 else -1
        if i == 0:
            aligned = literal >= 0 and tokens.size(result[:literal]) < budget // 2
            offset = literal
        while True:
            # Bound the slice as well as the output, even for a multi-megabyte paragraph.
            window = budget * (16 if tokens.encoder else 1) + 8
            lhs = tokens.take(source[a:a+window], budget)
            if aligned and lhs:
                available = budget - (tokens.size(result[:offset]) if i == 0 else 0)
                if available >= 8:
                    lhs = tokens.take(source[a:a+window], available)
                    rhs = result[b:offset + a + len(lhs)]
                else:
                    aligned = False
            if not aligned or not lhs:
                rhs = tokens.take(result[b:b+window], budget)
            if a + len(lhs) == len(source) and len(result) - b - len(rhs) <= 48:
                rhs = result[b:]
            chunk = {**base, "unit": f"{prefix}-{i+1}", "source": lhs, "markdown": rhs,
                     "offsets": [a, b]}
            if tokens.size(encode(chunk)) <= capacity:
                break
            budget = int(budget * .75)
            if budget < 4:
                raise ValueError("无法切分，请增大预算 " + row["id"])
        if not (lhs or rhs) and (a < len(source) or b < len(result)):
            raise ValueError("分词器未取得进展 " + row["id"])
        a += len(lhs)
        b += len(rhs)
        i += 1
        yield chunk


def packets(rows, tokens, limits, overlap, config_hash):
    """Each module here is exactly one work item/view or one physical chapter."""
    for (file, module), group in groupby(rows, lambda r: (r["target"].split("#")[0], r["module"])):
        entries = []
        for record in group:
            if record["header"] and tokens.size(encode(record["header"])) >= (min(limits.values()) - 640 - overlap*2) // 2:
                record["level"] = "deep"
                record["risk"].append("超宽表格需核对完整表头")
            level = record["level"]
            reserve = 640 + overlap * 2
            cap = limits[level] - reserve
            for part in table_sections(record, tokens, cap):
                for unit in split_record(part, tokens, cap):
                    entries.append((level, unit, record))
        pos = 0
        while pos < len(entries):
            first = pos
            level = entries[pos][0]
            limit = limits[level]
            prefix = {"module": module, "file": file, "tier": level, "instruction": RULES[level]}
            used = 640 + overlap * 2
            while pos < len(entries) and entries[pos][0] == level:
                cost = tokens.size(encode(entries[pos][1])) + 1
                if pos > first and used + cost > limit:
                    break
                used += cost
                pos += 1
            while True:
                chosen = entries[first:pos]
                previous = entries[first - 1][1] if first else {}
                following = entries[pos][1] if pos < len(entries) else {}
                prior = tokens.take(previous.get("source") or previous.get("markdown", ""), overlap, tail=True)
                after = tokens.take(following.get("source") or following.get("markdown", ""), overlap)
                body = {**prefix, "context_only_before": prior,
                        "core": [unit for _, unit, _ in chosen], "context_only_after": after}
                binding = digest(encode([config_hash, *[r["version"] for _, _, r in chosen]]))
                pid = digest(encode([body, binding]))
                payload = encode({"packet": pid, **body}) + "\n"
                measured = tokens.size(payload)
                if measured <= limit:
                    break
                if pos - first > 1:
                    pos -= 1
                    continue
                raise ValueError("片段包含大量转义字符，请调大预算或减少重叠 " + chosen[0][1]["id"])
            meta = {"packet": pid, "tier": level, "tokens": measured, "limit": limit, "file": file,
                    "module": module, "sha256": digest(payload),
                    "units": [u["unit"] for _, u, _ in chosen],
                    "unit_targets": {u["unit"]: r["target"] for _, u, r in chosen},
                    "unit_items": {u["unit"]: r["related"] for _, u, r in chosen},
                    "unit_failures": [u["unit"] for _, u, r in chosen if r["critical"]],
                    "gap_targets": sorted({r["target"] for _, _, r in chosen if r["gaps"]}),
                    "targets": list(dict.fromkeys(r["target"] for _, _, r in chosen)),
                    "items": sorted({v for _, _, r in chosen for v in r["related"]}),
                    "gaps": sorted({v for _, _, r in chosen for v in r["gaps"]}),
                    "critical": any(r["critical"] for _, _, r in chosen),
                    "difference": any(r["difference"] for _, _, r in chosen)}
            yield meta, payload

def prepare(folder, target, shallow=6500, deep=4200, overlap=240, threshold=0.96,
            tokenizer=None, promote=()):
    if not 0 < threshold <= 1 or overlap < 16 or min(shallow, deep) < 1600 + 2 * overlap:
        raise ValueError("需满足 0 < threshold <= 1，overlap >= 16，各层预算至少 1600 + 2 × overlap")
    tokens = Tokens(tokenizer)
    manifest = read_json(folder / "manifest.json")
    check_capture(folder, manifest)
    issues, outputs = [], {}
    for d in manifest["sources"]:
        issues.extend({"at": d["file"] + " " + e["at"], "reason": e["reason"]} for e in d["issues"])
    if not manifest["items"]:
        issues.append({"at": "工作项", "reason": "没有划定工作项"})
    limits = {"shallow": shallow, "deep": deep}
    rows = comparisons(folder, manifest, issues, outputs, threshold, promote)
    config_hash = digest(encode([manifest["hashes"]["config.json"], limits, threshold, overlap, tokens.method]))
    counts = Counter()
    with new_folder(target) as out:
        (out / "packets").mkdir()
        with (out / "queue.jsonl").open("w", encoding="utf-8", newline="\n") as queue:
            for meta, text in packets(rows, tokens, limits, overlap, config_hash):
                (out / "packets" / (meta["packet"] + ".json")).write_bytes(text.encode("utf-8"))
                queue.write(encode(meta) + "\n")
                counts[meta["tier"]] += 1
        if not counts:
            issues.append({"at": "批次", "reason": "没有可回验内容"})
        snapshot = {"manifest": file_digest(folder / "manifest.json"), "outputs": outputs,
                    "tokenizer": tokens.method, "overlap": overlap, "limits": limits,
                    "queue": file_digest(out / "queue.jsonl"), "threshold": threshold,
                    "packets": dict(counts), "issues": issues}
        write_json(out / "snapshot.json", snapshot)
    return {"packets": dict(counts), "meter": tokens.method, "issues": len(issues),
            "status": "待 Agent 回验"}


def checked_packet(queue_dir, meta):
    pid = meta["packet"]
    if not isinstance(pid, str) or not re.fullmatch(r"[a-f0-9]{64}", pid):
        raise ValueError("回验包标识无效")
    content = (queue_dir / "packets" / (pid + ".json")).read_bytes()
    if digest(content) != meta["sha256"]:
        raise ValueError("回验材料发生变化 " + pid)
    packet = json.loads(content)
    if packet["packet"] != pid or [unit["unit"] for unit in packet["core"]] != meta["units"]:
        raise ValueError("回验包与清单的核心单元不一致 " + pid)
    return packet


def packet_at(queue_dir, index):
    """Read one unit of work without exposing the rest of a long queue to the agent."""
    if index < 1:
        raise ValueError("回验包序号从 1 开始")
    queue = queue_dir / "queue.jsonl"
    snapshot = read_json(queue_dir / "snapshot.json")
    if file_digest(queue) != snapshot["queue"]:
        raise ValueError("回验清单发生变化")
    with queue.open(encoding="utf-8-sig") as handle:
        line = next(islice(handle, index - 1, None), None)
    if line is None:
        raise ValueError("回验包序号超过清单范围")
    return checked_packet(queue_dir, json.loads(line))


def read_receipts(path):
    if not path:
        return {}
    files = [path]
    if path.is_dir():
        files = sorted(f for f in path.iterdir() if f.is_file() and f.suffix.lower() in {".jsonl", ".json"})
    receipts = {}
    for file in files:
        single = file.suffix.lower() == ".json"
        records = [read_json(file)] if single else read_lines(file)
        for result in records:
            if not isinstance(result, dict) or not isinstance(result.get("packet"), str):
                raise ValueError(f"回执缺少有效的 packet 标识 {file.name}")
            key = result["packet"]
            if single and re.fullmatch(r"[0-9a-fA-F]{64}", file.stem) and file.stem.lower() != key:
                raise ValueError(f"回执文件名与包标识不符 {file.name}")
            if key in receipts:
                raise ValueError("回执重复 " + key)
            receipts[key] = result
    return receipts


def receipt_status(receipt, meta, packet):
    if receipt is None:
        return "PENDING"
    if not isinstance(receipt.get("agent"), str) or not receipt["agent"].strip():
        raise ValueError("回执缺少 Agent 名称")
    checks = receipt.get("checks", [])
    if sorted(c["unit"] for c in checks) != sorted(meta["units"]):
        raise ValueError("回执遗漏或重复核心单元 " + meta["packet"])
    by_id = {unit["unit"]: unit for unit in packet["core"]}
    statuses = []
    for result in checks:
        status = result["status"]
        if status not in ("PASS", "FAIL", "BLOCKED", "INCONCLUSIVE", "ESCALATE"):
            raise ValueError("无效回验状态 " + status)
        if status == "ESCALATE" and meta["tier"] != "shallow":
            raise ValueError("深验分歧请填写具体结果")
        evidence = result.get("evidence", "")
        if not isinstance(evidence, str) or not evidence.strip():
            raise ValueError("回执须逐项提供证据或阻塞原因")
        if status == "PASS":
            unit = by_id[result["unit"]]
            quote = result.get("quote")
            if not isinstance(quote, str) or not quote.strip() or quote not in (unit["source"] or unit["markdown"]):
                raise ValueError("回验摘录不在原文片段内 " + result["unit"])
            where = result.get("source_at")
            if meta["tier"] == "deep" and (not isinstance(where, str) or not where.strip()):
                raise ValueError("深验需要独立来源位置 " + result["unit"])
        statuses.append(status)
    return worst(statuses)


def worst(statuses):
    present = set(statuses)
    for name in ("FAIL", "BLOCKED", "ESCALATE", "INCONCLUSIVE", "PENDING"):
        if name in present:
            return name
    return "PASS" if present else "BLOCKED"


def summarize(folder, queue_dir, answers, target):
    snapshot = read_json(queue_dir / "snapshot.json")
    manifest = read_json(folder / "manifest.json")
    if snapshot["manifest"] != file_digest(folder / "manifest.json"):
        raise ValueError("回验快照对应的来源版本已变化")
    check_capture(folder, manifest)
    if snapshot["queue"] != file_digest(queue_dir / "queue.jsonl"):
        raise ValueError("回验清单发生变化")
    for name, expected in snapshot["outputs"].items():
        path = folder / name
        if (file_digest(path) if path.is_file() else None) != expected:
            raise ValueError("落盘文件已变化，请重新分片 " + name)
    receipts = read_receipts(answers)
    states, item_states, detailed = Counter(), defaultdict(list), []
    agent_states = Counter()
    escalations, unresolved = set(), set()
    for meta in read_lines(queue_dir / "queue.jsonl"):
        pid = meta["packet"]
        packet = checked_packet(queue_dir, meta)
        receipt = receipts.pop(pid, None)
        agent_status = receipt_status(receipt, meta, packet)
        agent_states[agent_status] += 1
        if receipt:
            for check in receipt["checks"]:
                if check["status"] == "ESCALATE":
                    escalations.add(meta["unit_targets"][check["unit"]])
        status = "FAIL" if meta["critical"] else agent_status
        unresolved.update(meta["gap_targets"])
        states[status] += 1
        verdicts = {c["unit"]: c["status"] for c in receipt["checks"]} if receipt else {}
        for unit, related in meta["unit_items"].items():
            verdict = "FAIL" if unit in meta["unit_failures"] else verdicts.get(unit, "PENDING")
            for item in related:
                item_states[item].append(verdict)
        detailed.append({"packet": pid, "tier": meta["tier"], "status": status,
                         "file": meta["file"], "targets": meta["targets"],
                         "critical": meta["critical"], "agent_status": agent_status,
                         "gaps": meta["gaps"], "receipt": receipt})
    if receipts:
        raise ValueError("收到过期或其他批次回执 " + next(iter(receipts)))
    issues = snapshot["issues"]
    status = worst(list(states) + (["BLOCKED"] if issues else []))
    by_item = {i["id"]: worst(item_states[i["id"]]) for i in manifest["items"]}
    summary = {"conversion": status, "counts": dict(states), "packets": len(detailed),
               "agent_counts": dict(agent_states), "items": by_item, "open_evidence": sorted(unresolved),
               "promote": sorted(escalations), "issues": issues}
    with new_folder(target) as out:
        write_json(out / "summary.json", summary)
        with (out / "results.jsonl").open("w", encoding="utf-8") as handle:
            for entry in detailed:
                handle.write(encode(entry) + "\n")
        lines = ["# Agent 回验", "", f"转写核对　{status}", "",
                 f"总片数　{len(detailed)}　{encode(dict(states))}",
                 f"Agent 未回验　{agent_states['PENDING']}　待升级位置　{len(escalations)}",
                 f"业务证据待确认位置　{len(unresolved)}", "", "## 工作项", ""]
        for item in manifest["items"]:
            lines.append(f'- {item["code"]} · {item["title"]}　{by_item[item["id"]]}')
        lines += ["", "## 未决及异常", ""]
        lines += [f'- {e["at"]}　{e["reason"]}' for e in issues]
        for entry in detailed:
            if entry["status"] != "PASS" or entry["gaps"]:
                lines.append(f'- {entry["packet"]}　{entry["file"]}　{entry["status"]}　'
                             + "、".join(entry["gaps"]))
        (out / "verification.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return summary
