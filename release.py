"""Build or verify the public source distribution from its per-file rights table."""
import argparse
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
import re
from shutil import copyfileobj
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile, ZipInfo, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parent
MANIFEST = "FILE_MANIFEST.json"
RIGHTS = "REUSE_TH.md"


def allowed_files():
    rows = re.findall(r"^\| `([^`]+)` \|", (ROOT / RIGHTS).read_text("utf-8"), re.M)
    if MANIFEST not in rows or len(rows) != len(set(rows)):
        raise ValueError("Rights table must list each public path exactly once, including the manifest")
    for name in rows:
        path = PurePosixPath(name)
        local = ROOT / name
        if (path.is_absolute() or ".." in path.parts or path.as_posix() != name or "\\" in name
                or ":" in name or any(p.startswith(".") and p != ".gitattributes" for p in path.parts)
                or local.resolve() != ROOT.joinpath(*path.parts) or not local.is_file()):
            raise ValueError(f"Invalid or missing file in rights table: {name}")
    return sorted(rows)


def read_manifest():
    return json.loads((ROOT / MANIFEST).read_bytes())


def information(data):
    return {"bytes": len(data), "sha256": sha256(data).hexdigest()}


def refresh():
    """Maintainer action after reviewing the public rights list."""
    old = read_manifest()
    categories = {".py": "code", ".css": "stylesheet", ".md": "documentation", ".html": "demonstration",
                  ".json": "synthetic example", ".gitattributes": "distribution settings"}
    snapshot = {}
    for name in allowed_files():
        if name == MANIFEST:
            continue
        category = old.get(name, {}).get("category") or categories.get(Path(name).suffix or name, "distribution file")
        snapshot[name] = {"category": category, **information((ROOT / name).read_bytes())}
    (ROOT / MANIFEST).write_bytes((json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n").encode())


def verify(archive=None):
    expected = read_manifest()
    paths = allowed_files()
    if set(expected) != set(paths) - {MANIFEST}:
        raise ValueError("Manifest and rights table list different files")
    for name, record in expected.items():
        fingerprint = information((ROOT / name).read_bytes())
        if any(record[k] != v for k, v in fingerprint.items()):
            raise ValueError(f"Checkout differs from manifest: {name}")
    if archive:
        with ZipFile(archive) as bundle:
            if sorted(bundle.namelist()) != paths:
                raise ValueError("ZIP contents differ from the public rights table")
            for name in paths:
                if bundle.read(name) != (ROOT / name).read_bytes():
                    raise ValueError(f"ZIP differs from checkout: {name}")
    return paths


def build(output):
    paths = verify()
    if output.exists():
        raise ValueError("Output already exists. Choose a new ZIP path.")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as work:
        temp = Path(work) / "bundle.zip"
        with ZipFile(temp, "w") as bundle:
            for name in paths:
                info = ZipInfo(name, (1980, 1, 1, 0, 0, 0))
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                bundle.writestr(info, (ROOT / name).read_bytes(), compress_type=ZIP_DEFLATED, compresslevel=9)
        verify(temp)
        with temp.open("rb") as source, output.open("xb") as destination:
            try:
                copyfileobj(source, destination)
            except OSError:
                destination.close()
                output.unlink()
                raise
    return paths


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("manifest", help="refresh after reviewing the release allowlist")
    actions.add_parser("verify").add_argument("zip", type=Path, nargs="?")
    actions.add_parser("build").add_argument("zip", type=Path)
    args = parser.parse_args()
    try:
        if args.action == "manifest":
            refresh()
            print("Updated", MANIFEST)
        else:
            paths = build(args.zip) if args.action == "build" else verify(args.zip)
            print(f"Verified {len(paths)} public files")
            if args.zip:
                print(sha256(args.zip.read_bytes()).hexdigest(), args.zip.name)
    except (OSError, ValueError, KeyError, BadZipFile) as exc:
        parser.exit(2, f"Release check failed: {exc}\n")


if __name__ == "__main__":
    main()
