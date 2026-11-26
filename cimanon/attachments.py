from __future__ import annotations

import base64
import binascii
import io
import re
import zipfile
from xml.sax.saxutils import escape as xml_escape

_PNG_1x1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=")
_GIF_1x1 = base64.b64decode("R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7")
_JPEG_1x1 = base64.b64decode(
    "/9j/4AAQSkZJRgABAQEASABIAAD/2wBDAP//////////////////////////////////////////////////////"
    "////////////////////////////////wgALCAABAAEBAREA/8QAFBABAAAAAAAAAAAAAAAAAAAAAP/aAAgBAQABPxA=")
_BMP_1x1 = base64.b64decode("Qk06AAAAAAAAADYAAAAoAAAAAQAAAAEAAAABABgAAAAAAAQAAAATCwAAEwsAAAAAAAAAAAAA////AA==")

def _minimal_pdf() -> bytes:
    text = "(ANONYMIZED)"
    stream = f"BT /F1 24 Tf 72 720 Td {text} Tj ET".encode()
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, 1):
        offsets.append(out.tell())
        out.write(f"{i} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode())
    for off in offsets:
        out.write(f"{off:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return out.getvalue()

PLACEHOLDERS = {
    "image/png": _PNG_1x1, "image/gif": _GIF_1x1, "image/jpeg": _JPEG_1x1,
    "image/bmp": _BMP_1x1, "application/pdf": _minimal_pdf(),
}

SIGNATURES = (
    (b"%PDF-", "application/pdf"),
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
    (b"BM", "image/bmp"),
    (b"II*\x00", "image/tiff"),
    (b"MM\x00*", "image/tiff"),
    (b"PK\x03\x04", "application/zip"),
    (b"\xd0\xcf\x11\xe0", "application/x-ole"),
    (b"{\\rtf", "text/rtf"),
    (b"Rar!", "application/x-rar"),
    (b"7z\xbc\xaf", "application/x-7z"),
    (b"\x1f\x8b", "application/gzip"),
)

def detect_type(data: bytes) -> str:
    for sig, mt in SIGNATURES:
        if data.startswith(sig):
            if mt == "application/zip":
                return _zip_kind(data)
            return mt
    head = data[:512].lstrip().lower()
    if head.startswith(b"<svg") or b"<svg" in head:
        return "image/svg+xml"
    if head.startswith((b"<?xml", b"<")):
        return "text/xml"
    if _decode_text(data[:4096]) is not None:
        return "text/plain"
    return "application/octet-stream"

def _zip_kind(data: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names = z.namelist()
    except zipfile.BadZipFile:
        return "application/zip"
    if "word/document.xml" in names:
        return "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    if "xl/workbook.xml" in names:
        return "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    if "ppt/presentation.xml" in names:
        return "application/vnd.openxmlformats-officedocument.presentationml.presentation"
    if "content.xml" in names:
        return "application/vnd.oasis.opendocument"
    return "application/zip"

def _decode_text(data: bytes) -> tuple[str, str] | None:
    if data.startswith(b"\xef\xbb\xbf"):
        return data[3:].decode("utf-8", "replace"), "utf-8-sig"
    for enc in ("utf-8", "cp1251"):
        try:
            text = data.decode(enc)
        except UnicodeDecodeError:
            continue
        printable = sum(1 for c in text[:4096] if c.isprintable() or c in "\r\n\t")
        if printable >= 0.95 * min(len(text), 4096):
            return text, enc
    return None

_XML_TEXT = re.compile(r">([^<]+)<")
_ENT = {"&amp;": "&", "&lt;": "<", "&gt;": ">", "&quot;": '"', "&apos;": "'"}

TEXT_ATTRS = {"text", "description", "caption", "title", "tooltip", "label", "comment", "displayname",
              "hint", "w:val", "alt", "descr", "subject", "author", "creator", "lastmodifiedby"}
_ATTR = re.compile(r'(\s)([\w:.\-]+)="([^"]*)"')
_GUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")

def _unesc(s: str) -> str:
    def one(e: re.Match) -> str:
        t = e.group(0)
        if t in _ENT:
            return _ENT[t]
        try:
            return chr(int(t[3:-1], 16) if t[2] in "xX" else int(t[2:-1]))
        except ValueError:
            return t
    return re.sub(r"&(?:amp|lt|gt|quot|apos|#[0-9]+|#[xX][0-9a-fA-F]+);", one, s)

def _esc_attr(s: str) -> str:
    return (xml_escape(s, {'"': "&quot;"}).replace("\r", "&#xD;").replace("\n", "&#xA;")
            .replace("\t", "&#x9;"))

_COMBINED = re.compile(r'>([^<]+)(?=<|\Z)|(\s)([\w:.\-]+)="([^"]*)"')
_STREAM_CHUNK = 1 << 20

def _anon_chunk(xml: str, text_fn) -> str:
    out: list[str] = []
    pos = 0
    for m in _COMBINED.finditer(xml):
        if m.group(1) is not None:
            raw = m.group(1)
            if not raw.strip():
                continue
            new = ">" + xml_escape(text_fn(_unesc(raw)))
        else:
            name, raw = m.group(3), m.group(4)

            if not raw.strip() or not (name.lower() in TEXT_ATTRS or _GUID.search(raw)):
                continue
            new = f'{m.group(2)}{name}="{_esc_attr(text_fn(_unesc(raw)))}"'
        out.append(xml[pos:m.start()])
        out.append(new)
        pos = m.end()
    out.append(xml[pos:])
    return "".join(out)

def _anon_xml_text(xml: str, text_fn) -> str:
    return _anon_chunk(xml, text_fn)

def _xml_encoding(head: bytes) -> str:
    if head.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"
    if head.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16"
    m = re.match(rb'<\?xml[^>]*encoding=["\']([A-Za-z0-9_\-]+)', head)
    return m.group(1).decode("ascii") if m else "utf-8"

def anonymize_xml_stream(src, dst, text_fn) -> None:
    head = src.read(512)
    enc = _xml_encoding(head)
    try:
        "".encode(enc)
    except LookupError:
        enc = "utf-8"
    import codecs
    dec = codecs.getincrementaldecoder(enc)(errors="surrogateescape")
    encd = codecs.getincrementalencoder(enc)(errors="surrogateescape")
    carry = dec.decode(head)
    while True:
        block = src.read(_STREAM_CHUNK)
        buf = carry + (dec.decode(block) if block else dec.decode(b"", final=True))
        if not block:
            dst.write(encd.encode(_anon_chunk(buf, text_fn), final=True))
            return
        cut = buf.rfind("<")
        if cut <= 0:
            carry = buf
            continue
        dst.write(encd.encode(_anon_chunk(buf[:cut], text_fn)))
        carry = buf[cut:]

def anonymize_bytes(data: bytes, text_fn, mode: str = "anonymize") -> tuple[bytes, str, str]:
    mt = detect_type(data)
    if mode == "anonymize":
        if mt.startswith("text/") and mt not in ("text/rtf",):
            dec = _decode_text(data)
            if dec is not None:
                text, enc = dec
                if mt == "text/xml" or text.lstrip().startswith("<"):
                    out = io.BytesIO()
                    anonymize_xml_stream(io.BytesIO(data), out, text_fn)
                    return out.getvalue(), mt, "text-anonymized"
                return text_fn(text).encode(enc, "replace"), mt, "text-anonymized"
        if mt.startswith("application/vnd.") or mt == "application/zip":
            try:
                src = zipfile.ZipFile(io.BytesIO(data))
                buf = io.BytesIO()
                with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as dst:
                    for info in src.infolist():
                        if info.filename.endswith((".xml", ".rels", ".svg", ".xaml")):

                            out_info = zipfile.ZipInfo(info.filename, info.date_time)
                            out_info.compress_type = info.compress_type
                            out_info.external_attr = info.external_attr
                            with src.open(info) as fin, dst.open(out_info, "w", force_zip64=True) as fout:
                                anonymize_xml_stream(fin, fout, text_fn)
                            continue
                        content = src.read(info.filename)
                        if not info.filename.endswith("/") and detect_type(content).startswith("image/"):
                            content = PLACEHOLDERS.get(detect_type(content), content)
                        dst.writestr(info, content)
                return buf.getvalue(), mt, "office-text-anonymized"
            except (zipfile.BadZipFile, KeyError, RuntimeError, OSError):
                pass
    return PLACEHOLDERS.get(mt, b"ANONYMIZED"), mt, "replaced-with-placeholder"

def anonymize_base64(text: str, text_fn, mode: str = "anonymize") -> tuple[str, str, str]:
    compact = "".join(text.split())
    try:
        data = base64.b64decode(compact, validate=False)
    except (binascii.Error, ValueError):
        return base64.b64encode(b"ANONYMIZED").decode(), "invalid-base64", "replaced-with-placeholder"
    new, mt, action = anonymize_bytes(data, text_fn, mode)
    enc = base64.b64encode(new).decode("ascii")
    if "\n" in text.strip():
        enc = "\n".join(enc[i:i + 76] for i in range(0, len(enc), 76))
    return enc, mt, action
