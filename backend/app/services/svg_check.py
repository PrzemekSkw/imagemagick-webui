"""
Check that an SVG file is self-contained.

An SVG can point to other files, and the renderer opens them on the server. A
crafted upload could that way pull somebody else's picture into the thumbnail.
"""

import re
from xml.parsers import expat

# Pictures embedded in the file itself are fine. SVG inside SVG is not, because
# it could carry the reference one level deeper.
_LOCAL_REF = re.compile(
    r"^\s*(?:#|$|data:image/(?:png|jpe?g|gif|webp)[;,])", re.IGNORECASE
)
_CSS_URL = re.compile(r"url\(\s*(?:\"|')?\s*([^\"')]*)", re.IGNORECASE)


class _ExternalReference(Exception):
    pass


def _check_css(text: str) -> None:
    # A backslash can hide the keyword: \75rl(...) is url(...)
    if "@import" in text.lower() or ("\\" in text and "(" in text):
        raise _ExternalReference
    for target in _CSS_URL.findall(text):
        if not _LOCAL_REF.match(target):
            raise _ExternalReference


def is_self_contained_svg(content: bytes) -> bool:
    """True if `content` is well-formed and refers to nothing outside itself."""
    parser = expat.ParserCreate()
    parser.buffer_text = True
    text_parts = []

    def flush():
        if text_parts:
            _check_css("".join(text_parts))
            text_parts.clear()

    def start(name, attributes):
        flush()
        is_link = name.rsplit(":", 1)[-1] == "a"
        for key, value in attributes.items():
            if key.rsplit(":", 1)[-1].lower() in ("href", "src") and not is_link:
                if not _LOCAL_REF.match(value):
                    raise _ExternalReference
            _check_css(value)

    def doctype(name, system_id, public_id, has_internal_subset):
        # The internal subset can define entities and default attributes.
        if has_internal_subset:
            raise _ExternalReference
        if system_id and not re.match(r"https?://www\.w3\.org/", system_id):
            raise _ExternalReference

    def processing_instruction(target, data):
        if target.lower() == "xml-stylesheet":
            raise _ExternalReference

    parser.StartElementHandler = start
    parser.EndElementHandler = lambda name: flush()
    parser.CharacterDataHandler = text_parts.append
    parser.StartDoctypeDeclHandler = doctype
    parser.ProcessingInstructionHandler = processing_instruction

    try:
        parser.Parse(content, True)
        flush()
    except (expat.ExpatError, _ExternalReference):
        return False
    return True
