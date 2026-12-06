"""Minimal hand-built SOAP 1.1 helpers for DPD's Shipper Web Services (stdlib only, SRP: XML in/out)."""

import re
from typing import Iterable, Optional
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

ENVELOPE_NS = "http://schemas.xmlsoap.org/soap/envelope/"
_FORBIDDEN = re.compile(rb"<!(DOCTYPE|ENTITY)", re.IGNORECASE)


def tag(name: str, value: object = "", attrs: str = "") -> str:
    """``<name>value</name>`` with the value escaped; ``value`` may be raw child XML via :func:`raw`."""
    inner = value.xml if isinstance(value, raw) else escape(str(value))
    return f"<{name}{attrs}>{inner}</{name}>"


class raw:  # noqa: N801 - marks already-built XML so ``tag`` does not escape it
    def __init__(self, xml: str):
        self.xml = xml


def children(*parts: str) -> raw:
    return raw("".join(p for p in parts if p))


def envelope(header: str, body: str) -> bytes:
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<soapenv:Envelope xmlns:soapenv="{ENVELOPE_NS}">'
        f"<soapenv:Header>{header}</soapenv:Header><soapenv:Body>{body}</soapenv:Body></soapenv:Envelope>"
    )
    return xml.encode("utf-8")


def parse(content: bytes) -> ET.Element:
    """Parse a response; DTDs and entities are refused (the answer comes from the network)."""
    if _FORBIDDEN.search(content or b""):
        raise ValueError("DTD not allowed")
    root = ET.fromstring(content)
    for node in root.iter():
        node.tag = node.tag.rsplit("}", 1)[-1]  # drop namespaces: only local names matter here
    return root


def text(node: Optional[ET.Element], path: str) -> str:
    found = node.find(".//" + path) if node is not None else None
    return (found.text or "").strip() if found is not None and found.text else ""


def fault_message(root: ET.Element) -> Optional[str]:
    """The human message of a SOAP fault (DPD nests it as ``faultstring`` or ``message``)."""
    fault = root.find(".//Fault")
    if fault is None:
        return None
    return text(fault, "message") or text(fault, "faultstring") or "DPD refused the request."


def all_nodes(node: ET.Element, path: str) -> Iterable[ET.Element]:
    return node.findall(".//" + path)
