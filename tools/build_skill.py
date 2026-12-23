"""Build the portable skill using only Python's standard library."""
from io import BytesIO
import os
from pathlib import Path
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


PROJECT = Path(__file__).resolve().parents[1]
SKILL = PROJECT / ".agents" / "skills" / "requirements-to-markdown"
DESTINATION = PROJECT / "dist" / (SKILL.name + ".zip")
# Include only the reviewed runtime resources, even when local files are present.
FILES = (
    "SKILL.md",
    "requirements.txt",
    "references/LICENSE.md",
    "references/excel-revisions.md",
    "references/harness.md",
    "references/operations.md",
    "references/review.md",
    "scripts/capture.py",
    "scripts/convert.py",
    "scripts/excel_history.py",
    "scripts/excel_metrics.py",
    "scripts/excel_revisions.py",
    "scripts/organize.py",
    "scripts/pdf_reader.py",
    "scripts/publish.py",
    "scripts/review.py",
    "scripts/windows_tools.py",
    "scripts/word_office.py",
    "scripts/word_reader.py",
    "scripts/workbooks.py",
)


def build():
    sources = {}
    for name in FILES:
        path = SKILL / name
        if path.resolve(strict=True) != path:
            raise ValueError(f"Unexpected linked resource: {name}")
        sources[f"{SKILL.name}/{name}"] = path.read_bytes()

    output = BytesIO()
    with ZipFile(output, "w") as bundle:
        for name, data in sources.items():
            # ZipInfo's fixed timestamp keeps local timestamps out of the archive.
            member = ZipInfo(name)
            member.create_system = 3
            member.external_attr = 0o100644 << 16
            bundle.writestr(member, data, compress_type=ZIP_DEFLATED)
    with ZipFile(output) as bundle:
        if bundle.namelist() != list(sources) or any(bundle.read(k) != v for k, v in sources.items()):
            raise ValueError("Packaged files differ from the source files")

    target = DESTINATION
    if target.resolve() != target:
        raise ValueError("Expected a regular project dist directory and archive")
    target.parent.mkdir(exist_ok=True)
    previous = target.read_bytes() if target.exists() else None
    payload = output.getvalue()
    if previous == payload:
        return target
    handle = tempfile.NamedTemporaryFile(dir=target.parent, suffix=".tmp", delete=False)
    draft = Path(handle.name)
    try:
        with handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        if draft.read_bytes() != payload:
            raise OSError("Incomplete archive write")
        if (target.read_bytes() if target.exists() else None) != previous:
            raise OSError("Archive changed during packaging")
        draft.replace(target)
    finally:
        draft.unlink(missing_ok=True)
    return target


if __name__ == "__main__":
    print(build().relative_to(PROJECT).as_posix())
