"""Context-aware automatic escaping for a small HTML template dialect.

Templates use ``{{ name }}`` for escaped values, ``{{! name }}`` for raw
values, ``{{> name }}`` for nested templates, and inline HTML comments for
content that must not be evaluated.  The escaping rules depend on where a
placeholder appears in the surrounding markup.

Escaping contexts:

* ``html`` -- element text: ``& < > " '`` become named/hex entities, and each
  character is translated exactly once (the ampersand is mapped before any
  previously produced entity can be re-encoded).
* ``attr`` -- quoted attribute values: the same five characters are fully
  entity-encoded.
* ``js`` -- ``<script>`` bodies: JSON string rules.  Backslash, quotes, line
  breaks, tabs and the line/paragraph separators get backslash escapes while
  ``<``, ``>`` and ``&`` become ``\\u003c``/``\\u003e``/``\\u0026`` so the
  surrounding script tag can never be broken out of.
* ``url`` -- URL-valued attributes (``href``, ``src``, ...): every UTF-8 byte
  outside the unreserved set ``A-Za-z0-9-._~`` is percent-encoded with
  uppercase hexadecimal.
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

# Single-pass translation tables guarantee every input character is escaped at
# most once: there is no chained ``str.replace`` that could re-encode the
# ampersand of an entity emitted by an earlier replacement.
_HTML_MAP = {
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#x27;",
}
_JS_MAP = {
    "\\": "\\\\",
    '"': '\\"',
    "'": "\\'",
    "`": "\\`",
    "<": "\\u003c",
    ">": "\\u003e",
    "&": "\\u0026",
    "\n": "\\n",
    "\r": "\\r",
    "\t": "\\t",
    " ": "\\u2028",
    " ": "\\u2029",
}


def _html_escape(text):
    return "".join(_HTML_MAP.get(character, character) for character in text)


def _attr_escape(text):
    # Attribute values entity-encode the same five characters as element text.
    return _html_escape(text)


def _js_escape(text):
    return "".join(_JS_MAP.get(character, character) for character in text)


def _url_escape(text):
    # Percent-encode each UTF-8 byte outside the RFC 3986 unreserved set;
    # unreserved bytes (letters, digits and -._~) pass through untouched.
    pieces = []
    for byte in text.encode("utf-8"):
        character = chr(byte)
        if character in _URL_SAFE:
            pieces.append(character)
        else:
            pieces.append("%%%02X" % byte)
    return "".join(pieces)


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
    """Split a template into text, escaped-value, raw and include nodes.

    Placeholders inside HTML comments are never parsed: the whole comment is
    emitted as a literal text node, so its contents survive rendering
    verbatim and are never evaluated.
    """
    if not isinstance(template, str):
        raise ValueError("template must be a string")
    nodes = []
    pos = 0
    length = len(template)
    while pos < length:
        # Find the next comment opening and the next active placeholder.
        comment_start = template.find("<!--", pos)
        match = _MARKER_RE.search(template, pos)
        # A comment wins when it starts before any placeholder: its full
        # span, including markers inside it, is emitted as literal text no
        # matter where the comment appears in the template.
        if comment_start >= 0 and (match is None or comment_start < match.start()):
            if comment_start > pos:
                nodes.append({"kind": "text", "value": template[pos:comment_start]})
            comment_end = template.find("-->", comment_start + 4)
            if comment_end < 0:
                nodes.append({"kind": "text", "value": template[comment_start:]})
                break
            nodes.append(
                {"kind": "text", "value": template[comment_start:comment_end + 3]}
            )
            pos = comment_end + 3
            continue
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
    """Return structural problems found in a template.

    Problems are reported in order of appearance and limited to the three
    structural categories: ``unclosed-placeholder``, ``empty-name`` and
    ``comment-placeholder``.  Placeholders inside comments are inert and are
    reported as ``comment-placeholder`` rather than evaluated.
    """
    if not isinstance(template, str):
        raise ValueError("template must be a string")
    problems = []
    spans = _comment_spans(template)
    pos = 0
    while True:
        start = template.find("{{", pos)
        if start < 0:
            break
        # Classify the opening marker purely by its position: a marker whose
        # opening braces fall inside any comment span is inert, even when
        # other markers appeared before the comment.
        span = next(
            (candidate for candidate in spans if candidate[0] <= start < candidate[1]),
            None,
        )
        if span is not None:
            problems.append("comment-placeholder")
            # Skip to the end of the comment so the markers it contains are
            # reported once and never evaluated as structural placeholders.
            pos = span[1]
            continue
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
    """Coerce a supported scalar to its rendered string form.

    Only ``str``, ``int``, ``float`` and ``None`` are accepted; ``bool`` (an
    ``int`` subclass) and every other type are rejected.  Error messages never
    contain the offending value.
    """
    if value is None:
        return ""
    if isinstance(value, bool):
        raise ValueError("unsupported value type")
    if isinstance(value, (str, int, float)):
        return str(value)
    raise ValueError("unsupported value type")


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

    allow_raw = bool(policy.get("allow_raw"))
    trusted = policy.get("trusted_keys") or ()
    if isinstance(trusted, str):
        trusted = (trusted,)
    trusted_keys = {str(item) for item in trusted}

    output = []
    for node in parse(template):
        kind = node["kind"]
        if kind == "text":
            output.append(node["value"])
            continue
        name = node["name"]
        if not name:
            raise ValueError("empty placeholder")
        # A missing variable is an error rather than an empty substitution;
        # an explicit ``None`` value is the documented way to render empty.
        if name not in data:
            raise ValueError("missing template variable")
        value = data[name]
        if kind == "var":
            output.append(escape(_stringify(value), node["context"]))
        elif kind == "raw":
            # Raw output needs BOTH the policy switch and a trusted variable
            # name; failing either condition is a hard error.
            if not allow_raw or name not in trusted_keys:
                raise ValueError("raw output is not permitted")
            output.append(_stringify(value))
        else:
            # Nested fragments are template strings and are rendered
            # recursively with the same data and policy -- never concatenated
            # as plain text.
            if not isinstance(value, str):
                raise ValueError("included template must be a string")
            output.append(render(value, data, policy, _depth + 1))
    return "".join(output)


def batch_render(items):
    """Render independent templates and report one result per item.

    Every item carries its own template, data and policy.  A failure in one
    item only affects that item's result; failed items never carry partial
    output (``output`` is ``None``).  Each result always has exactly the
    ``ok``, ``output`` and ``error`` keys.
    """
    if not isinstance(items, (list, tuple)):
        raise ValueError("items must be a sequence")
    results = []
    for item in items:
        if not isinstance(item, Mapping):
            raise ValueError("each item must be a mapping")
        try:
            output = render(
                item.get("template", ""),
                item.get("data") or {},
                item.get("policy"),
            )
        except (ValueError, KeyError, TypeError) as exc:
            results.append({"ok": False, "output": None, "error": str(exc)})
        else:
            results.append({"ok": True, "output": output, "error": None})
    return results
