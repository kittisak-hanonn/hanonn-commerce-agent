"""Create, check or stage the editable static site from a published Commerce checkout."""
import argparse
import base64
from collections import Counter
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import posixpath
import re
import stat
from tempfile import TemporaryDirectory
from urllib.parse import unquote, urlsplit
from zipfile import BadZipFile, ZipFile, ZipInfo, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parent
VERSION = "1.2.1"
RELEASE_URL = "https://github.com/kittisak-hanonn/hanonn-commerce-agent/releases/tag/v" + VERSION
STAMP = "EDIT_BASE.json"
PAGES = (
    "index.html", "decision-demo/index.html", "decision-demo/output/customer.html",
    "decision-demo/output/review.html", "dashboard/index.html", "m1-trace.html",
    "composer-m1.html", "parcel-trace.html", "examples/customer/Q7-v2.html",
    "examples/customer/M1-v2.html", "pilot/demo/index.html", "pilot/demo/registration.html",
    "pilot/demo/review.html", "pilot/demo/deposit.html", "pilot/demo/warranty.html",
)
STYLES = ("dashboard/style.css", "pilot/style.css", "pilot/tree.css", "decision-demo/guide.css", "trace_ui/trace.css")
SUPPORT = (
    "README.md", "EDIT_HTML_TH.md", "REUSE_TH.md", "LICENSE-MIT.txt",
    "decision_review/README.md", "decision_review/example.json", "decision-demo/output/trace.json",
    "dashboard/filter.js", "pilot/tree-navigation.js", "trace_ui/navigation.js", "data/m1-results.json",
    "data/parcel-events.json", "examples/customer/M1-v2.pdf", "examples/customer/Q7-v2.pdf",
)
BASE = set(PAGES + STYLES + SUPPORT)
IMAGE_TYPES = {".jpg", ".jpeg", ".png", ".webp"}
MAX_BYTES = 48 * 1024 * 1024
MAX_FILES = 256
CSS_URL = re.compile(r"""url\(\s*['"]?([^'")]+)['"]?\s*\)""", re.I)
INLINE_STYLE = re.compile(r"<style>(.*?)</style>", re.S | re.I)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def check_name(name):
    parts = name.split("/")
    if (not name or "\\" in name or ":" in name or any(p in {"", ".", ".."} for p in parts)
            or any(p.endswith((" ", ".")) for p in parts)):
        raise ValueError(f"Invalid relative filename: {name!r}")


def new_image(name):
    return bool(re.fullmatch(r"design-assets/[a-zA-Z0-9_-]+\.(?:jpg|jpeg|png|webp)", name, re.I))


def content(name, raw):
    suffix = Path(name).suffix.lower()
    if suffix in IMAGE_TYPES:
        recognized = ((suffix == ".png" and raw.startswith(b"\x89PNG\r\n\x1a\n"))
                      or (suffix in {".jpg", ".jpeg"} and raw.startswith(b"\xff\xd8\xff"))
                      or (suffix == ".webp" and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP"))
        if not recognized:
            raise ValueError(f"{name}: image contents do not match the filename")
    if suffix in IMAGE_TYPES | {".pdf"}:
        return raw
    return raw.decode("utf-8-sig").replace("\r\n", "\n").encode("utf-8")


def baseline(root):
    root = root.resolve()
    def read(name):
        path = (root / name).resolve()
        if not path.is_relative_to(root):
            raise ValueError(f"Site input is outside the checkout: {name}")
        return content(name, path.read_bytes())
    result = {}
    for name in sorted(BASE):
        result[name] = read(name)
    result["README.md"] = (
        f"# ชุดแก้ HTML สำหรับ Owner · HaNonn Commerce Agent {VERSION}\n\n"
        "เริ่มที่ [คู่มือแก้ HTML](EDIT_HTML_TH.md) แล้วเปิด [หน้าแรก](index.html) เพื่อเลือกหน้าที่ต้องการแก้ "
        "ส่งคืนทั้ง ZIP พร้อมบอกชื่อหน้าที่เปลี่ยน ไฟล์ EDIT_BASE.json ใช้เทียบกับรุ่นที่ส่งออก\n\n"
        "โค้ด CLI ตัวสร้างรายงาน และตัวอย่างสำหรับนักพัฒนาอยู่ใน "
        f"[โครงการฉบับเต็มบนหน้า Release]({RELEASE_URL}) "
        "สิทธิ์การใช้ซ้ำของไฟล์แต่ละรายการอยู่ใน [บัญชีสิทธิ์](REUSE_TH.md)\n"
    ).encode("utf-8")
    for name in (*PAGES, *STYLES):
        value = result[name].decode()
        urls = [ref for _, ref in Page(value).links] if name in PAGES else CSS_URL.findall(value)
        for url in urls:
            resolved = urlsplit(url)
            asset = posixpath.normpath(posixpath.join(posixpath.dirname(name), unquote(resolved.path)))
            if not resolved.scheme and not resolved.netloc and new_image(asset):
                result[asset] = read(asset)
    return result


def stamp(base):
    return (json.dumps({"version": VERSION, "sha256": {n: sha(v) for n, v in base.items()}},
                       indent=2, sort_keys=True) + "\n").encode()


def pack(base, path):
    if path.suffix.lower() != ".zip":
        raise ValueError("The output filename must end in .zip")
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent) as work:
        temporary = Path(work) / "edit-kit.zip"
        with ZipFile(temporary, "w") as z:
            for name, raw in sorted({**base, STAMP: stamp(base)}.items()):
                member = ZipInfo(name, (1980, 1, 1, 0, 0, 0))
                member.create_system = 3
                member.external_attr = 0o100644 << 16
                z.writestr(member, raw, compress_type=ZIP_DEFLATED, compresslevel=9)
        temporary.replace(path)


def incoming(path):
    """Read just the expected kit files. A file chooser may add one enclosing folder."""
    if path.is_dir():
        items = list(path.rglob("*"))
        if any(p.is_symlink() or (hasattr(p, "is_junction") and p.is_junction()) for p in items):
            raise ValueError("Remove linked files or folders before submitting")
        files = [p for p in items if p.is_file()]
        if len(files) > MAX_FILES or sum(p.stat().st_size for p in files) > MAX_BYTES:
            raise ValueError("Edit kit exceeds file or size limit")
        raw = {p.relative_to(path).as_posix(): p.read_bytes() for p in files}
    else:
        with ZipFile(path) as z:
            entries = [i for i in z.infolist() if not i.is_dir()]
            if len(entries) > MAX_FILES or sum(i.file_size for i in entries) > MAX_BYTES:
                raise ValueError("Edit kit exceeds file or size limit")
            raw = {}
            for i in entries:
                check_name(i.filename)
                if i.filename in raw or stat.S_ISLNK(i.external_attr >> 16):
                    raise ValueError(f"Duplicate or linked file: {i.filename}")
                raw[i.filename] = z.read(i)
    if STAMP not in raw:
        roots = {n.partition("/")[0] for n in raw}
        if len(roots) == 1 and all("/" in n for n in raw):
            raw = {n.split("/", 1)[1]: v for n, v in raw.items()}
    if len(set(name.casefold() for name in raw)) != len(raw):
        raise ValueError("Filename collision on Windows")
    for name in raw:
        check_name(name)
        if name not in BASE | {STAMP} and not new_image(name):
            raise ValueError(f"Unexpected file {name}. Add pictures under design-assets/")
    return {n: content(n, v) for n, v in raw.items()}


class Page(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.ids = set()
        self.links = []
        self.active = []
        self.body_text = []
        self.quotes = []
        self.blocks = []
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if "id" in a:
            if a["id"] in self.ids:
                raise ValueError(f"Duplicate HTML id {a['id']}")
            self.ids.add(a["id"])
        for attr in ("href", "src", "poster", "action", "formaction"):
            if a.get(attr):
                self.links.append(("asset" if tag == "link" else attr, a[attr]))
        if tag in {"script", "style", "blockquote", "mark"}:
            self.blocks.append((tag, []))
        if tag == "script":
            self.active.append(("script", sorted(attrs)))
        elif tag in {"iframe", "object", "embed", "base", "form"} or (tag == "meta" and a.get("http-equiv")):
            self.active.append((tag, sorted(attrs)))
        for attr, value in attrs:
            if attr.startswith("on") or attr in {"srcdoc", "srcset"}:
                self.active.append((attr, value))
            elif attr == "style" and value:
                self.links.extend(("style", u) for u in CSS_URL.findall(value))

    def handle_endtag(self, tag):
        if self.blocks and self.blocks[-1][0] == tag:
            _, segments = self.blocks.pop()
            value = "".join(segments)
            if tag == "script":
                self.active.append(("script-content", value))
            elif tag == "style":
                if "@import" in value.lower():
                    raise ValueError("Keep inline styles and images inside the edit kit")
                self.links.extend(("style", u) for u in CSS_URL.findall(value))
            elif tag in {"blockquote", "mark"}:
                self.quotes.append(" ".join(value.split()))

    def handle_data(self, value):
        for _, segments in self.blocks:
            segments.append(value)
        if not self.blocks or self.blocks[-1][0] not in {"script", "style"}:
            self.body_text.extend(value.split())


def style_digest(css):
    return base64.b64encode(hashlib.sha256(css.encode()).digest()).decode()


def sync_dashboard(base, files):
    """Keep the standalone Dashboard, its CSP hash and its reusable CSS source in sync."""
    page, style = "dashboard/index.html", "dashboard/style.css"
    old_sheet = base[style].decode()
    new_sheet = files[style].decode()
    html = files[page].decode()
    matches = list(INLINE_STYLE.finditer(html))
    if len(matches) != 1:
        raise ValueError(f"{page}: expected one inline stylesheet")
    match = matches[0]
    inline = match.group(1)
    if inline != old_sheet and new_sheet != old_sheet and inline != new_sheet:
        raise ValueError("Dashboard CSS differs between dashboard/style.css and dashboard/index.html")
    chosen = new_sheet if inline == old_sheet else inline
    if chosen != old_sheet:
        html = html[:match.start(1)] + chosen + html[match.end(1):]
        prior, current = style_digest(old_sheet), style_digest(chosen)
        if prior not in html and current not in html:
            raise ValueError("Dashboard style CSP does not match the original or edited CSS")
        html = html.replace("sha256-" + prior, "sha256-" + current, 1)
        files[page] = html.encode()
        files[style] = chosen.encode()


def sync_trace_theme(base, files):
    """Keep the shared trace theme editable while preserving portable CLI reports."""
    style = "trace_ui/trace.css"
    original = base[style].decode()
    themes = {files[style].decode()}
    embedded = {}
    for name in ("m1-trace.html", "parcel-trace.html"):
        html = files[name].decode()
        blocks = list(re.finditer(r"<style data-trace-theme>(.*?)</style>", html, re.S))
        if len(blocks) != 1:
            raise ValueError(f"{name}: expected one embedded trace theme")
        match = blocks[0]
        embedded[name] = (html, match)
        themes.add(match.group(1))
    themes.discard(original)
    if len(themes) > 1:
        raise ValueError("Conflicting edits to the shared trace theme")
    if themes:
        chosen = themes.pop()
        files[style] = chosen.encode()
        for name, (html, match) in embedded.items():
            files[name] = (html[:match.start(1)] + chosen + html[match.end(1):]).encode()


def check_link(source, target, files, pages):
    url = urlsplit(target)
    if url.scheme in {"https", "http", "mailto", "tel"}:
        return
    if url.netloc or url.scheme or "\\" in target or url.path.startswith("/"):
        raise ValueError(f"{source}: use a relative local link or an HTTPS page: {target}")
    name = posixpath.normpath(posixpath.join(posixpath.dirname(source), unquote(url.path))) if url.path else source
    if name not in files:
        raise ValueError(f"{source}: missing target {target}")
    if url.fragment and name in pages and unquote(url.fragment) not in pages[name].ids:
        raise ValueError(f"{source}: missing anchor {target}")


def validate(base, submitted):
    files = dict(submitted)
    if files.pop(STAMP, None) != stamp(base):
        raise ValueError(f"Expected the original {VERSION} {STAMP}; compare against the same release checkout")
    missing = BASE - files.keys()
    if missing:
        raise ValueError("Missing original file(s): " + ", ".join(sorted(missing)))
    for name in SUPPORT:
        if files[name] != base[name]:
            raise ValueError(f"Reference data or support file was edited: {name}")
    sync_dashboard(base, files)
    sync_trace_theme(base, files)
    old_pages = {name: Page(base[name].decode()) for name in PAGES}
    pages = {name: Page(files[name].decode()) for name in PAGES}
    warnings = []
    for name, page in pages.items():
        old = old_pages[name]
        old_active = old.active
        if name == "dashboard/index.html":
            adjusted = base[name].decode().replace("sha256-" + style_digest(base["dashboard/style.css"].decode()),
                                                   "sha256-" + style_digest(files["dashboard/style.css"].decode()), 1)
            old_active = Page(adjusted).active
        if old_active != page.active:
            raise ValueError(f"{name}: scripts, handlers or embedded controls changed; submit code changes for separate review")
        if name not in {"index.html", "decision-demo/index.html"}:
            if old.ids - page.ids or Counter(old.quotes) != Counter(page.quotes):
                raise ValueError(f"{name}: original evidence anchors or quoted evidence changed")
            required = {t for attr,t in old.links if attr=="href" and "#" in t and not urlsplit(t).scheme}
            if required - {t for attr,t in page.links if attr=="href"}:
                raise ValueError(f"{name}: an original evidence or return link was removed")
        if old.body_text != page.body_text:
            warnings.append(name)
        for attr,target in page.links:
            if attr != "href" and urlsplit(target).scheme and (attr, target) not in old.links:
                raise ValueError(f"{name}: new remote asset {target}")
            check_link(name, target, files, pages)
    for name in STYLES:
        sheet = files[name].decode()
        if "@import" in sheet.lower():
            raise ValueError(f"{name}: put styles in the kit")
        for target in CSS_URL.findall(sheet):
            if urlsplit(target).scheme:
                raise ValueError(f"{name}: put images in design-assets/")
            check_link(name, target, files, pages)
    changed = {n:b for n,b in files.items() if b != base.get(n)}
    return changed, warnings


def stage(changed, out):
    if out.exists():
        raise ValueError(f"Use a new staging directory: {out}")
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out.parent) as work:
        preview = Path(work)/"changes"
        preview.mkdir()
        for name, data in changed.items():
            dest = preview / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        preview.rename(out)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="command", required=True)
    sub.add_parser("build").add_argument("zip",type=Path)
    for command in ("check","stage"):
        p = sub.add_parser(command)
        p.add_argument("kit",type=Path)
        if command=="stage":
            p.add_argument("destination",type=Path)
    args = cli.parse_args()
    try:
        base = baseline(ROOT)
        if args.command == "build":
            validate(base, {**base, STAMP:stamp(base)})
            pack(base, args.zip)
            print(f"{args.zip}  SHA-256 {sha(args.zip.read_bytes())}")
        else:
            changed, warnings = validate(base, incoming(args.kit))
            if args.command == "stage":
                stage(changed,args.destination)
            print(f"Checked {len(PAGES)} HTML pages. Changed files: {len(changed)}")
            for name in sorted(changed):
                print(name)
            if warnings:
                print("Review visible text changes before publishing: " + ", ".join(warnings))
    except (OSError, ValueError, BadZipFile) as exc:
        cli.exit(1, f"Edit kit: {exc}\n")


if __name__ == "__main__":
    main()
