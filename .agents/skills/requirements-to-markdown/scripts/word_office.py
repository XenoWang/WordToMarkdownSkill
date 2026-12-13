"""Read-only Word COM worker. Run in a child process to isolate the desktop session."""
import gc
import json
import os
from pathlib import Path
import sys
import tempfile

import pythoncom
from win32com.client import Dispatch, DispatchEx


def stage(name):
    print("stage=word." + name, file=sys.stderr, flush=True)


def close_copy(source):
    """Release only an existing, unmodified, private document after a worker timeout."""
    source = source.resolve()
    if (source.name != "source.docx" or source.parent.parent != Path(tempfile.gettempdir()).resolve()
            or not source.parent.name.startswith("requirements-office-")):
        return
    context = pythoncom.CreateBindCtx(0)
    running = pythoncom.GetRunningObjectTable()
    for moniker in running.EnumRunning():
        try:
            name = moniker.GetDisplayName(context, None)
            if not name.lower().endswith("source.docx") or not os.path.samefile(name, source):
                continue
            document = Dispatch(running.GetObject(moniker).QueryInterface(pythoncom.IID_IDispatch))
            application = document.Application
            if (application.Visible or application.Documents.Count != 1 or not document.Saved
                    or not document.ReadOnly or not os.path.samefile(document.FullName, source)):
                return
            document.Close(0)
            if not application.Visible and application.Documents.Count == 0:
                application.Quit(0)
            return
        except (OSError, pythoncom.com_error):
            continue


def stories(document, result):
    # Range.Comments is invalid in some stories, including the comments story.
    # Count threads by the range they annotate, not by their own text.
    threads = {}
    comments = document.Comments
    for index in range(1, comments.Count + 1):
        kind = int(comments.Item(index).Scope.StoryType)
        threads[kind] = threads.get(kind, 0) + 1
    result["comment_stories"] = threads
    result["comments"] = comments.Count
    result["main_revisions"] = document.Revisions.Count
    result["stories"] = []
    for region in document.StoryRanges:
        while region is not None:
            kind = int(region.StoryType)
            entry = {"type": kind}
            result["stories"].append(entry)
            try:
                entry["revisions"] = region.Revisions.Count
            except pythoncom.com_error as error:
                entry["unavailable"] = str(error)[:180]
                result["issue"] = "部分区域的 Word 修订计数不可读，需对照原始 XML"
            if kind in (1, 2, 3, 4):
                break
            if len(result["stories"]) > 10000:
                raise ValueError("Word story chain exceeds the supported document size")
            region = region.NextStoryRange


def render(document, target, result):
    # Word's default PDF output remains useful evidence if a separate markup
    # view is unavailable. Record exactly which views Word actually exported.
    stage("export")
    document.ExportAsFixedFormat(str(target), 17)
    result["view"] = "默认版面"
    stage("inventory")
    result["tracking"] = bool(document.TrackRevisions)
    try:
        stories(document, result)
    except pythoncom.com_error as error:
        result["issue"] = "Word 区域统计不全 " + str(error)[:180]
    if not (result.get("issue") or result.get("comments") or result.get("main_revisions")
            or any(item.get("revisions") for item in result["stories"])):
        return
    stage("get-view")
    view = document.Windows.Item(1).View
    prior = (view.RevisionsFilter.View, view.RevisionsFilter.Markup, view.ShowRevisionsAndComments)
    try:
        stage("markup")
        view.RevisionsFilter.View = 0
        view.ShowRevisionsAndComments = True
        view.RevisionsFilter.Markup = 2
        marked = target.with_name("markup.pdf")
        document.ExportAsFixedFormat(str(marked), 17, False, 0, 0, 1, 1, 7)
        marked.replace(target)
        result["view"] = "所有标记"
        view.ShowRevisionsAndComments = False
        view.RevisionsFilter.Markup = 0
        for name, original in (("original", 1), ("final", 0)):
            stage(name)
            view.RevisionsFilter.View = original
            document.ExportAsFixedFormat(str(target.with_name(name + ".pdf")), 17)
    finally:
        view.RevisionsFilter.View, view.RevisionsFilter.Markup, view.ShowRevisionsAndComments = prior


def export(source, target):
    stage("create")
    application = DispatchEx("Word.Application")
    result = {"type": "word"}
    document = None
    try:
        stage("options")
        application.Visible = False
        application.DisplayAlerts = 0
        application.AutomationSecurity = 3
        old_links = application.Options.UpdateLinksAtOpen
        try:
            application.Options.UpdateLinksAtOpen = False
            stage("open")
            document = application.Documents.Open(str(source), False, True, False)
        finally:
            application.Options.UpdateLinksAtOpen = old_links
        try:
            render(document, target, result)
        except Exception as error:
            if not target.is_file():
                raise
            result["issue"] = (result.get("issue", "") + " 审阅视图不全 " + str(error)[:180]).strip()
    finally:
        stage("close")
        try:
            if document is not None:
                document.Close(0)
                document = None
        finally:
            stage("quit")
            application.Quit(0)
    return result


if __name__ == "__main__":
    pythoncom.CoInitialize()
    try:
        if sys.argv[1] == "--close-copy":
            close_copy(Path(sys.argv[2]))
        else:
            print(json.dumps(export(Path(sys.argv[1]), Path(sys.argv[2])), ensure_ascii=True))
    finally:
        gc.collect()
        pythoncom.CoUninitialize()
