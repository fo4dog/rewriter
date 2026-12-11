from __future__ import annotations

import copy
import io
import re
import zipfile
from dataclasses import dataclass
from xml.etree import ElementTree

from app.tables import TABLE_END, TABLE_START, format_table

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_XML = "{http://www.w3.org/XML/1998/namespace}"
_BLOCK_TAGS = {_W + "p", _W + "tbl", _W + "sdt"}
_TABLE_RE = re.compile(rf"{re.escape(TABLE_START)}\n(.*?)\n{re.escape(TABLE_END)}", re.DOTALL)
_SALUTATION_RE = re.compile(r"^уважаем", re.IGNORECASE)
_HEADER_RE = re.compile(r"^(?:исх\.|вх\.|№\s*\d|от\s+\d{1,2}(?:[.\s]|$))", re.IGNORECASE)
_ADDRESSEE_RE = re.compile(
    r"^(?:директору|руководителю|начальнику|председателю|генеральному|заместителю)\b",
    re.IGNORECASE,
)
_SUBJECT_RE = re.compile(r"^(?:о|об|обо)\s+\S", re.IGNORECASE)
_SIGNATURE_RE = re.compile(
    r"^(?:приложение|приложения|с уважением|исполнитель|исп\.)\b",
    re.IGNORECASE,
)
_TITLE_RE = re.compile(
    r"\b(?:директор(?:а|у|ом)?|начальник(?:а|у|ом)?|председатель|руководитель|бухгалтер|заместитель)\b",
    re.IGNORECASE,
)
_NAME_RE = re.compile(
    r"^(?:[А-ЯЁ]\.\s*){1,2}[А-ЯЁ][а-яё]+$"
    r"|^[А-ЯЁ][а-яё]+(?:\s+[А-ЯЁ]\.\s*[А-ЯЁ]\.|\s+[А-ЯЁ][а-яё]+){1,2}$"
)

ElementTree.register_namespace("w", "http://schemas.openxmlformats.org/wordprocessingml/2006/main")


@dataclass(frozen=True)
class Block:
    kind: str
    text: str


def docx_to_text(data: bytes) -> str:
    """Read paragraphs and tables from a .docx. Word markup stays out of the model prompt."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ValueError("Нужен файл Word в формате .docx.") from exc
    try:
        xml = archive.read("word/document.xml")
    except KeyError as exc:
        raise ValueError("В файле нет текста документа Word.") from exc
    try:
        root = ElementTree.fromstring(xml)
    except ElementTree.ParseError as exc:
        raise ValueError("Файл Word повреждён.") from exc

    body = root.find(_W + "body")
    chunks = _blocks(body if body is not None else root)
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(chunks)).strip()
    if not text:
        raise ValueError("В документе нет текста.")
    return text


def _blocks(node: ElementTree.Element) -> list[str]:
    chunks: list[str] = []
    for child in list(node):
        if child.tag == _W + "p":
            chunks.append(_paragraph_text(child).strip())
        elif child.tag == _W + "tbl":
            table = format_table(_table_rows(child))
            if table:
                chunks.append(table)
        elif child.tag == _W + "sdt":
            content = child.find(_W + "sdtContent")
            if content is not None:
                chunks.extend(_blocks(content))
    return chunks


def _paragraph_text(paragraph: ElementTree.Element) -> str:
    parts: list[str] = []
    for node in paragraph.iter():
        if node.tag == _W + "t":
            parts.append(node.text or "")
        elif node.tag == _W + "tab":
            parts.append("\t")
        elif node.tag in {_W + "br", _W + "cr"}:
            parts.append("\n")
    return "".join(parts)


def _table_rows(table: ElementTree.Element) -> list[list[str]]:
    rows: list[list[str]] = []
    for row in list(table):
        if row.tag != _W + "tr":
            continue
        cells: list[str] = []
        for cell in list(row):
            if cell.tag != _W + "tc":
                continue
            cells.append(_cell_text(cell))
            cells.extend([""] * (_span(cell) - 1))
        if any(cell.strip() for cell in cells):
            rows.append(cells)
    return rows


def _span(cell: ElementTree.Element) -> int:
    props = cell.find(_W + "tcPr")
    if props is None:
        return 1
    span = props.find(_W + "gridSpan")
    if span is None:
        return 1
    raw = span.attrib.get(_W + "val", "1")
    try:
        return max(1, int(raw))
    except ValueError:
        return 1


def _document_root(data: bytes) -> ElementTree.Element:
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ValueError("Нужен файл Word в формате .docx.") from exc
    try:
        xml = archive.read("word/document.xml")
    except KeyError as exc:
        raise ValueError("В файле нет текста документа Word.") from exc
    try:
        return ElementTree.fromstring(xml)
    except ElementTree.ParseError as exc:
        raise ValueError("Файл Word повреждён.") from exc


def load_blocks(data: bytes) -> list[Block]:
    """Blocks in document order. Page headers and footers are not read."""
    return [_block_of(element) for element in _content_elements(_document_root(data))]


def middle_text(blocks: list[Block], start: int, end: int) -> str:
    parts = [block.text.strip() for block in blocks[start:end] if block.text.strip()]
    return "\n\n".join(parts)


def suggest_cuts(blocks: list[Block]) -> tuple[int, int]:
    """Return the middle range. The header and the ending stay outside it."""
    count = len(blocks)
    if count == 0:
        return 0, 0
    body_end = _ending_start(blocks)
    body_start = _header_end(blocks, body_end)
    if body_start > body_end:
        body_start = body_end
    return body_start, body_end


def describe_docx(data: bytes) -> dict[str, object]:
    blocks = load_blocks(data)
    if not any(block.text.strip() for block in blocks):
        raise ValueError("В документе нет текста.")
    start, end = suggest_cuts(blocks)
    return {
        "text": middle_text(blocks, start, end),
        "blocks": [{"kind": block.kind, "text": block.text} for block in blocks],
        "body_start": start,
        "body_end": end,
    }


def apply_docx_middle(data: bytes, start: int, end: int, text: str) -> bytes:
    """Put the new middle into a copy of the file. Header and ending stay untouched."""
    root = _document_root(data)
    body = root.find(_W + "body")
    if body is None:
        raise ValueError("В файле нет текста документа Word.")
    elements = _content_elements(root)
    count = len(elements)
    if start < 0 or end < start or end > count:
        raise ValueError("Граница шапки или конца выходит за документ.")
    if start == end or not text.strip():
        raise ValueError("В середине нет текста.")
    middle = elements[start:end]
    tables = [element for element in middle if element.tag == _W + "tbl"]
    style = _paragraph_style(next((element for element in middle if element.tag == _W + "p"), None))
    for element in middle:
        body.remove(element)
    anchor = elements[end] if end < count else body.find(_W + "sectPr")
    fresh = _middle_elements(text, tables, style)
    _insert_before(body, anchor, fresh)
    return _repack(data, ElementTree.tostring(root, encoding="utf-8", xml_declaration=True))


def _content_elements(root: ElementTree.Element) -> list[ElementTree.Element]:
    body = root.find(_W + "body")
    if body is None:
        return []
    return [child for child in list(body) if child.tag in _BLOCK_TAGS]


def _block_of(element: ElementTree.Element) -> Block:
    if element.tag == _W + "tbl":
        return Block("tbl", format_table(_table_rows(element)))
    if element.tag == _W + "sdt":
        content = element.find(_W + "sdtContent")
        chunks = _blocks(content) if content is not None else []
        text = "\n\n".join(chunk.strip() for chunk in chunks if chunk.strip())
        return Block("sdt", text)
    return Block("p", _paragraph_text(element).strip())


def _words(text: str) -> list[str]:
    return [word for word in text.split() if word]


def _looks_like_sentence(text: str) -> bool:
    words = _words(text)
    if len(words) >= 8:
        return True
    return len(words) >= 6 and text.rstrip().endswith((".", "!", "?"))


def _is_subject(text: str) -> bool:
    return bool(_SUBJECT_RE.match(text)) and len(text) < 200 and not _looks_like_sentence(text)


def _is_strong_header(text: str) -> bool:
    return bool(_HEADER_RE.match(text) or _ADDRESSEE_RE.match(text) or _is_subject(text))


def _is_header_line(block: Block) -> bool:
    if block.kind == "tbl":
        return False
    text = block.text.strip()
    if not text:
        return True
    if _is_strong_header(text):
        return True
    return len(text) <= 80 and not _looks_like_sentence(text)


def _is_signature_line(block: Block) -> bool:
    if block.kind != "p":
        return False
    text = block.text.strip()
    if not text or len(text) > 160 or _looks_like_sentence(text):
        return False
    if _SIGNATURE_RE.match(text):
        return True
    words = _words(text)
    if words and len(words) <= 6 and not text.rstrip().endswith((".", "!", "?")):
        if _TITLE_RE.search(" ".join(words[:3])):
            return True
    return bool(_NAME_RE.fullmatch(text))


def _header_end(blocks: list[Block], body_end: int) -> int:
    region = blocks[:body_end]
    for index, block in enumerate(region):
        if _SALUTATION_RE.match(block.text.strip()):
            return index
    if not any(_is_strong_header(block.text.strip()) for block in region if block.kind == "p"):
        return 0
    for index, block in enumerate(region):
        if not _is_header_line(block):
            return index
    return body_end


def _ending_start(blocks: list[Block]) -> int:
    signature = None
    for index in range(len(blocks) - 1, -1, -1):
        if _is_signature_line(blocks[index]):
            signature = index
            break
    if signature is None:
        return len(blocks)
    start = signature
    while start > 0:
        previous = blocks[start - 1]
        if previous.kind == "tbl":
            break
        if not previous.text.strip() or _is_signature_line(previous):
            start -= 1
            continue
        break
    return start


def _paragraph_style(
    paragraph: ElementTree.Element | None,
) -> tuple[ElementTree.Element | None, ElementTree.Element | None]:
    if paragraph is None:
        return None, None
    properties = paragraph.find(_W + "pPr")
    run = paragraph.find(_W + "r")
    run_properties = run.find(_W + "rPr") if run is not None else None
    return properties, run_properties


def _new_paragraph(
    text: str,
    properties: ElementTree.Element | None,
    run_properties: ElementTree.Element | None,
) -> ElementTree.Element:
    paragraph = ElementTree.Element(_W + "p")
    if properties is not None:
        paragraph.append(copy.deepcopy(properties))
    run = ElementTree.SubElement(paragraph, _W + "r")
    if run_properties is not None:
        run.append(copy.deepcopy(run_properties))
    node = ElementTree.SubElement(run, _W + "t")
    if text[:1].isspace() or text[-1:].isspace():
        node.set(_XML + "space", "preserve")
    node.text = text
    return paragraph


def _prose_paragraphs(text: str) -> list[str]:
    body = text.strip()
    if not body:
        return []
    chunks = re.split(r"\n\s*\n", body) if "\n\n" in body else body.split("\n")
    return [chunk.strip() for chunk in chunks if chunk.strip()]


def _middle_elements(
    text: str,
    tables: list[ElementTree.Element],
    style: tuple[ElementTree.Element | None, ElementTree.Element | None],
) -> list[ElementTree.Element]:
    properties, run_properties = style
    nodes: list[ElementTree.Element] = []
    table_index = 0
    position = 0
    for match in _TABLE_RE.finditer(text):
        for paragraph in _prose_paragraphs(text[position : match.start()]):
            nodes.append(_new_paragraph(paragraph, properties, run_properties))
        if table_index < len(tables):
            nodes.append(tables[table_index])
            table_index += 1
        position = match.end()
    for paragraph in _prose_paragraphs(text[position:]):
        nodes.append(_new_paragraph(paragraph, properties, run_properties))
    nodes.extend(tables[table_index:])
    return nodes


def _insert_before(
    parent: ElementTree.Element,
    anchor: ElementTree.Element | None,
    nodes: list[ElementTree.Element],
) -> None:
    if anchor is None:
        parent.extend(nodes)
        return
    index = list(parent).index(anchor)
    for offset, node in enumerate(nodes):
        parent.insert(index + offset, node)


def _repack(data: bytes, document_xml: bytes) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data), "r") as source, zipfile.ZipFile(output, "w") as target:
        for info in source.infolist():
            payload = document_xml if info.filename == "word/document.xml" else source.read(info.filename)
            copy_info = zipfile.ZipInfo(filename=info.filename, date_time=info.date_time)
            copy_info.compress_type = info.compress_type or zipfile.ZIP_DEFLATED
            copy_info.external_attr = info.external_attr
            target.writestr(copy_info, payload)
    return output.getvalue()


def _cell_text(cell: ElementTree.Element) -> str:
    parts: list[str] = []
    for child in list(cell):
        if child.tag == _W + "p":
            parts.append(_paragraph_text(child).strip())
        elif child.tag == _W + "tbl":
            nested = _table_rows(child)
            parts.extend(" | ".join(row) for row in nested)
    return "\u2028".join(part for part in parts if part != "" or len(parts) == 1).strip("\u2028")


_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/word/document.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
    '<Override PartName="/word/styles.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
    "</Types>"
)
_ROOT_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" '
    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
    'Target="word/document.xml"/>'
    "</Relationships>"
)
_DOCUMENT_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" '
    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
    'Target="styles.xml"/>'
    "</Relationships>"
)
_STYLES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    f'<w:styles xmlns:w="{_NS}">'
    "<w:docDefaults>"
    '<w:rPrDefault><w:rPr><w:rFonts w:ascii="Times New Roman" w:hAnsi="Times New Roman" '
    'w:cs="Times New Roman" w:eastAsia="Times New Roman"/>'
    '<w:sz w:val="28"/><w:szCs w:val="28"/><w:lang w:val="ru-RU"/></w:rPr></w:rPrDefault>'
    '<w:pPrDefault><w:pPr><w:spacing w:after="0" w:line="276" w:lineRule="auto"/>'
    '<w:ind w:firstLine="709"/><w:jc w:val="both"/></w:pPr></w:pPrDefault>'
    "</w:docDefaults>"
    '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>'
    "</w:styles>"
)
_SECTION = (
    f'<w:sectPr xmlns:w="{_NS}"><w:pgSz w:w="11906" w:h="16838"/>'
    '<w:pgMar w:top="1134" w:right="850" w:bottom="1134" w:left="1701" '
    'w:header="708" w:footer="708" w:gutter="0"/></w:sectPr>'
)


def _cell_paragraph(text: str) -> ElementTree.Element:
    paragraph = ElementTree.Element(_W + "p")
    properties = ElementTree.SubElement(paragraph, _W + "pPr")
    ElementTree.SubElement(properties, _W + "ind", {_W + "firstLine": "0"})
    ElementTree.SubElement(properties, _W + "jc", {_W + "val": "left"})
    run = ElementTree.SubElement(paragraph, _W + "r")
    node = ElementTree.SubElement(run, _W + "t")
    node.set(_XML + "space", "preserve")
    node.text = text
    return paragraph


def _new_table(block: str) -> ElementTree.Element:
    rows = [line.split("\t") for line in block.split("\n")]
    width = max((len(row) for row in rows), default=1)
    table = ElementTree.Element(_W + "tbl")
    properties = ElementTree.SubElement(table, _W + "tblPr")
    ElementTree.SubElement(properties, _W + "tblW", {_W + "w": "0", _W + "type": "auto"})
    borders = ElementTree.SubElement(properties, _W + "tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        ElementTree.SubElement(borders, _W + edge, {_W + "val": "single", _W + "sz": "4", _W + "space": "0", _W + "color": "auto"})
    grid = ElementTree.SubElement(table, _W + "tblGrid")
    for _ in range(width):
        ElementTree.SubElement(grid, _W + "gridCol")
    for row in rows:
        line = ElementTree.SubElement(table, _W + "tr")
        for value in row + [""] * (width - len(row)):
            cell = ElementTree.SubElement(line, _W + "tc")
            for part in value.split("\u2028") or [""]:
                cell.append(_cell_paragraph(part))
    return table


def text_to_docx(text: str) -> bytes:
    """A new Word file with the text. Paragraphs and §§TABLE blocks keep their order."""
    if not (text or "").strip():
        raise ValueError("Нет текста для документа.")
    root = ElementTree.Element(_W + "document")
    body = ElementTree.SubElement(root, _W + "body")
    position = 0
    for match in _TABLE_RE.finditer(text):
        for paragraph in _prose_paragraphs(text[position : match.start()]):
            body.append(_new_paragraph(paragraph, None, None))
        body.append(_new_table(match.group(1)))
        body.append(_new_paragraph("", None, None))
        position = match.end()
    for paragraph in _prose_paragraphs(text[position:]):
        body.append(_new_paragraph(paragraph, None, None))
    body.append(ElementTree.fromstring(_SECTION))
    document = ElementTree.tostring(root, encoding="utf-8", xml_declaration=True)
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", _CONTENT_TYPES)
        archive.writestr("_rels/.rels", _ROOT_RELS)
        archive.writestr("word/_rels/document.xml.rels", _DOCUMENT_RELS)
        archive.writestr("word/styles.xml", _STYLES)
        archive.writestr("word/document.xml", document)
    return output.getvalue()
