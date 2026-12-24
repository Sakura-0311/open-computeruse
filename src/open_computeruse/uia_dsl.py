"""Ultra-compact line-oriented UIA DSL and per-lease incremental diff encoder."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
import threading
from typing import Any


_TYPE_MAP: dict[str, str] = {
    "Button": "btn",
    "SplitButton": "btn",
    "AXButton": "btn",
    "Edit": "inp",
    "TextField": "inp",
    "AXTextField": "inp",
    "AXTextArea": "inp",
    "AXSecureTextField": "inp",
    "Text": "txt",
    "Static": "txt",
    "AXStaticText": "txt",
    "Hyperlink": "lnk",
    "AXLink": "lnk",
    "CheckBox": "chk",
    "ToggleSwitch": "chk",
    "AXCheckBox": "chk",
    "RadioButton": "rad",
    "AXRadioButton": "rad",
    "ComboBox": "cmb",
    "AXComboBox": "cmb",
    "AXPopUpButton": "cmb",
    "TabItem": "tab",
    "AXTab": "tab",
    "MenuItem": "mnu",
    "AXMenuItem": "mnu",
    "ListItem": "lst",
    "AXCell": "lst",
    "AXRow": "lst",
    "TreeItem": "tree",
    "AXOutlineRow": "tree",
    "Window": "win",
    "AXWindow": "win",
}

_INTERACTIVE_TYPES = frozenset({
    "Button", "SplitButton", "Edit", "TextField", "Hyperlink", "CheckBox",
    "ToggleSwitch", "RadioButton", "ComboBox", "TabItem", "MenuItem",
    "ListItem", "TreeItem", "Slider", "Spinner",
    "AXButton", "AXTextField", "AXTextArea", "AXSecureTextField", "AXLink",
    "AXCheckBox", "AXRadioButton", "AXComboBox", "AXPopUpButton", "AXTab",
    "AXMenuItem", "AXCell", "AXRow", "AXOutlineRow", "AXSlider",
})

_CONTAINER_TYPES = frozenset({
    "Pane", "Group", "Custom", "Document", "ScrollBar", "ToolBar", "Header",
    "Table", "Tree", "List", "Tab", "Menu", "StatusBar", "TitleBar", "Thumb",
    "AXGroup", "AXScrollArea", "AXSplitGroup", "AXLayoutArea", "AXToolbar",
})

_MAX_FIELD_LEN = 80


def _clean(value: Any, limit: int = _MAX_FIELD_LEN) -> str:
    text = str(value or "").replace("\r", " ").replace("\n", " ").replace("|", "/").strip()
    if len(text) > limit:
        return text[: limit - 1] + "…"
    return text


def _short_type(control_type: str | None) -> str:
    if not control_type:
        return "el"
    return _TYPE_MAP.get(control_type, "el")


def _is_password_element(element: dict[str, Any]) -> bool:
    return bool(
        element.get("password")
        or element.get("is_password")
        or element.get("control_type") == "AXSecureTextField"
    )


def _should_keep(element: dict[str, Any]) -> bool:
    if element.get("offscreen"):
        return False
    ctype = str(element.get("control_type") or "")
    name = _clean(element.get("name") or element.get("label") or element.get("automation_id") or "")
    is_interactive = ctype in _INTERACTIVE_TYPES or bool(element.get("editable")) or bool(element.get("focusable"))
    if is_interactive:
        return True
    if ctype in _CONTAINER_TYPES and not name:
        return False
    return bool(name)


def _center_xy(element: dict[str, Any]) -> tuple[int, int]:
    rect = element.get("rect")
    if isinstance(rect, (list, tuple)) and len(rect) == 4:
        try:
            x0, y0, x1, y1 = (float(v) for v in rect)
            return int(round((x0 + x1) / 2.0)), int(round((y0 + y1) / 2.0))
        except (TypeError, ValueError):
            pass
    return 0, 0


def _state_or_val(element: dict[str, Any]) -> str:
    parts: list[str] = []
    if element.get("enabled") is False:
        parts.append("disabled")
    if element.get("checked") is True:
        parts.append("checked")
    elif element.get("selected") is True:
        parts.append("selected")
    if element.get("focused") is True:
        parts.append("focused")
    if _is_password_element(element):
        parts.append("val=[REDACTED]")
    else:
        raw_val = element.get("value")
        if raw_val not in (None, ""):
            parts.append(f"val={_clean(raw_val)}")
    return ",".join(parts)


def _stable_identity(element: dict[str, Any], fallback_idx: int) -> str:
    rid = element.get("runtime_id")
    if isinstance(rid, (list, tuple)) and rid:
        return "rid:" + ".".join(str(x) for x in rid)
    if rid not in (None, ""):
        return f"rid:{rid}"
    aid = element.get("automation_id")
    ctype = str(element.get("control_type") or "")
    name = _clean(element.get("name") or element.get("label") or "", 40)
    if aid:
        return f"aid:{ctype}:{aid}"
    if name:
        x, y = _center_xy(element)
        return f"geo:{ctype}:{name}:{x // 16}:{y // 16}"
    return f"idx:{ctype}:{fallback_idx}"


@dataclass(frozen=True)
class NormalizedUIANode:
    ref: str
    short_type: str
    name: str
    x: int
    y: int
    state: str
    focused: bool

    def to_line(self) -> str:
        base = f"{self.ref}|{self.short_type}|{self.name}|{self.x},{self.y}"
        return f"{base}|{self.state}" if self.state else base


@dataclass
class _LeaseUIAState:
    window_id: Any = None
    identity_to_ref: dict[tuple, str] = field(default_factory=dict)
    nodes: dict[str, NormalizedUIANode] = field(default_factory=dict)


class UIADeltaCache:
    """In-memory per-lease cache for compact UIA line DSL and incremental diff."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._leases: dict[str, _LeaseUIAState] = {}
        # Never alias an old display ref, even if a lease cache is cleared
        # and rebuilt after a denied cross-transport request.
        self._next_id = 1

    def clear_lease(self, lease: str) -> None:
        with self._lock:
            self._leases.pop(lease, None)

    def clear_leases(self, leases: list[str] | set[str] | tuple[str, ...]) -> None:
        with self._lock:
            for lease in leases:
                self._leases.pop(lease, None)

    def encode(
        self,
        lease: str,
        accessibility: dict[str, Any] | None,
        *,
        window_meta: dict[str, Any] | None = None,
        full_tree: bool = False,
    ) -> dict[str, Any]:
        """Encode accessibility state into compact line DSL or incremental diff."""
        acc = accessibility or {}
        win_info = acc.get("window") or window_meta or {}
        title = _clean(win_info.get("title") or "")
        proc = _clean(win_info.get("process") or "")
        win_id = win_info.get("hwnd") or win_info.get("window_id") or win_info.get("pid") or title
        raw_elements = acc.get("elements") or ()

        with self._lock:
            cache = self._leases.get(lease)
            is_first_or_switched = cache is None or cache.window_id != win_id
            if cache is None or is_first_or_switched:
                cache = _LeaseUIAState(window_id=win_id)
                self._leases[lease] = cache

            ordered_nodes: list[NormalizedUIANode] = []
            current_map: dict[str, NormalizedUIANode] = {}
            focus_ref = "-"
            # Runtime IDs and automation IDs can be duplicated by providers.
            # A unique ID stays stable across movement; ambiguous IDs are
            # assigned fresh refs each frame, since even geometry and order
            # cannot prove which duplicate is which after a provider change.
            visible = [(element, _stable_identity(element, idx))
                       for idx, element in enumerate(raw_elements)
                       if isinstance(element, dict) and _should_keep(element)]
            base_counts = Counter(base for _, base in visible)
            current_identities = {}
            for element, base in visible:
                ident = (base,)
                unique = base_counts[base] == 1
                ref = cache.identity_to_ref.get(ident) if unique else None
                if ref is None:
                    ref = f"e{self._next_id}"
                    self._next_id += 1
                if unique:
                    current_identities[ident] = ref
                name = _clean(element.get("name") or element.get("label") or element.get("automation_id") or "")
                x, y = _center_xy(element)
                state = _state_or_val(element)
                focused = bool(element.get("focused"))
                if focused and focus_ref == "-":
                    focus_ref = ref
                node = NormalizedUIANode(
                    ref=ref,
                    short_type=_short_type(element.get("control_type")),
                    name=name,
                    x=x,
                    y=y,
                    state=state,
                    focused=focused,
                )
                ordered_nodes.append(node)
                current_map[ref] = node

            # Track only the current frame, without reusing removed reference
            # numbers if an element later reappears. Memory stays O(visible).
            cache.identity_to_ref = current_identities
            header = f"WIN:{title}|{proc}|FOCUS:{focus_ref}"
            full_lines = [node.to_line() for node in ordered_nodes]

            if full_tree or is_first_or_switched:
                cache.nodes = current_map
                dsl = "\n".join([header, *full_lines]) if full_lines else f"{header}\n(empty)"
                return {
                    "mode": "full",
                    "dsl": dsl,
                    "node_count": len(ordered_nodes),
                    "unchanged": False,
                }

            prev_map = cache.nodes
            diff_lines: list[str] = []
            for node in ordered_nodes:
                old = prev_map.get(node.ref)
                if old is None:
                    diff_lines.append("+" + node.to_line())
                elif old != node:
                    diff_lines.append("~" + node.to_line())
            for ref in prev_map:
                if ref not in current_map:
                    diff_lines.append("-" + ref)

            cache.nodes = current_map

            if not diff_lines:
                return {
                    "mode": "delta",
                    "dsl": f"{header}\nUIA_DELTA: UNCHANGED (nodes={len(ordered_nodes)})",
                    "node_count": len(ordered_nodes),
                    "unchanged": True,
                }

            # Reverse-bloat guard: fall back to full line DSL if delta exceeds 70% of full line count.
            if full_lines and len(diff_lines) > 0.70 * len(full_lines):
                return {
                    "mode": "full",
                    "dsl": "\n".join([header, *full_lines]),
                    "node_count": len(ordered_nodes),
                    "unchanged": False,
                }

            return {
                "mode": "delta",
                "dsl": "\n".join([header, *diff_lines]),
                "node_count": len(ordered_nodes),
                "unchanged": False,
            }
