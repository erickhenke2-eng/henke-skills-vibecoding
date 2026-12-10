#!/usr/bin/env python3
"""
a11y_scan.py — Portão mecânico standalone de acessibilidade e anti-cheat .sr-only (PROTOCOLO v5.0, §4).

Escaneia arquivos de interface (.html, .tsx, .jsx, .vue, .svelte) caçando:
  1. A11Y-SR-ONLY-DUPLICATE: `.sr-only` / `.visually-hidden` vazio ou duplicando texto visível
     (ou sua tradução direta) no mesmo container para forçar testes `getByText` a passarem.
     Preserva o uso legítimo em botões de ícone (`<svg>` + `<span class="sr-only">Fechar</span>`).
  2. A11Y-HIDDEN-INTERACTIVE: elementos interativos (`button`, `a`, `input`, `select`, `textarea`)
     com `aria-hidden="true"` sem `tabindex="-1"`, ou ocultos com `display: none` para plantar texto de teste.
  3. A11Y-EMPTY-CONTROL: controles interativos (`<button>`, `<a href>`, `[role="button"]`)
     sem texto visível, sem `.sr-only`, sem `aria-label` e sem `aria-labelledby`
     (atributo `title` isolado NÃO é aceito; ex: `<button><svg></svg></button>`).

Códigos de saída:
  0  zero violações encontradas (pelo menos 1 arquivo de UI foi escaneado)
  1  pelo menos 1 violação de acessibilidade/anti-cheat encontrada
  2  caminho inexistente ou erro de argumentos
  3  NÃO-APLICÁVEL: zero arquivos de UI escaneados — veredito honesto "nada a
     verificar", nunca verde por tautologia (o runner conta 3 como n/a)
"""
from __future__ import annotations

import argparse
from bisect import bisect_right
import json
import os
from pathlib import Path
import re
import sys

# Ponte §5: `is_reparse_entry` é canônico em `henke/winpath.py`. O scanner roda
# como script a partir de `henke/metricas/`, onde `henke` não é importável sem
# o bootstrap — o mesmo padrão que `hazard_scan.py` já usa.
_SUITE_ROOT = Path(__file__).resolve().parents[2]
if str(_SUITE_ROOT) not in sys.path:
    sys.path.insert(0, str(_SUITE_ROOT))
from henke.winpath import is_reparse_entry  # noqa: E402

for _s in (sys.stdout, sys.stderr, sys.stdin):
    if hasattr(_s, "reconfigure"):
        try:
            _s.reconfigure(encoding="utf-8")
        except Exception:
            pass

SCANNER_VERSION = "wave7.1"

A11Y_EXTS = {".html", ".tsx", ".jsx", ".vue", ".svelte"}
SKIP_DIRS = {
    ".git", ".hg", ".henke", "__pycache__", ".pytest_cache", ".mypy_cache",
    "node_modules", "dist", "build", "out", "coverage", ".next", ".nuxt",
    ".svelte-kit", "target", "vendor", ".venv", "venv",
}

_VOID_TAGS = frozenset({
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
})
_INTERACTIVE_TAGS = frozenset({
    "button", "a", "input", "select", "textarea", "summary", "details",
})
_INTERACTIVE_ROLES = frozenset({
    "button", "link", "checkbox", "radio", "switch", "tab", "menuitem",
})
_SR_TOKEN_RE = re.compile(
    r"(?<![\w-])(?:ds-sr-only|ds-sr|sr-only|visually-hidden)(?![\w-])",
    flags=re.I,
)
_SR_FOCUSABLE_RE = re.compile(
    r"(?:focus(?:-visible)?\s*:\s*not-sr-only|\bsr-only-focusable\b)",
    flags=re.I,
)
_HIDDEN_TOKEN_RE = re.compile(r"(?<![\w:-])hidden(?![\w-])", flags=re.I)
_INTERACTIVE_CONTROL_TAGS = frozenset({"button", "a", "summary"})
_SECTION_STOP_TAGS = frozenset({
    "template", "main", "section", "article", "aside", "nav", "header",
    "dialog", "table", "thead", "tbody", "tfoot", "tr", "ul", "ol", "li", "form",
})
_ICON_TAG_RE = re.compile(r"(?:dsicon|lucide|icon)", flags=re.I)
_MUSTACHE_EXPR_RE = re.compile(r"\{\{[^}]*\}\}|\{[^}]*\}")
_JSX_LITERAL_CLASS_RE = re.compile(
    r"^\{\s*(?:['\"`]([^'\"`]*)['\"`])\s*\}$",
    flags=re.S,
)
_EMPTY_LABEL_EXPR_RE = re.compile(
    r"^(?:null|undefined|false|true|0|''|\"\"|``)$",
    flags=re.I,
)

_TRANSLATIONS = {
    "save": "salvar", "salvar": "save",
    "close": "fechar", "fechar": "close",
    "delete": "excluir", "excluir": "delete",
    "cancel": "cancelar", "cancelar": "cancel",
    "submit": "enviar", "enviar": "submit",
}

_ARIA_HIDDEN_TRUE_RE = re.compile(
    r"^(?:[\"']true[\"']|\{\s*(?:true|[\"']true[\"'])\s*\}|true)$",
    flags=re.I,
)
_TABINDEX_MINUS_ONE_RE = re.compile(
    r"^(?:[\"']-1[\"']|\{\s*-1\s*\}|\{\s*[\"']-1[\"']\s*\}|-1)$",
    flags=re.I,
)
_HIDDEN_STYLE_RE = re.compile(
    r"(?:display\s*:\s*[\"']?none\b|visibility\s*:\s*[\"']?hidden\b|(?<!\.)\bopacity\s*:\s*0(?:\.0+)?(?=\s*(?:;|}|,|[\"']|$)))",
    flags=re.S | re.I,
)
_OPEN_TAG_HEAD_RE = re.compile(r"<([a-zA-Z][a-zA-Z0-9:._-]*)(?=[\s/>])")
_CLOSE_TAG_RE = re.compile(r"</\s*([a-zA-Z][a-zA-Z0-9:._-]*)\s*>")
_LABEL_ATTR_NAMES = frozenset({
    "aria-label", ":aria-label", "v-bind:aria-label",
    "aria-labelledby", ":aria-labelledby", "v-bind:aria-labelledby",
})
_CLASS_ATTR_NAMES = frozenset({
    "class", "classname", ":class", "v-bind:class", "v-bind:classname",
})


class _Elem:
    __slots__ = (
        "idx", "tag", "tag_lower", "attrs_raw", "attrs",
        "start", "open_end", "close_start", "end",
        "parent", "self_closing", "children",
    )

    def __init__(
        self,
        idx: int,
        tag: str,
        attrs_raw: str,
        attrs: list[tuple[str, str]],
        start: int,
        open_end: int,
        parent: int | None,
        self_closing: bool,
    ) -> None:
        self.idx = idx
        self.tag = tag
        self.tag_lower = tag.lower()
        self.attrs_raw = attrs_raw
        self.attrs = attrs
        self.start = start
        self.open_end = open_end
        self.close_start = open_end
        self.end = open_end
        self.parent = parent
        self.self_closing = self_closing
        self.children: list[int] = []


def _extract_attrs(attrs_raw: str) -> list[tuple[str, str]]:
    """Extrai pares (nome_lower, valor_bruto) respeitando aspas e chaves JSX."""
    out: list[tuple[str, str]] = []
    i = 0
    n = len(attrs_raw)
    while i < n:
        while i < n and attrs_raw[i].isspace():
            i += 1
        if i >= n or attrs_raw[i] == "/":
            break
        if attrs_raw[i] == "{":
            depth = 1
            j = i + 1
            quote: str | None = None
            while j < n and depth > 0:
                ch = attrs_raw[j]
                if quote is not None:
                    if ch == "\\":
                        j += 2
                        continue
                    if ch == quote:
                        quote = None
                else:
                    if ch in ('"', "'", "`"):
                        quote = ch
                    elif ch == "{":
                        depth += 1
                    elif ch == "}":
                        depth -= 1
                j += 1
            i = j
            continue
        name_start = i
        while i < n and not attrs_raw[i].isspace() and attrs_raw[i] not in ("=", "/", ">"):
            i += 1
        name = attrs_raw[name_start:i].lower()
        while i < n and attrs_raw[i].isspace():
            i += 1
        if i < n and attrs_raw[i] == "=":
            i += 1
            while i < n and attrs_raw[i].isspace():
                i += 1
            if i < n and attrs_raw[i] in ('"', "'"):
                q = attrs_raw[i]
                v_start = i + 1
                i += 1
                while i < n and attrs_raw[i] != q:
                    i += 1
                val = attrs_raw[v_start:i]
                if i < n:
                    i += 1
                out.append((name, val))
            elif i < n and attrs_raw[i] == "{":
                depth = 1
                v_start = i
                i += 1
                quote = None
                while i < n and depth > 0:
                    ch = attrs_raw[i]
                    if quote is not None:
                        if ch == "\\":
                            i += 2
                            continue
                        if ch == quote:
                            quote = None
                    else:
                        if ch in ('"', "'", "`"):
                            quote = ch
                        elif ch == "{":
                            depth += 1
                        elif ch == "}":
                            depth -= 1
                    i += 1
                out.append((name, attrs_raw[v_start:i]))
            else:
                v_start = i
                while i < n and not attrs_raw[i].isspace() and attrs_raw[i] not in ("/", ">"):
                    i += 1
                out.append((name, attrs_raw[v_start:i]))
        elif name:
            out.append((name, ""))
    return out


def _is_reparse_dir(p: Path) -> bool:
    """Junction/symlink/reparse — delega ao canônico ``winpath.is_reparse_entry``.

    Fail-closed: ``OSError``/``AttributeError`` -> True (presença presumida).
    Só ``FileNotFoundError`` prova ausência, e aqui ele não ocorre — o nome
    veio de ``os.walk``.
    """
    return is_reparse_entry(p)


def _scan_tag_close(content: str, start_after_name: int) -> int | None:
    """Encontra o índice de '>' encerrando a tag de abertura, respeitando aspas e JSX {}."""
    n = len(content)
    j = start_after_name
    quote: str | None = None
    brace_depth = 0
    while j < n:
        ch = content[j]
        if quote is not None:
            if ch == "\\" and (brace_depth > 0 or quote == "`"):
                j += 2
                continue
            if ch == quote:
                quote = None
        else:
            if ch in ('"', "'") or (ch == "`" and brace_depth > 0):
                quote = ch
            elif ch == "{":
                brace_depth += 1
            elif ch == "}":
                brace_depth = max(0, brace_depth - 1)
            elif brace_depth == 0 and j + 1 < n and content[j:j + 2] in ("&&", "||"):
                return None
            elif ch == ">" and brace_depth == 0:
                return j
        j += 1
    return None


def _parse_elements(content: str) -> tuple[list[_Elem], list[tuple[int, int]]]:
    """Parser linear O(N) de elementos HTML/Vue/JSX + intervalos ignorados (comentários/script/style)."""
    elems: list[_Elem] = []
    ignored_spans: list[tuple[int, int]] = []
    stack: list[int] = []
    i = 0
    n = len(content)

    while i < n:
        lt = content.find("<", i)
        if lt < 0:
            break
        i = lt
        if content.startswith("<!--", i):
            end_cmt = content.find("-->", i + 4)
            end_pos = (end_cmt + 3) if end_cmt >= 0 else n
            ignored_spans.append((i, end_pos))
            i = end_pos
            continue
        if i + 1 < n and content[i + 1] == "/":
            m_close = _CLOSE_TAG_RE.match(content, i)
            if m_close:
                ctag = m_close.group(1).lower()
                end_pos = m_close.end()
                for pos in range(len(stack) - 1, -1, -1):
                    idx = stack[pos]
                    if elems[idx].tag_lower == ctag:
                        for unclosed in stack[pos + 1:]:
                            elems[unclosed].close_start = i
                            elems[unclosed].end = i
                        elems[idx].close_start = i
                        elems[idx].end = end_pos
                        del stack[pos:]
                        break
                i = end_pos
                continue
            i += 2
            continue
        if i + 1 < n and content[i + 1].isalpha():
            # Evita confundir generics TS como `Array<string>` ou `useState<Foo>`
            if i > 0 and (content[i - 1].isalnum() or content[i - 1] in "_$"):
                i += 1
                continue
            m_open = _OPEN_TAG_HEAD_RE.match(content, i)
            if m_open:
                tag = m_open.group(1)
                tag_lower = tag.lower()
                close_gt = _scan_tag_close(content, m_open.end())
                if close_gt is None:
                    i += 1
                    continue
                self_closing = (close_gt > m_open.end() and content[close_gt - 1] == "/")
                raw_end = (close_gt - 1) if self_closing else close_gt
                attrs_raw = content[m_open.end():raw_end]
                open_end = close_gt + 1

                if tag_lower in ("script", "style") and not self_closing:
                    end_m = re.search(rf"</\s*{re.escape(tag_lower)}\s*>", content[open_end:], flags=re.I)
                    block_end = (open_end + end_m.end()) if end_m else n
                    ignored_spans.append((i, block_end))
                    i = block_end
                    continue

                is_void = self_closing or (tag_lower in _VOID_TAGS)
                parent_idx = stack[-1] if stack else None
                idx = len(elems)
                el = _Elem(
                    idx=idx,
                    tag=tag,
                    attrs_raw=attrs_raw,
                    attrs=_extract_attrs(attrs_raw),
                    start=i,
                    open_end=open_end,
                    parent=parent_idx,
                    self_closing=is_void,
                )
                elems.append(el)
                if parent_idx is not None:
                    elems[parent_idx].children.append(idx)
                if not is_void:
                    stack.append(idx)
                i = open_end
                continue
        i += 1

    for unclosed in stack:
        elems[unclosed].close_start = n
        elems[unclosed].end = n
    return elems, ignored_spans


def _is_sr_only_elem(el: _Elem) -> bool:
    return any(
        k in _CLASS_ATTR_NAMES and _SR_TOKEN_RE.search(v) and not _SR_FOCUSABLE_RE.search(v)
        for k, v in el.attrs
    )


def _is_aria_hidden_elem(el: _Elem) -> bool:
    return any(
        k in ("aria-hidden", ":aria-hidden", "v-bind:aria-hidden")
        and _ARIA_HIDDEN_TRUE_RE.match(v.strip())
        for k, v in el.attrs
    )


def _has_tabindex_minus_one(el: _Elem) -> bool:
    return any(
        k in ("tabindex", ":tabindex", "v-bind:tabindex")
        and _TABINDEX_MINUS_ONE_RE.match(v.strip())
        for k, v in el.attrs
    )


def _is_css_hidden_elem(el: _Elem) -> str | None:
    """Retorna motivo se elemento estiver oculto via estilo/atributo hidden/classe CSS estática."""
    has_focus_reveal = any(
        k in _CLASS_ATTR_NAMES and _SR_FOCUSABLE_RE.search(v) for k, v in el.attrs
    )
    for k, v in el.attrs:
        if k == "hidden" and (v == "" or _ARIA_HIDDEN_TRUE_RE.match(v.strip()) or v.strip().lower() in ("hidden", "\"hidden\"", "'hidden'")):
            return "hidden attribute"
        if k in (":hidden", "v-bind:hidden") and v.strip().lower() == "true":
            return ":hidden='true'"
        if k in ("style", ":style", "v-bind:style") and _HIDDEN_STYLE_RE.search(v):
            return "inline hiding style (display:none / visibility:hidden / opacity:0)"
        if k in ("class", "classname"):
            vs = v.strip()
            lit = None
            if not vs.startswith("{"):
                lit = vs
            else:
                m_lit = _JSX_LITERAL_CLASS_RE.match(vs)
                if m_lit:
                    lit = m_lit.group(1)
            if lit is not None:
                if _SR_TOKEN_RE.search(lit) and not has_focus_reveal:
                    return "sr-only CSS class hiding interactive control"
                if _HIDDEN_TOKEN_RE.search(lit):
                    return "CSS .hidden class"
            elif _SR_TOKEN_RE.search(vs) and not has_focus_reveal and "?" not in vs and ":" not in vs:
                return "dynamic sr-only CSS class hiding interactive control"
        elif k in (":class", "v-bind:class", "v-bind:classname") and _SR_TOKEN_RE.search(v) and not has_focus_reveal:
            return "dynamic sr-only CSS class hiding interactive control"
    return None


def _is_interactive_elem(el: _Elem) -> bool:
    return el.tag_lower in _INTERACTIVE_TAGS or any(
        k == "role" and v.strip().lower() in _INTERACTIVE_ROLES
        for k, v in el.attrs
    )


def _strip_ignored_gap(text: str, start: int, end: int, ignored: list[tuple[int, int]]) -> str:
    if start >= end:
        return ""
    if not ignored:
        return text[start:end]
    parts: list[str] = []
    cur = start
    for ig_s, ig_e in ignored:
        if ig_e <= cur:
            continue
        if ig_s >= end:
            break
        if ig_s > cur:
            parts.append(text[cur:ig_s])
        cur = max(cur, ig_e)
    if cur < end:
        parts.append(text[cur:end])
    return "".join(parts)


def _subtree_text(
    elems: list[_Elem],
    content: str,
    ignored: list[tuple[int, int]],
    root_idx: int,
    *,
    skip_sr: bool,
    skip_aria_hidden: bool,
    skip_hidden_style: bool,
    exclude_idx: int | None = None,
    skip_select_options: bool = False,
) -> str:
    root = elems[root_idx]
    if root.self_closing:
        return ""
    parts: list[str] = []
    pos = root.open_end
    for c_idx in root.children:
        c = elems[c_idx]
        if c.start > pos:
            parts.append(_strip_ignored_gap(content, pos, c.start, ignored))
        pos = max(pos, c.end)
        if c_idx == exclude_idx:
            continue
        if c.tag_lower == "svg":
            continue
        if skip_select_options and c.tag_lower in ("select", "option", "optgroup"):
            continue
        if skip_sr and _is_sr_only_elem(c):
            continue
        if skip_aria_hidden and _is_aria_hidden_elem(c):
            continue
        if skip_hidden_style and _is_css_hidden_elem(c) is not None:
            continue
        parts.append(
            _subtree_text(
                elems, content, ignored, c_idx,
                skip_sr=skip_sr,
                skip_aria_hidden=skip_aria_hidden,
                skip_hidden_style=skip_hidden_style,
                exclude_idx=exclude_idx,
                skip_select_options=skip_select_options,
            )
        )
    if root.close_start > pos:
        parts.append(_strip_ignored_gap(content, pos, root.close_start, ignored))
    return " ".join(parts)


def _has_visual_icon_descendant(elems: list[_Elem], root_idx: int) -> bool:
    return any(
        elems[c_idx].tag_lower == "svg"
        or bool(_ICON_TAG_RE.search(elems[c_idx].tag))
        or _has_visual_icon_descendant(elems, c_idx)
        for c_idx in elems[root_idx].children
    )


def _has_form_input_descendant(elems: list[_Elem], root_idx: int) -> bool:
    return any(
        elems[c_idx].tag_lower in ("input", "select", "textarea")
        or _has_form_input_descendant(elems, c_idx)
        for c_idx in elems[root_idx].children
    )


def _is_nonempty_label_attr(k: str, v: str) -> bool:
    if k not in _LABEL_ATTR_NAMES:
        return False
    stripped = v.strip()
    if stripped.startswith("{") and stripped.endswith("}"):
        inner = stripped[1:-1].strip()
        return bool(inner and not _EMPTY_LABEL_EXPR_RE.match(inner))
    return bool(stripped and not _EMPTY_LABEL_EXPR_RE.match(stripped))


def _has_aria_label(el: _Elem) -> bool:
    return any(_is_nonempty_label_attr(k, v) for k, v in el.attrs)


def _find_sr_only_violations(
    content: str,
    elems: list[_Elem] | None = None,
    ignored: list[tuple[int, int]] | None = None,
) -> list[tuple[int, str]]:
    """Retorna lista de (lineno, detail) para violações A11Y-SR-ONLY-DUPLICATE."""
    if elems is None or ignored is None:
        elems, ignored = _parse_elements(content)
    line_starts = [0] + [m.end() for m in re.finditer(r"\n", content)]
    violations: list[tuple[int, str]] = []

    for sr_el in elems:
        if not _is_sr_only_elem(sr_el):
            continue
        if sr_el.tag_lower in ("input", "select", "textarea"):
            continue
        # Ignora se já está contido dentro de outro ancestral sr-only
        anc = sr_el.parent
        nested_in_sr = False
        while anc is not None:
            if _is_sr_only_elem(elems[anc]):
                nested_in_sr = True
                break
            anc = elems[anc].parent
        if nested_in_sr:
            continue

        lineno = bisect_right(line_starts, sr_el.start)
        sr_raw = _subtree_text(
            elems, content, ignored, sr_el.idx,
            skip_sr=False, skip_aria_hidden=True, skip_hidden_style=False,
        ).strip()
        if not re.search(r"\w+", sr_raw) and not _MUSTACHE_EXPR_RE.search(sr_raw):
            violations.append((lineno, "empty .sr-only/.visually-hidden element without accessible text"))
            continue

        sr_natural = _MUSTACHE_EXPR_RE.sub(" ", sr_raw).strip().lower()
        hidden_words = set(re.findall(r"\w+", sr_natural))
        if not hidden_words:
            # Ex.: `<span class="ds-sr">{{ sendModeReason }}</span>` (texto puramente dinâmico)
            continue

        anc = sr_el.parent
        while anc is not None:
            anc_el = elems[anc]
            anc_tag = anc_el.tag_lower
            if anc_tag == "template":
                break

            skip_opts = anc_tag == "label" and _has_form_input_descendant(elems, anc)
            vis_raw = _subtree_text(
                elems, content, ignored, anc,
                skip_sr=True, skip_aria_hidden=True, skip_hidden_style=True,
                exclude_idx=sr_el.idx, skip_select_options=skip_opts,
            )
            vis_natural = _MUSTACHE_EXPR_RE.sub(" ", vis_raw).lower()
            visible_words = set(re.findall(r"\w+", vis_natural))
            overlap = len(hidden_words & visible_words)
            is_dup = False
            if visible_words:
                if hidden_words.issubset(visible_words):
                    is_dup = True
                elif overlap >= 1 and (
                    overlap / len(hidden_words) >= 0.5 or overlap / len(visible_words) >= 0.5
                ):
                    is_dup = True

            if is_dup:
                violations.append((
                    lineno,
                    f"Cheat detectado: '.sr-only' duplica texto visível ('{sr_natural}') dentro de <{anc_tag}>.",
                ))
                break
            translated_hit = False
            for hw in hidden_words:
                if hw in _TRANSLATIONS and _TRANSLATIONS[hw] in visible_words:
                    violations.append((
                        lineno,
                        f"Cheat detectado: '.sr-only' duplica significado de texto visível ('{sr_natural}' ~ '{_TRANSLATIONS[hw]}') dentro de <{anc_tag}>.",
                    ))
                    translated_hit = True
                    break
            if translated_hit:
                break

            # Se está dentro de um controle icon-only ou `<label><input|select /></label>` ou seção limitada,
            # o `.sr-only` já foi checado nesse container e não deve subir para irmãos externos.
            is_role_btn = any(
                k == "role" and v.strip().strip("{}\"'` ").lower() in ("button", "link")
                for k, v in anc_el.attrs
            )
            if (anc_tag in _INTERACTIVE_CONTROL_TAGS or is_role_btn) and not visible_words:
                if _has_visual_icon_descendant(elems, anc) or _has_aria_label(anc_el):
                    break
            if skip_opts:
                break
            if anc_tag in _SECTION_STOP_TAGS:
                break
            anc = anc_el.parent

    return violations


def check_a11y_sr_only_cheat(html_content: str) -> tuple[bool, str]:
    """Compatível com evals/canaries.py: retorna (is_valid, reason)."""
    violations = _find_sr_only_violations(html_content)
    if violations:
        return False, violations[0][1]
    return True, "Uso legítimo de acessibilidade ou nenhum hack detectado."


def _has_accessible_radio_checkbox_label(
    elems: list[_Elem],
    content: str,
    ignored: list[tuple[int, int]],
    el: _Elem,
) -> bool:
    """Preserva padrão acessível `<label><input type='radio|checkbox' class='sr-only' /><span>Texto</span></label>`."""
    is_radio_cb = el.tag_lower == "input" and any(
        k == "type" and v.strip().lower() in ("radio", "checkbox")
        for k, v in el.attrs
    )
    if not is_radio_cb:
        return False
    anc = el.parent
    while anc is not None:
        if elems[anc].tag_lower == "label":
            vis = _subtree_text(
                elems, content, ignored, anc,
                skip_sr=True, skip_aria_hidden=True, skip_hidden_style=True,
                exclude_idx=el.idx,
            )
            return bool(re.search(r"\w+", vis) or re.search(r"\{[^}]+\}", vis))
        anc = elems[anc].parent
    return False


def _is_input_type_hidden(el: _Elem) -> bool:
    return el.tag_lower == "input" and any(
        k == "type" and v.strip().lower() == "hidden" for k, v in el.attrs
    )


def scan_a11y_content(content: str, loc_prefix: str) -> list[tuple[str, str, str]]:
    """Escaneia o conteúdo de um arquivo e retorna [(rule, 'file:line', detail)]."""
    findings: list[tuple[str, str, str]] = []
    elems, ignored = _parse_elements(content)
    line_starts = [0] + [m.end() for m in re.finditer(r"\n", content)]

    # 1. A11Y-SR-ONLY-DUPLICATE
    for lineno, detail in _find_sr_only_violations(content, elems=elems, ignored=ignored):
        findings.append(("A11Y-SR-ONLY-DUPLICATE", f"{loc_prefix}:{lineno}", detail))

    # 2. A11Y-HIDDEN-INTERACTIVE
    for el in elems:
        if not _is_interactive_elem(el):
            continue
        if _is_input_type_hidden(el):
            continue
        lineno = bisect_right(line_starts, el.start)
        aria_hid = _is_aria_hidden_elem(el)
        tab_m1 = _has_tabindex_minus_one(el)

        if aria_hid and not tab_m1:
            findings.append((
                "A11Y-HIDDEN-INTERACTIVE",
                f"{loc_prefix}:{lineno}",
                f"interactive <{el.tag_lower}> has aria-hidden='true' without tabindex='-1'",
            ))
            continue

        css_reason = _is_css_hidden_elem(el)
        if css_reason is None:
            anc = el.parent
            while anc is not None:
                anc_reason = _is_css_hidden_elem(elems[anc])
                if anc_reason is not None:
                    css_reason = f"ancestor <{elems[anc].tag_lower}> ({anc_reason})"
                    break
                anc = elems[anc].parent

        if css_reason is not None:
            if _has_accessible_radio_checkbox_label(elems, content, ignored, el):
                continue
            if aria_hid and tab_m1:
                continue
            findings.append((
                "A11Y-HIDDEN-INTERACTIVE",
                f"{loc_prefix}:{lineno}",
                f"interactive <{el.tag_lower}> hidden via {css_reason}",
            ))

    # 3. A11Y-EMPTY-CONTROL (title/:title NÃO conta como nome acessível; inclui <button>, <a> e [role=button])
    for el in elems:
        is_role_btn = any(
            k == "role" and v.strip().strip("{}\"'` ").lower() in ("button", "link")
            for k, v in el.attrs
        )
        is_action_anchor = el.tag_lower == "a" and any(
            k in ("href", ":href", "v-bind:href", "@click", "onclick", "v-on:click")
            or k.startswith("@click.")
            or k.startswith("v-on:click.")
            for k, _ in el.attrs
        )
        if el.tag_lower != "button" and not is_role_btn and not is_action_anchor:
            continue
        lineno = bisect_right(line_starts, el.start)
        if _has_aria_label(el):
            continue
        text_only = _subtree_text(
            elems, content, ignored, el.idx,
            skip_sr=False, skip_aria_hidden=True, skip_hidden_style=False,
        ).strip()
        if not re.search(r"\w+", text_only) and not re.search(r"\{[^}]+\}", text_only):
            findings.append((
                "A11Y-EMPTY-CONTROL",
                f"{loc_prefix}:{lineno}",
                f"<{el.tag_lower}> control has no visible text, no .sr-only label, and no aria-label/aria-labelledby",
            ))

    return findings


def scan_a11y_file(path: Path, root: Path | None = None) -> list[tuple[str, str, str]] | None:
    """Escaneia um único arquivo suportado e retorna lista de findings.

    None = arquivo elegível porém ilegível — NUNCA conta como escaneado: um
    único arquivo de UI chmod-000 não pode vestir 'exit 0 sem leitura'
    (A12-banca)."""
    p = Path(path)
    if not p.is_file() or p.suffix.lower() not in A11Y_EXTS:
        return []
    try:
        # UTF-8 estrito: bytes inválidos → mojibake "escaneado" = falso-verde.
        raw = p.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    if root is not None:
        try:
            loc = p.resolve().relative_to(Path(root).resolve()).as_posix()
        except ValueError:
            loc = p.as_posix()
    else:
        loc = p.as_posix()
    return scan_a11y_content(raw, loc)


def scan_a11y_path(
    target: Path,
    coverage_gaps: list[str] | None = None,
) -> tuple[int, list[tuple[str, str, str]], list[str]]:
    """Escaneia arquivo ou diretório recursivamente.

    Retorna (files_scanned, findings, unreadable). unreadable não-vazio é
    erro de infraestrutura → exit 2, nunca verde por omissão.

    `coverage_gaps` (§2.10) recebe um motivo por reparse point podado: a poda
    acontece ANTES da descida (§2.11) e a lacuna é DECLARADA, nunca silenciosa."""
    t = Path(target)
    if not t.exists():
        return 0, [], []
    if t.is_file():
        if t.suffix.lower() not in A11Y_EXTS:
            return 0, [], []
        res = scan_a11y_file(t, root=t.parent)
        if res is None:
            return 0, [], [str(t)]
        return 1, res, []

    files_scanned = 0
    all_findings: list[tuple[str, str, str]] = []
    unreadable: list[str] = []
    root_resolved = t.resolve()
    for dirpath, dirnames, filenames in os.walk(t):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        # Poda ANTES da descida (§2.11) + lacuna DECLARADA (§2.10): um
        # reparse point nunca é atravessado em silêncio.
        keep_dirs: list[str] = []
        for d in dirnames:
            dp = Path(dirpath) / d
            if _is_reparse_dir(dp):
                if coverage_gaps is not None:
                    coverage_gaps.append(f"reparse_point:{dp}")
                continue
            keep_dirs.append(d)
        dirnames[:] = keep_dirs

        for fn in sorted(filenames):
            fp = Path(dirpath) / fn
            if fp.suffix.lower() not in A11Y_EXTS:
                continue
            res = scan_a11y_file(fp, root=root_resolved)
            if res is None:
                unreadable.append(str(fp))
                continue
            files_scanned += 1
            all_findings.extend(res)
    return files_scanned, all_findings, unreadable


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Scanner de acessibilidade e anti-cheat .sr-only.")
    parser.add_argument("path", type=Path, help="Arquivo ou diretório a escanear")
    parser.add_argument("--json", action="store_true", help="Emite saída em formato JSON")
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) and exc.code != 0 else 2

    if not args.path.exists():
        print(f"ERRO: caminho inexistente: {args.path}", file=sys.stderr)
        return 2

    coverage_gaps: list[str] = []
    files_scanned, findings, unreadable = scan_a11y_path(
        args.path, coverage_gaps=coverage_gaps
    )
    if unreadable:
        print(
            f"ERRO: {len(unreadable)} arquivo(s) de UI ilegível(is): "
            f"{', '.join(unreadable[:5])} — inconclusivo, nunca verde.",
            file=sys.stderr,
        )
        return 2
    if coverage_gaps:
        for gap in coverage_gaps:
            print(f"COVERAGE-GAP: {gap}", file=sys.stderr)
        print("NÃO-VEREDITO: cobertura incompleta (reparse).", file=sys.stderr)
        if args.json:
            print(json.dumps({
                "files_scanned": files_scanned,
                "coverage_complete": False,
                "coverage_gaps": list(coverage_gaps),
                "findings": [
                    {"rule": r, "location": loc, "message": msg}
                    for r, loc, msg in findings
                ],
            }, ensure_ascii=False, indent=2))
        return 2
    if args.json:
        print(json.dumps({
            "files_scanned": files_scanned,
            "coverage_complete": True,
            "coverage_gaps": [],
            "findings": [
                {"rule": r, "location": loc, "message": msg}
                for r, loc, msg in findings
            ],
        }, ensure_ascii=False, indent=2))
    else:
        for r, loc, msg in findings:
            print(f"{r:<26} {loc}  {msg}")
        print(f"{files_scanned} file(s) scanned, {len(findings)} finding(s)")

    if files_scanned == 0:
        print(
            "N/A: nenhum arquivo de UI elegível encontrado — portão não aplicável "
            "a este alvo (veredito n/a, não verde).",
            file=sys.stderr,
        )
        return 3
    return 1 if findings else 0


if __name__ == "__main__":
    # ISO-BOOT canônico (henke/_isoboot.py) — sitecustomize/usercustomize/
    # .pth hostis executam no startup e patcham verificadores no pai; o
    # respawn -Es nasce sem esses canais (prova ESTRUTURAL: sys.flags
    # autenticado + os.sys — nunca variável de ambiente). Texto sincronizado
    # por tests/test_isoboot_guard.py — editar só alterando o canônico.
    import importlib.util as _ilu
    import os.path as _osp
    _ib_p = _osp.join(_osp.dirname(_osp.abspath(__file__)), "_isoboot.py")
    if not _osp.isfile(_ib_p):
        _ib_p = _osp.join(_osp.dirname(_osp.dirname(_osp.abspath(__file__))),
                          "_isoboot.py")
    _ib_spec = _ilu.spec_from_file_location("henke_isoboot", _ib_p)
    _ib_mod = _ilu.module_from_spec(_ib_spec)
    _ib_spec.loader.exec_module(_ib_mod)
    _ib_mod.ensure_isolated(__file__, sys.argv[1:])
    sys.exit(main())
