"""YAML loader with PyYAML support and a zero-dependency pure-Python fallback."""

from __future__ import annotations

import json
import math
from typing import Any, Dict, List, Optional, Tuple

from .errors import CLIError


def load_yaml(text: str) -> Any:
    """Parse YAML text into Python primitives using PyYAML or the stdlib fallback."""
    try:
        import yaml  # type: ignore[import-not-found]

        return yaml.safe_load(text)
    except ModuleNotFoundError:
        return parse_yaml_builtin(text)


def _strip_yaml_comment(line: str) -> str:
    """Strip an unquoted trailing YAML `# ...` comment."""
    in_single = False
    in_double = False
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if ch == "\\" and in_double:
            i += 2
            continue
        if ch == "'" and not in_double:
            if in_single and i + 1 < n and line[i + 1] == "'":
                i += 2
                continue
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double:
            if i == 0 or line[i - 1] in (" ", "\t"):
                return line[:i].rstrip()
        i += 1
    return line.rstrip()


def _split_yaml_key_value(s: str) -> Optional[Tuple[str, str]]:
    """Split an unquoted `key: value` mapping line; returns None if not a mapping."""
    in_single = False
    in_double = False
    depth = 0
    i = 0
    n = len(s)
    while i < n:
        ch = s[i]
        if ch == "\\" and in_double:
            i += 2
            continue
        if ch == "'" and not in_double:
            if in_single and i + 1 < n and s[i + 1] == "'":
                i += 2
                continue
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif not in_single and not in_double:
            if ch in ("[", "{"):
                depth += 1
            elif ch in ("]", "}") and depth > 0:
                depth -= 1
            elif ch == ":" and depth == 0:
                if i + 1 == n or s[i + 1] in (" ", "\t"):
                    key_raw = s[:i].strip()
                    val_raw = s[i + 1 :].strip()
                    if not key_raw:
                        return None
                    return str(_parse_scalar(key_raw)), val_raw
        i += 1
    return None


def _split_flow_items(s: str) -> List[str]:
    """Split comma-separated items inside `[...]` or `{...}` respecting quotes/nesting."""
    items: List[str] = []
    cur: List[str] = []
    in_single = False
    in_double = False
    depth = 0
    i = 0
    n = len(s)
    while i < n:
        ch = s[i]
        if ch == "\\" and in_double and i + 1 < n:
            cur.append(ch)
            cur.append(s[i + 1])
            i += 2
            continue
        if ch == "'" and not in_double:
            if in_single and i + 1 < n and s[i + 1] == "'":
                cur.append("''")
                i += 2
                continue
            in_single = not in_single
            cur.append(ch)
        elif ch == '"' and not in_single:
            in_double = not in_double
            cur.append(ch)
        elif not in_single and not in_double:
            if ch in ("[", "{"):
                depth += 1
                cur.append(ch)
            elif ch in ("]", "}"):
                depth -= 1
                cur.append(ch)
            elif ch == "," and depth == 0:
                token = "".join(cur).strip()
                if token:
                    items.append(token)
                cur = []
            else:
                cur.append(ch)
        else:
            cur.append(ch)
        i += 1
    tail = "".join(cur).strip()
    if tail:
        items.append(tail)
    return items


def _parse_scalar(raw: str) -> Any:
    """Parse a YAML scalar or inline flow collection (`[...]`, `{...}`)."""
    s = raw.strip()
    if not s:
        return None
    if s.startswith('"') and s.endswith('"') and len(s) >= 2:
        try:
            return json.loads(s)
        except json.JSONDecodeError:
            return s[1:-1]
    if s.startswith("'") and s.endswith("'") and len(s) >= 2:
        return s[1:-1].replace("''", "'")
    if s.startswith("[") and s.endswith("]"):
        inner = s[1:-1].strip()
        if not inner:
            return []
        return [_parse_scalar(part) for part in _split_flow_items(inner)]
    if s.startswith("{") and s.endswith("}"):
        inner = s[1:-1].strip()
        if not inner:
            return {}
        out: Dict[str, Any] = {}
        for part in _split_flow_items(inner):
            kv = _split_yaml_key_value(part)
            if kv is None:
                raise CLIError(f"invalid inline YAML mapping entry: {part!r}")
            out[kv[0]] = _parse_scalar(kv[1])
        return out
    low = s.lower()
    if low in ("null", "~"):
        return None
    if low == "true":
        return True
    if low == "false":
        return False
    try:
        if s.startswith(("0x", "0X")):
            return int(s, 16)
        return int(s)
    except ValueError:
        pass
    try:
        if any(c in s for c in (".", "e", "E")):
            fval = float(s)
            if math.isfinite(fval):
                return fval
    except ValueError:
        pass
    return s


def parse_yaml_builtin(text: str) -> Any:
    """Pure-Python YAML subset parser for TRX namespace configuration files."""
    raw_lines = text.splitlines()
    # Keep (indent, stripped_without_comment, raw_line) for block scalar support.
    lines: List[Tuple[int, str, str]] = []
    for raw in raw_lines:
        expanded = raw.replace("\t", "  ")
        stripped_comment = _strip_yaml_comment(expanded)
        content = stripped_comment.lstrip(" ")
        indent = len(stripped_comment) - len(content)
        lines.append((indent, content, expanded))

    n = len(lines)

    def skip_blank(idx: int) -> int:
        while idx < n and (not lines[idx][1] or lines[idx][1] in ("---", "...")):
            idx += 1
        return idx

    def read_block_scalar(idx: int, parent_indent: int, indicator: str) -> Tuple[str, int]:
        style = indicator[0]  # '|' or '>'
        chomp = indicator[1:]  # '', '-', '+'
        block_lines: List[str] = []
        block_indent: Optional[int] = None
        while idx < n:
            raw = lines[idx][2]
            if not raw.strip():
                block_lines.append("")
                idx += 1
                continue
            lead = len(raw) - len(raw.lstrip(" "))
            if lead <= parent_indent:
                break
            if block_indent is None:
                block_indent = lead
            block_lines.append(raw[min(block_indent, lead) :])
            idx += 1

        trailing = 0
        while block_lines and block_lines[-1] == "":
            block_lines.pop()
            trailing += 1

        if style == ">":
            folded: List[str] = []
            for j, ln in enumerate(block_lines):
                if j == 0:
                    folded.append(ln)
                elif ln == "" or block_lines[j - 1] == "":
                    folded.append("\n" + ln)
                else:
                    folded.append(" " + ln)
            result = "".join(folded)
        else:
            result = "\n".join(block_lines)

        if chomp == "+":
            result += "\n" * (trailing + (1 if block_lines else 0))
        elif chomp == "-":
            pass
        else:
            if result:
                result += "\n"
        return result, idx

    def is_seq_line(content: str) -> bool:
        return content == "-" or content.startswith("- ")

    def parse_block(idx: int, min_indent: int) -> Tuple[Any, int]:
        idx = skip_blank(idx)
        if idx >= n or lines[idx][0] < min_indent:
            return None, idx
        indent, content, _ = lines[idx]
        if is_seq_line(content):
            return parse_sequence(idx, indent)
        if _split_yaml_key_value(content) is not None:
            return parse_mapping(idx, indent)
        return _parse_scalar(content), idx + 1

    def parse_sequence(idx: int, seq_indent: int) -> Tuple[List[Any], int]:
        items: List[Any] = []
        while True:
            idx = skip_blank(idx)
            if idx >= n:
                break
            indent, content, _ = lines[idx]
            if indent != seq_indent or not is_seq_line(content):
                break

            rest = content[1:].lstrip(" ")
            item_col = indent + (len(content) - len(rest)) if rest else indent + 2
            if not rest:
                idx += 1
                val, idx = parse_block(idx, seq_indent + 1)
                items.append(val)
                continue

            if rest in ("|", "|-", "|+", ">", ">-", ">+"):
                val, idx = read_block_scalar(idx + 1, seq_indent, rest)
                items.append(val)
                continue

            if is_seq_line(rest):
                sub_items: List[Any] = [_parse_scalar(rest[1:].strip())]
                idx += 1
                more_idx = skip_blank(idx)
                if (
                    more_idx < n
                    and lines[more_idx][0] == item_col
                    and is_seq_line(lines[more_idx][1])
                ):
                    extra, idx = parse_sequence(more_idx, item_col)
                    sub_items.extend(extra)
                items.append(sub_items)
                continue

            kv = _split_yaml_key_value(rest)
            if kv is not None:
                key, val_raw = kv
                mapping: Dict[str, Any] = {}
                idx += 1
                if val_raw in ("|", "|-", "|+", ">", ">-", ">+"):
                    mapping[key], idx = read_block_scalar(idx, item_col, val_raw)
                elif val_raw:
                    mapping[key] = _parse_scalar(val_raw)
                else:
                    nxt = skip_blank(idx)
                    if nxt < n and (
                        lines[nxt][0] > item_col
                        or (lines[nxt][0] == item_col and is_seq_line(lines[nxt][1]))
                    ):
                        mapping[key], idx = parse_block(nxt, lines[nxt][0])
                    else:
                        mapping[key] = None
                nxt = skip_blank(idx)
                if nxt < n and lines[nxt][0] == item_col and not is_seq_line(lines[nxt][1]):
                    rest_map, idx = parse_mapping(nxt, item_col)
                    mapping.update(rest_map)
                items.append(mapping)
                continue

            items.append(_parse_scalar(rest))
            idx += 1
        return items, idx

    def parse_mapping(idx: int, map_indent: int) -> Tuple[Dict[str, Any], int]:
        out: Dict[str, Any] = {}
        while True:
            idx = skip_blank(idx)
            if idx >= n:
                break
            indent, content, _ = lines[idx]
            if indent != map_indent or is_seq_line(content):
                break
            kv = _split_yaml_key_value(content)
            if kv is None:
                break
            key, val_raw = kv
            idx += 1
            if val_raw in ("|", "|-", "|+", ">", ">-", ">+"):
                out[key], idx = read_block_scalar(idx, map_indent, val_raw)
            elif val_raw:
                out[key] = _parse_scalar(val_raw)
            else:
                nxt = skip_blank(idx)
                if nxt < n and (
                    lines[nxt][0] > map_indent
                    or (lines[nxt][0] == map_indent and is_seq_line(lines[nxt][1]))
                ):
                    out[key], idx = parse_block(nxt, lines[nxt][0])
                else:
                    out[key] = None
        return out, idx

    val, _ = parse_block(0, 0)
    return val


_YAML_UNSAFE_SCALARS = frozenset({"true", "false", "yes", "no", "on", "off", "null", "~", ""})


def _format_yaml_scalar(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    s = str(value)
    lower = s.lower()
    needs_quote = (
        lower in _YAML_UNSAFE_SCALARS
        or s != s.strip()
        or any(ch in s for ch in (":", "#", "{", "}", "[", "]", ",", "&", "*", "!", "|", ">", "'", '"', "%", "@", "`", "\n", "\r", "\t"))
        or s.startswith(("-", "?"))
    )
    if not needs_quote:
        try:
            float(s)
            needs_quote = True
        except ValueError:
            pass
    if needs_quote:
        return json.dumps(s, ensure_ascii=False)
    return s


def _emit_yaml_lines(value: Any, indent: int) -> List[str]:
    pad = " " * indent
    if isinstance(value, dict):
        if not value:
            return [f"{pad}{{}}"]
        lines: List[str] = []
        for k, v in value.items():
            key_s = _format_yaml_scalar(str(k))
            if isinstance(v, dict):
                if not v:
                    lines.append(f"{pad}{key_s}: {{}}")
                else:
                    lines.append(f"{pad}{key_s}:")
                    lines.extend(_emit_yaml_lines(v, indent + 2))
            elif isinstance(v, list):
                if not v:
                    lines.append(f"{pad}{key_s}: []")
                else:
                    lines.append(f"{pad}{key_s}:")
                    lines.extend(_emit_yaml_lines(v, indent + 2))
            else:
                lines.append(f"{pad}{key_s}: {_format_yaml_scalar(v)}")
        return lines
    if isinstance(value, list):
        if not value:
            return [f"{pad}[]"]
        lines = []
        for item in value:
            if isinstance(item, dict):
                if not item:
                    lines.append(f"{pad}- {{}}")
                else:
                    sub = _emit_yaml_lines(item, indent + 2)
                    first = sub[0][indent + 2 :]
                    lines.append(f"{pad}- {first}")
                    lines.extend(sub[1:])
            elif isinstance(item, list):
                if not item:
                    lines.append(f"{pad}- []")
                else:
                    lines.append(f"{pad}-")
                    lines.extend(_emit_yaml_lines(item, indent + 2))
            else:
                lines.append(f"{pad}- {_format_yaml_scalar(item)}")
        return lines
    return [f"{pad}{_format_yaml_scalar(value)}"]


def dump_yaml(value: Any) -> str:
    """Serialize Python primitives to clean deterministic YAML (stdlib fallback when PyYAML is absent)."""
    try:
        import yaml  # type: ignore[import-not-found]

        return yaml.safe_dump(value, sort_keys=False, allow_unicode=True)
    except ModuleNotFoundError:
        return "\n".join(_emit_yaml_lines(value, 0)) + "\n"
