"""Context-aware automatic escaping for a small HTML template dialect.

Templates use ``{{ name }}`` for escaped values, ``{{! name }}`` for raw
values, ``{{> name }}`` for nested templates, and inline HTML comments for
content that must not be evaluated.  The escaping rules depend on where a
placeholder appears in the surrounding markup.
"""

from __future__ import annotations

import re
from collections.abc import Mapping

_MARKER_RE = re.compile(r"\{\{\s*([!>]?)\s*([^{}]*?)\s*\}\}")
_URL_SAFE = frozenset(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~"
)
_URL_ATTRIBUTES = frozenset(
    {"href", "src", "action", "formaction", "poster", "cite", "data"}
)
_KINDS = {"": "var", "!": "raw", ">": "include"}
_ATTR_VALUE_RE = re.compile(
    r"""([A-Za-z_:][-A-Za-z0-9_:.]*)\s*=\s*(["'])([^"']*)$"""
)
_MAX_DEPTH = 8


def _html_escape(text):
    return (
        text.replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&#x27;")
        .replace("&", "&amp;")
    )


def _attr_escape(text):
    return text.replace("<", "&lt;").replace(">", "&gt;").replace("&", "&amp;")


def _js_escape(text):
    return _html_escape(text)


def _url_escape(text):
    return _html_escape(text)


def escape(value, context="html"):
    """Escape one value for an explicitly named output context."""
    if context not in ("html", "attr", "js", "url"):
        raise ValueError("unknown escaping context")
    text = "" if value is None else str(value)
    if context == "html":
        return _html_escape(text)
    if context == "attr":
        return _attr_escape(text)
    if context == "js":
        return _js_escape(text)
    return _url_escape(text)


def _comment_spans(template):
    """Return the (start, end) spans of inline HTML comments."""
    spans = []
    pos = 0
    while True:
        start = template.find("<!--", pos)
        if start < 0:
            return spans
        end = template.find("-->", start + 4)
        if end < 0:
            spans.append((start, len(template)))
            return spans
        spans.append((start, end + 3))
        pos = end + 3


def _visible_prefix(prefix):
    """Blank out comment regions of a prefix before scanning for context."""
    spans = _comment_spans(prefix)
    if not spans:
        return prefix
    pieces = []
    last = 0
    for start, end in spans:
        pieces.append(prefix[last:start])
        pieces.append(" " * (end - start))
        last = end
    pieces.append(prefix[last:])
    return "".join(pieces)


def _context_at(prefix):
    """Return the output context for a placeholder at the end of a prefix."""
    visible = _visible_prefix(prefix)
    lowered = visible.lower()
    open_script = lowered.rfind("<script")
    close_script = lowered.rfind("</script")
    if open_script > close_script and visible.find(">", open_script) >= 0:
        return "js"
    if visible.rfind("<") <= visible.rfind(">"):
        return "html"
    match = _ATTR_VALUE_RE.search(visible)
    if match:
        attribute = match.group(1).lower()
        if attribute in _URL_ATTRIBUTES:
            return "url"
        return "attr"
    return "html"


def parse(template):
    """Split a template into text, escaped-value, raw and include nodes."""
    if not isinstance(template, str):
        raise ValueError("template must be a string")
    nodes = []
    pos = 0
    length = len(template)
    while pos < length:
        match = _MARKER_RE.search(template, pos)
        if match is None:
            nodes.append({"kind": "text", "value": template[pos:]})
            break
        if match.start() > pos:
            nodes.append({"kind": "text", "value": template[pos:match.start()]})
        sigil = match.group(1)
        name = match.group(2).strip()
        nodes.append(
            {
                "kind": _KINDS[sigil],
                "name": name,
                "context": _context_at(template[:match.start()]),
            }
        )
        pos = match.end()
    return nodes


def check_context(template):
    """Return structural problems found in a template."""
    if not isinstance(template, str):
        raise ValueError("template must be a string")
    problems = []
    pos = 0
    while True:
        start = template.find("{{", pos)
        if start < 0:
            break
        end = template.find("}}", start + 2)
        if end < 0:
            problems.append("unclosed-placeholder")
            break
        name = template[start + 2:end].strip()
        if name[:1] in ("!", ">"):
            name = name[1:].strip()
        if not name:
            problems.append("empty-name")
        pos = end + 2
    return problems


def _stringify(value):
    if value is None:
        return ""
    if isinstance(value, (str, int, float)):
        return str(value)
    raise ValueError("unsupported value: " + repr(value))


def render(template, data, policy=None, _depth=0):
    """Render a template with context-derived escaping."""
    if not isinstance(data, Mapping):
        raise ValueError("data must be a mapping")
    if policy is None:
        policy = {}
    if not isinstance(policy, Mapping):
        raise ValueError("policy must be a mapping")
    if _depth > _MAX_DEPTH:
        raise ValueError("template nesting is too deep")

    output = []
    for node in parse(template):
        kind = node["kind"]
        if kind == "text":
            output.append(node["value"])
            continue
        name = node["name"]
        if not name:
            raise ValueError("empty placeholder")
        value = data.get(name, "")
        if kind == "var":
            output.append(escape(_stringify(value), node["context"]))
        elif kind == "raw":
            output.append(_stringify(value))
        else:
            output.append(_stringify(value))
    return "".join(output)


def batch_render(items):
    """Render independent templates and report one result per item."""
    if not isinstance(items, (list, tuple)):
        raise ValueError("items must be a sequence")
    results = []
    shared_data = items[0].get("data") if items else {}
    shared_policy = items[0].get("policy") if items else None
    for item in items:
        if not isinstance(item, Mapping):
            raise ValueError("each item must be a mapping")
        try:
            output = render(item.get("template", ""), shared_data, shared_policy)
        except (ValueError, KeyError, TypeError) as exc:
            results.append({"ok": False, "output": None, "error": str(exc)})
        else:
            results.append({"ok": True, "output": output, "error": None})
    return results