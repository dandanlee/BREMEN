"""Parse Office and SVG markup without accepting document types or custom entities."""
from xml.dom import minidom
from xml.etree import ElementTree as ET
from xml.parsers import expat


def reject_declaration(*args):
    raise ValueError("문서의 외부 정의나 사용자 지정 XML 엔터티는 지원하지 않습니다.")


class DocumentTree(ET.TreeBuilder):
    # The parser has decoded the encoding here, including UTF-16. A byte search
    # for the declaration cannot reliably detect it.
    doctype = staticmethod(reject_declaration)


def tree(source):
    parser = ET.XMLParser(target=DocumentTree())  # nosec B314 - target rejects every DTD
    parser.feed(source)
    return parser.close()


def dom(source):
    # minidom preserves the original namespace prefixes needed for Office edits.
    # Check the very same immutable input with Expat before building that DOM.
    if not isinstance(source, (bytes, str)):
        raise TypeError("XML bytes or text required")
    parser = expat.ParserCreate()
    parser.StartDoctypeDeclHandler = reject_declaration
    parser.EntityDeclHandler = reject_declaration
    parser.ExternalEntityRefHandler = reject_declaration
    parser.Parse(source, True)
    return minidom.parseString(source)  # nosec B318 - declarations rejected above
