import csv
import io
import logging
import re
import threading
import zipfile
from dataclasses import dataclass, field
from pathlib import PurePath
from xml.etree import ElementTree

from council.types import Picture, clean

BIGGEST = 25 * 1024 * 1024
UNPACKED = 200 * 1024 * 1024
MOST_TEXT = 300_000
LONGEST_SIDE = 1568
SCAN_PAGES = 8
SCANNED_BELOW = 25
PICTURES = {"JPEG", "PNG", "WEBP", "GIF", "BMP", "TIFF", "MPO"}
OLD_OFFICE = {".doc": ".docx", ".ppt": ".pptx", ".xls": ".xlsx"}
FINISH_SETUP = "Close Mantrana, run setup.cmd in its folder, then open it again."
pdf_turn = threading.Lock()
log = logging.getLogger("council")


class Unreadable(Exception):
    pass


@dataclass
class Loaded:
    name: str
    kind: str
    text: str = ""
    pictures: list[Picture] = field(default_factory=list)
    note: str = ""


def read_file(name: str, data: bytes) -> Loaded:
    name = tidy(name)
    if not data:
        raise Unreadable(f"{name} is empty.")
    if len(data) > BIGGEST:
        raise Unreadable(f"{name} is larger than 25 MB.")
    ending = PurePath(name).suffix.lower()
    try:
        if data.startswith(b"%PDF") or ending == ".pdf":
            return read_pdf(name, data)
        if ending in OLD_OFFICE:
            raise Unreadable(f"{name} is in an old Office format. Save it as {OLD_OFFICE[ending]} and add it again.")
        if data.startswith(b"PK"):
            return read_office(name, data, ending)
        if picture := read_picture(name, data):
            return Loaded(name, "picture", pictures=[picture])
        return trimmed(name, read_plain(name, data, ending))
    except Unreadable:
        raise
    except ImportError as exc:
        log.exception("A file reader isn't installed")
        raise Unreadable(f"Your file is fine, but Mantrana needs an update to open it. {FINISH_SETUP}") from exc
    except Exception as exc:
        log.exception("Couldn't read an attachment")
        raise Unreadable(f"{name} couldn't be read. It may be damaged or locked with a password.") from exc


def tidy(name: str) -> str:
    name = re.split(r"[\\/]", clean(name))[-1]
    return " ".join("".join(c if c.isprintable() else " " for c in name).split())[-120:] or "file"


def trimmed(name: str, text: str, note: str = "") -> Loaded:
    text = clean(text).replace("\x00", "").strip()
    if not text:
        raise Unreadable(f"{name} has no text to read.")
    if len(text) > MOST_TEXT:
        text, note = text[:MOST_TEXT], "Only the first 300,000 characters are used."
    return Loaded(name, "text", text, note=note)


def read_plain(name: str, data: bytes, ending: str) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", "replace")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", "replace")
    odd = sum(1 for c in text[:4000] if (ord(c) < 32 and c not in "\t\n\r\f\x1b") or c == "\ufffd")
    if odd > len(text[:4000]) * 0.02:
        kind = f"{ending} files" if ending else "this kind of file"
        raise Unreadable(f"Mantrana can't read {kind}. Try a picture, PDF, Word, PowerPoint, Excel, text or code file.")
    return text


def read_picture(name: str, data: bytes) -> Picture | None:
    from PIL import Image, ImageOps, UnidentifiedImageError

    try:
        image = Image.open(io.BytesIO(data))
    except UnidentifiedImageError:
        if data[4:12] in (b"ftypheic", b"ftypheix", b"ftypmif1", b"ftypavif"):
            raise Unreadable(f"{name} is an HEIC or AVIF photo. Save it as JPG or PNG and add it again.") from None
        return None
    except Image.DecompressionBombError as exc:
        raise Unreadable(f"{name} has too many pixels to open.") from exc
    if image.format not in PICTURES:
        return None
    image.seek(0)
    return shrink(name, ImageOps.exif_transpose(image))


def shrink(name: str, image) -> Picture:
    from PIL import Image

    image.thumbnail((LONGEST_SIDE, LONGEST_SIDE), Image.LANCZOS)
    clear = image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info
    if clear:
        image = image.convert("RGBA")
        sheet = Image.new("RGBA", image.size, "white")
        sheet.alpha_composite(image)
        image = sheet
    image = image.convert("RGB")
    png, jpeg = io.BytesIO(), io.BytesIO()
    image.save(jpeg, "JPEG", quality=88)
    image.save(png, "PNG")
    if png.tell() <= jpeg.tell() * 1.2:
        return Picture(name, "image/png", png.getvalue())
    return Picture(name, "image/jpeg", jpeg.getvalue())


def read_pdf(name: str, data: bytes) -> Loaded:
    import pypdfium2 as pdfium

    with pdf_turn:
        try:
            document = pdfium.PdfDocument(data)
        except pdfium.PdfiumError as exc:
            locked = "password" in str(exc).lower()
            raise Unreadable(
                f"{name} is locked with a password. Save a copy without one and add that." if locked
                else f"{name} couldn't be opened. It may be damaged."
            ) from exc
        try:
            count = len(document)
            pages, size = [], 0
            for number in range(count):
                page = document[number]
                words = page.get_textpage()
                text = words.get_text_bounded().strip()
                words.close()
                page.close()
                pages.append(text)
                size += len(text)
                if size > MOST_TEXT:
                    break
            if size >= SCANNED_BELOW * len(pages):
                return trimmed(name, "\n\n".join(f"[Page {n}]\n{t}" for n, t in enumerate(pages, 1) if t))
            pictures = []
            for number in range(min(count, SCAN_PAGES)):
                page = document[number]
                scale = min(LONGEST_SIDE / max(page.get_size()), 4)
                pictures.append(shrink(f"{name}, page {number + 1}", page.render(scale=scale).to_pil()))
                page.close()
        finally:
            document.close()
    note = f"Only the first {SCAN_PAGES} of its {count} scanned pages are used." if count > SCAN_PAGES else ""
    return Loaded(name, "picture", pictures=pictures, note=note)


def read_office(name: str, data: bytes, ending: str) -> Loaded:
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise Unreadable(f"{name} couldn't be opened. It may be damaged.") from exc
    with archive:
        if sum(i.file_size for i in archive.infolist()) > UNPACKED:
            raise Unreadable(f"{name} is too large once opened.")
        inside = set(archive.namelist())
        if "word/document.xml" in inside:
            return trimmed(name, word_text(archive.read("word/document.xml")))
        if "ppt/presentation.xml" in inside:
            slides = sorted(
                (int(m[1]), n) for n in inside if (m := re.fullmatch(r"ppt/slides/slide(\d+)\.xml", n))
            )
            return trimmed(name, "\n\n".join(
                f"[Slide {place}]\n{slide_text(archive.read(path))}" for place, (_, path) in enumerate(slides, 1)
            ))
    if "xl/workbook.xml" in inside:
        return trimmed(name, sheet_text(data))
    raise Unreadable(f"Mantrana can't open {ending or 'zip'} files. Add the files inside it instead.")


def bare(tag: str) -> str:
    return tag.rpartition("}")[2]


def runs(node) -> str:
    out = []
    for part in node.iter():
        kind = bare(part.tag)
        if kind == "t":
            out.append(part.text or "")
        elif kind in ("tab", "br"):
            out.append("\t" if kind == "tab" else "\n")
    return "".join(out)


def word_text(xml: bytes) -> str:
    def blocks(node):
        for child in node:
            kind = bare(child.tag)
            if kind == "p":
                yield runs(child)
            elif kind == "tbl":
                for row in (r for r in child if bare(r.tag) == "tr"):
                    yield " | ".join(" ".join(blocks(cell)).strip() for cell in row if bare(cell.tag) == "tc")
            elif kind in ("sdt", "sdtContent", "body"):
                yield from blocks(child)

    return "\n".join(blocks(ElementTree.fromstring(xml)))


def slide_text(xml: bytes) -> str:
    paragraphs = (runs(p) for p in ElementTree.fromstring(xml).iter() if bare(p.tag) == "p")
    return "\n".join(p for p in paragraphs if p.strip())


def sheet_text(data: bytes) -> str:
    from openpyxl import load_workbook

    book = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    out = io.StringIO()
    try:
        for sheet in book.worksheets:
            out.write(f"[Sheet: {sheet.title}]\n")
            writer = csv.writer(out, lineterminator="\n")
            for row in sheet.iter_rows(values_only=True):
                cells = ["" if v is None else v for v in row]
                while cells and cells[-1] == "":
                    cells.pop()
                if cells:
                    writer.writerow(cells)
                if out.tell() > MOST_TEXT:
                    return out.getvalue()
            out.write("\n")
    finally:
        book.close()
    return out.getvalue()
