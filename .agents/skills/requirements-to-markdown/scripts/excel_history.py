"""Read-only Excel snapshots and source-preserving release log extraction."""
from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from datetime import date
from zipfile import BadZipFile

from openpyxl.utils.cell import coordinate_to_tuple, get_column_letter, range_boundaries

from capture import Capture, digest, encode, file_digest, read_json
from workbooks import workbook


def norm(text):
    return re.sub(r"[\s·_：:【】\[\]“”‘’《》]+", "", unicodedata.normalize("NFKC", str(text)).casefold())


def shown(cell):
    if not cell:
        return ""
    value = cell.get("display", cell.get("raw", ""))
    if "formula" in cell:
        return "=" + cell["formula"] + " → " + (value if cell.get("has_cache") else "缓存缺失")
    return value


def read_book(path, folder):
    if path.is_dir():
        manifest = read_json(path / "manifest.json")
        doc = read_json(path / "snapshot.json")
        if (doc.get("format") != "excel-revisions/1" or
                digest(encode(doc)) != manifest.get("snapshot_sha256")):
            raise ValueError("修订快照版本或内容校验不一致")
        # JSON object keys are sorted for hashing. Preserve physical tab order separately.
        order = doc.get("sheet_order")
        if order is None:
            order = [item["name"] for item in manifest.get("inventory", [])]
        if len(order) != len(doc["sheets"]) or set(order) != set(doc["sheets"]):
            raise ValueError("工作表清单与快照不一致")
        doc["sheet_order"] = order
        doc["sheets"] = {name: doc["sheets"][name] for name in order}
        return doc
    if path.suffix.lower() not in {".xlsx", ".xlsm"}:
        raise ValueError("修订追踪支持 .xlsx、.xlsm 或已生成的修订快照目录")
    cap = Capture(path, folder, {"revisions": True, "office": False, "ocr": False})
    data = path.read_bytes()
    if digest(data) != cap.info["sha256"]:
        raise ValueError("读取前原件发生变化")
    try:
        workbook(cap, data, path.name)
    except (BadZipFile, KeyError, SyntaxError) as error:
        raise ValueError("无法读取工作簿，请检查文件格式或加密状态") from error
    if file_digest(path) != cap.info["sha256"]:
        raise ValueError("读取期间原件发生变化")
    book = {k: cap.info[k] for k in ("file", "sha256", "issues", "revision_parts")}
    book.update(format="excel-revisions/1", sheet_order=cap.info["sheets"], sheets={})
    rows = defaultdict(list)
    for block in cap.blocks:
        if block["kind"] == "row":
            rows[block["group"]].append({
                "hidden": "隐藏行" in block.get("risk", []), "values": block["values"]})
    for name in cap.info["sheets"]:
        group = f"{path.name} / {name}"
        sheet = cap.info["inventory"].get(group)
        if not sheet:
            book["sheets"][name] = {"state": "unread", "merges": [], "data": []}
        else:
            book["sheets"][name] = {**sheet, "data": rows[group]}
    return book


class Grid:
    """Sparse physical coordinates. Resolve merged labels only within their actual ranges."""
    def __init__(self, name, sheet):
        self.name = name
        self.state = sheet["state"]
        self.rows = {}
        self.hidden = set()
        self.merges = defaultdict(list)
        for ref in sheet["merges"]:
            c1, r1, c2, r2 = range_boundaries(ref)
            self.merges[c1].append((r1, r2, c2))
        for row in sheet["data"]:
            for cell in row["values"]:
                r, c = coordinate_to_tuple(cell["cell"])
                self.rows.setdefault(r, {})[c] = cell
                if row["hidden"]:
                    self.hidden.add(r)

    def get(self, r, c, merged=False):
        if c is None:
            return ""
        cell = self.rows.get(r, {}).get(c)
        if merged and not shown(cell).strip():
            for first, last, _ in self.merges.get(c, ()):
                if first <= r <= last:
                    return self.get(first, c)
        return shown(cell).strip()


LOG_NAMES = ("更新记录", "修订记录", "版本记录", "变更记录", "修改记录", "更新历史", "修订履历",
             "变更履历", "版本历史", "版本履历", "修订历史", "版本说明", "changelog", "revisionhistory")
LOG_COLUMNS = {
    "version": "版本 版本号 版本编号 版本信息 文档版本 更新版本 修订版本 发布版本 变更版本 version ver",
    "date": "日期 更新时间 更新日期 变更日期 修订日期 发布日期 修改日期 修改时间 变更时间 时间 date",
    "text": "内容 更新记录 更改内容 修订内容 变更内容 修改内容 更新内容 变动内容 修改内容备注 修改点 调整内容 变更说明 修改说明 修订说明 更新说明 更新详情 修订记录 更新事项 修改详情 变更描述 描述 change description changes",
    "note": "备注 补充说明 说明 备注说明 remark remarks",
    "sheet": "工作表 涉及表 涉及工作表 涉及页签 影响范围 页签 sheet sheet名 sheet名称 涉及sheet 修改sheet 工作表名 涉及模块 模块",
    "field": "字段 字段名 指标 指标名称 指标名 修改字段 变更字段 涉及指标",
    "old": "修改前 原值 旧值 修订前 调整前 变更前 更新前",
    "new": "修改后 新值 修订后 调整后 变更后 更新后",
    "kind": "修改类型 变更类型 操作类型 操作 动作",
    "author": "更新人 修改人 变更人 修订人 负责人 作者 author",
}
HEADINGS = {norm(label): key for key, names in LOG_COLUMNS.items() for label in names.split()}


def log_header(grid, force=False):
    named = any(n in norm(grid.name) for n in LOG_NAMES)
    fallback = None
    for r, row in grid.rows.items():
        mapping = {}
        for c, cell in row.items():
            label = re.sub(r"[/／（）()]", "", shown(cell))
            key = HEADINGS.get(norm(label))
            if key:
                mapping.setdefault(key, c)
        if not ("text" in mapping or "note" in mapping or {"old", "new"} <= mapping.keys()):
            continue
        if "version" in mapping or "date" in mapping:
            if named or force or "text" in mapping or "old" in mapping:
                return r, mapping
        elif (force or named) and (len(mapping) >= 2 or
                                  ("text" in mapping and grid.get(r, mapping["text"]) != grid.name)):
            if fallback is None or len(mapping) > len(fallback[1]):
                fallback = (r, mapping)
    return fallback


def discover(grids, choice):
    found = {name: header for name, g in grids.items()
             if (header := log_header(g, name == choice))}
    if choice:
        if choice not in found:
            raise ValueError("指定记录表不存在或没有可辨认的记录表头：" + choice)
        return choice, found[choice]
    named = [n for n in found if any(k in norm(n) for k in LOG_NAMES)]
    candidates = named or list(found)
    if len(candidates) != 1:
        raise ValueError("无法唯一确定更新记录表，请用 --log-sheet 指定。候选：" +
                         ("、".join(candidates) or "未识别到含修改说明的表头"))
    return candidates[0], found[candidates[0]]


def records(grid, header):
    start, columns = header
    ignored = {(start, c) for c in columns.values()}
    result = []
    for r in sorted(grid.rows):
        if r <= start:
            continue
        fields = {key: grid.get(r, c, key in {"version", "date", "sheet"}) for key, c in columns.items()}
        if not any(fields.values()):
            continue
        if sum(HEADINGS.get(norm(v)) == k for k, v in fields.items()) >= 2:
            ignored.update((r, c) for c in columns.values())
            continue
        # A distinct business table beneath the log must remain searchable.
        if len({norm(shown(x)) for x in grid.rows[r].values()} &
               {"指标名称", "指标名", "字段名称", "字段名", "分子", "分母", "统计周期", "指标定义", "去重规则"}) >= 2:
            break
        if not any(fields.get(k) for k in ("text", "note", "new", "old", "field", "kind", "version", "date")):
            continue
        ignored.update((r, c) for c in columns.values())
        desc = [shown(grid.rows[r].get(columns[k])) for k in ("text", "note") if fields.get(k)]
        raw = "\n".join(desc)
        ref_col = next((columns[k] for k in ("text", "note", "field", "old", "new", "version", "date")
                        if fields.get(k)), min(columns.values()))
        version, day = fields.get("version", ""), fields.get("date", "")
        result.append({"log_ref": f"{grid.name}!{get_column_letter(ref_col)}{r}", "row": r,
                       "raw_log": raw, "fields": fields, "hidden": r in grid.hidden,
                       "version": version, "date": day, "release": version or day or f"原表第{r}行"})
    if not result:
        raise ValueError("更新记录表没有可读取的记录")
    return result, ignored


def version_key(label):
    m = re.fullmatch(r"[vV]?(\d+(?:\.\d+)*)", label.strip())
    return tuple(int(n) for n in m[1].split(".")) if m else None


def day_key(label):
    match = re.fullmatch(r"(\d{4})[-./年](\d{1,2})[-./月](\d{1,2})日?(?:[ T].*)?", label.strip())
    if match:
        try:
            return date(*map(int, match.groups()))
        except ValueError:
            pass
    return None


def timeline(logs, start=None, end=None):
    groups = {}
    for log in logs:
        groups.setdefault(log["release"], []).append(log)
    order = list(groups)
    dates = {key: {day_key(x["date"]) for x in rows} for key, rows in groups.items()}
    dates_ok = all(len(ds) == 1 and None not in ds for ds in dates.values())
    versions_ok = all(x["version"] and version_key(x["version"]) for x in logs)
    reliable = False
    if versions_ok and len({version_key(k) for k in order}) == len(order):
        sorted_keys = sorted(order, key=version_key)
        known = [min(dates[k]) for k in sorted_keys if None not in dates[k] and len(dates[k]) == 1]
        reliable = known == sorted(known) and all(len(ds - {None}) <= 1 for ds in dates.values())
        if reliable:
            order, basis = sorted_keys, "按点分版本号升序，区间为日志分组约定"
    elif dates_ok and len({min(ds) for ds in dates.values()}) == len(order):
        order.sort(key=lambda k: min(dates[k]))
        reliable, basis = True, "按日期升序，同日未分版的记录并列"
    if not reliable:
        basis = "原表出现顺序，发布时间或版本次序待核"
    if (start or end) and not reliable:
        raise ValueError("发布顺序不明确，无法按版本截取。请先查看全部记录")
    if any(k and k not in groups for k in (start, end)):
        raise ValueError("查询边界不在更新记录中，需使用原始版本或日期")
    a = order.index(start) + 1 if start else 0
    b = order.index(end) + 1 if end else len(order)
    if b <= a:
        raise ValueError("查询区间为空或边界颠倒")
    selected = []
    for i in range(a, b):
        for item in groups[order[i]]:
            selected.append({**item, "previous": order[i-1] if reliable and i else None})
    return selected, basis, order


def clauses(log, names):
    raw = log["raw_log"]
    # Do not treat an auxiliary note as a second action or use its numbers as historical values.
    fields = log["fields"]
    main = fields.get("text") or fields.get("note") or raw
    breaks = ["【", "新增", "删除", "移除", "调整", "修改", "取消", "不变", "保留", *names]
    pattern = r"[；;。\n]+|[，,](?=\s*(?:" + "|".join(map(re.escape, breaks)) + "))"
    parts = [s.strip() for s in re.split(pattern, main) if s.strip()] or [main]
    for index, clause in enumerate(parts, 1):
        old, new = None, None
        if len(parts) == 1:
            old, new = fields.get("old") or None, fields.get("new") or None
        subject = clause
        match = re.search(r"(?:由|从)\s*(.+?)\s*(?:调整|变更|修改|改|替换|更新)(?:为|成|至)\s*(.+)$", clause)
        if match:
            subject = clause[:match.start()]
            if (old and old != match[1]) or (new and new != match[2]):
                fields = {**fields, "conflict": "前后值栏与文字说明不一致"}
            old, new = old or match[1], new or match[2]
        else:
            after = re.search(r"(?:调整|变更|修改|改|替换|更新)(?:为|成|至)\s*(.+)$", clause)
            if after:
                subject = clause[:after.start()]
                new = new or after[1]
        query = " ".join([fields.get("sheet", ""), fields.get("field", ""),
                          fields.get("kind", ""), subject]).strip()
        yield {"id": f"R{log['row']}-{index}", "log_ref": log["log_ref"], "release": log["release"],
               "previous": log["previous"], "date": log["date"], "raw_log": raw, "clause": clause,
               "fields": fields, "query": query, "claimed_before": old, "claimed_after": new}
