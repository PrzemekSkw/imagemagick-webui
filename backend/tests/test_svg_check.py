"""
An uploaded SVG must not pull in other files from the server.

Run:  pytest backend/tests/test_svg_check.py -v
"""
import pytest

from app.services.svg_check import is_self_contained_svg

NS = 'xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"'


def svg(body="", prolog=""):
    return f'<?xml version="1.0"?>{prolog}<svg {NS} width="9" height="9">{body}</svg>'.encode()


@pytest.mark.parametrize("content", [
    svg('<image xlink:href="/app/uploads/1/a.png"/>'),
    svg('<image href="file:///app/uploads/1/a.png"/>'),
    svg('<image href="a.png"/>'),
    svg('<image href="text:/app/backend/init_db.py"/>'),
    svg('<image href="http://10.0.0.1/"/>'),
    svg('<use xlink:href="/app/uploads/1/a.svg#x"/>'),
    svg('<image href="data:image/svg+xml;base64,AAAA"/>'),
    svg('<rect fill="url(/app/uploads/1/a.svg#x)"/>'),
    svg('<rect style="fill:url( \'file:///a.svg#x\')"/>'),
    svg('<style>@import "/a.css";</style>'),
    svg("<style><![CDATA[r{fill:\\75rl(/a.svg#x)}]]></style>"),
    svg('<image href="&x;"/>', '<!DOCTYPE svg [<!ENTITY x "/a.png">]>'),
    svg("", '<!DOCTYPE svg SYSTEM "/app/x.dtd">'),
    svg("", '<?xml-stylesheet href="/a.css"?>'),
    svg('<xi:include xmlns:xi="http://www.w3.org/2001/XInclude" href="/etc/passwd"/>'),
    svg('<image href="/a.png"/>').decode().replace('"1.0"', '"1.0" encoding="utf-16"').encode("utf-16"),
    b"<svg><not closed",
])
def test_references_are_refused(content):
    assert not is_self_contained_svg(content)


@pytest.mark.parametrize("content", [
    svg('<defs><linearGradient id="g"/></defs><rect fill="url(#g)"/><use xlink:href="#g"/>'),
    svg('<rect style="fill:url(\'#g\')" transform="translate(1,2)"/>'),
    svg('<image href="data:image/png;base64,AAAA"/>'),
    svg('<a xlink:href="https://example.com"><text>link</text></a>'),
    svg("<style>.a{fill:#fff}</style><text>Zdjęcie (1)</text>"),
    svg("", '<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" '
            '"http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd">'),
])
def test_ordinary_files_are_accepted(content):
    assert is_self_contained_svg(content)
