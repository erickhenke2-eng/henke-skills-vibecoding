#!/usr/bin/env python3
"""
ui_craft_scan.py — Portão mecânico de craft de UI/motion (Wave 9).

Escaneia .css, .scss, .vue, .svelte, .tsx, .jsx e .html caçando cinco
anti-padrões determinísticos de motion/desktop:
  1. UI-TRANSITION-ALL — transition: all / transition-property: all / classe transition-all.
  2. UI-EASE-IN-ENTER — ease-in usado fora de contexto explícito de saída; ease-out e cubic-bezier são permitidos.
  3. UI-SCALE-ZERO — scale(0)/scale-0 em motion, exceto em saída explícita.
  4. UI-LAYOUT-PROP-ANIM — width/height/top/left/right/bottom animados em transition ou @keyframes.
  5. UI-KEYFRAMES-NO-REDUCED-MOTION — @keyframes sem @media (prefers-reduced-motion: reduce).

Supressão local e justificada:
  /* ui-craft-ok: UI-TRANSITION-ALL — motivo real com >=8 caracteres */
  // hazard-ok: UI-SCALE-ZERO — motivo real com >=8 caracteres

Códigos de saída:
  0  zero violações encontradas (pelo menos 1 arquivo de UI foi escaneado)
  1  pelo menos 1 violação encontrada
  2  caminho/entrada/infra inválida ou arquivo elegível ilegível
  3  NÃO-APLICÁVEL: zero arquivos de UI escaneados — nunca verde por tautologia
"""
from __future__ import annotations

SCANNER_VERSION = "wave9"

import argparse
from collections.abc import Iterator
import fnmatch
import json
import os
os.environ.setdefault("NoDefaultCurrentDirectoryInExePath", "1")
from pathlib import Path
import re
import subprocess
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

UI_EXTS = {".css", ".scss", ".vue", ".svelte", ".tsx", ".jsx", ".html"}
SKIP_DIRS = {
    ".git", ".hg", ".henke", "__pycache__", ".pytest_cache", ".mypy_cache",
    ".ruff_cache", "node_modules", "dist", "build", "out", "coverage",
    ".next", ".nuxt", ".svelte-kit", ".turbo", "target", "vendor",
    ".venv", "venv", "release",
}

_LAYOUT_PROPS = {"width", "height", "top", "left", "right", "bottom"}
_LAYOUT_PROP_RE = "|".join(sorted(_LAYOUT_PROPS))
_QUOTED_LITERAL = r'''(?:'(?:\\[\s\S]|[^'\\])*'|"(?:\\[\s\S]|[^"\\])*")'''
_CSS_COPY_TOKEN_RE = re.compile(
    rf"(?<![\w:-])style\s*=\s*(?P<inline>{_QUOTED_LITERAL})"
    rf"|(?<![\w-])content\s*:(?P<copy>(?:\s*{_QUOTED_LITERAL})+)"
    rf"|(?P<template>`(?:\\[\s\S]|[^`\\])*`)|{_QUOTED_LITERAL}",
    re.I,
)
_MARKUP_TAG_TAIL = rf'''(?:{_QUOTED_LITERAL}|[^'"<>])*>'''
_MARKUP_TOKEN_RE = re.compile(
    rf"<style(?=[\s/>]){_MARKUP_TAG_TAIL}(?P<style>[\s\S]*?)(?:</style\s*>|\Z)"
    rf"|<(?P<raw>script|textarea|title)(?=[\s/>]){_MARKUP_TAG_TAIL}[\s\S]*?(?:</(?P=raw)\s*>|\Z)"
    rf"|(?P<tag></?[a-z][\w:.-]*(?=[\s/>]){_MARKUP_TAG_TAIL})", re.I,
)
_MARKUP_ATTR_RE = re.compile(rf"""([\w:-]+)\s*=\s*({_QUOTED_LITERAL}|[^\s'"`=<>]+)""")
_TRANSITION_DECL_RE = re.compile(
    r"(?i)(?<![\w-])((?:-webkit-)?transition(?:-property|Property)?)\s*:\s*"
    r"('(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"|`(?:\\.|[^`\\])*`|[^;}{]+)")
_TRANSITION_LAYOUT_PROP_RE = re.compile(r"(?i)(?<![\w-])(" + _LAYOUT_PROP_RE + r")(?![\w-])")
_TRANSITION_ALL_CLASS_RE = re.compile(r"(?<![\w-])transition-all(?![\w-])")
_CLASS_ATTR_RE = re.compile(
    r"(?is)(?<![\w:-])(?::?class|className)\s*=\s*(?:\{\s*)?(['\"`])(.*?)\1")
_EASE_IN_RE = re.compile(r"(?<![\w-])ease-in(?!-out\b)(?![\w-])", re.I)
_EASE_IN_DECL_RE = re.compile(
    r"(?i)\b(?:transition|transition-timing-function|animation|animation-timing-function|"
    r"transitionTimingFunction|animationTimingFunction)\s*:\s*([^;}{]+)")
_SCALE_ZERO_CSS_RE = re.compile(r"(?<![\w-])scale[xy]?\s*\(\s*0(?:\.0+)?\s*\)", re.I)
_SCALE_ZERO_DECL_RE = re.compile(r"(?i)\b(transform|scale)\s*:\s*([^;}{]+)")
_SCALE_ZERO_PROP_RE = re.compile(r"(?i)\bscale\s*:\s*0(?:\.0+)?(?![\d.])")
_SCALE_ZERO_CLASS_RE = re.compile(r"(?<![\w-])scale(?:-x|-y)?-0(?![\w-])")
_SCALE_MOTION_CLASS_RE = re.compile(
    r"(?<![\w-])(?:transition(?:-all|-transform|-\[[^\]]*(?<![\w-])(?:transform|scale)(?![\w-])[^\]]*\])?"
    r"|animate-(?!none\b)[^\s]+)(?=\s|!|$)"
)
_SCALE_TRANSITION_TARGET_RE = re.compile(r"(?<![\w-])(all|(?:-webkit-)?transform|scale)(?![\w-])", re.I)
_IMPLICIT_TRANSITION_TARGET_RE = re.compile(
    r"(?:\s*(?:(?:\d+(?:\.\d+)?|\.\d+)m?s|ease(?:-in-out|-in|-out)?|linear|step-start|step-end|"
    r"normal|allow-discrete|(?:cubic-bezier|linear|steps|var)\([^)]*\)))+\s*", re.I,
)
_SCALE_MOTION_AUX_DECL_RE = re.compile(
    rf"(?:^|[;,])\s*(?:-webkit-)?(transition(?:-duration|Duration)|animation(?:-name|Name)?)"
    rf"\s*:\s*({_QUOTED_LITERAL}|[^;]+)", re.I,
)
_DISABLED_MOTION_RE = re.compile(r"(?:none|0(?:\.0+)?(?:ms|s))\s*(?:!\s*important)?", re.I)
_BLOCK_BRACE_RE = re.compile(r"[{}]")
_CSS_BRACE_TOKEN_RE = re.compile(rf"{_QUOTED_LITERAL}|(?P<brace>[{{}}])")
_VUE_ENTER_PHASE_RE = re.compile(r"\.(?P<name>[\w-]+?)-enter(?:-(?P<phase>active|from|to))?")
_KEYFRAMES_START_RE = re.compile(r"@(?:-webkit-)?keyframes\s+((?:-?[A-Za-z_]|--)[\w-]*)", re.I)
_MEDIA_START = r"@media(?=[\s(])"
_MEDIA_RE = re.compile(_MEDIA_START + r"\s*([^{}]+)\{", re.I)
_MEDIA_OPERATOR_RE = re.compile(r"[(),]|(?<![\w-])(?:and|or)(?![\w-])")
_NEGATED_MEDIA_RE = re.compile(r"(?:^|,)\s*not(?:\s|\()")
_REDUCED_MOTION = "(prefers-reduced-motion:reduce)"
_MediaBranches = tuple[frozenset[str], ...]
_UNCONDITIONAL_MEDIA: _MediaBranches = (frozenset(),)
_ANIMATION_DECL_RE = re.compile(r"(?i)(?:^|;)\s*(?:-webkit-)?animation(?:-name)?\s*:\s*([^;]+)")
_IMPORTANT_RE = re.compile(r"!\s*important\s*$", re.I)
_ANIMATION_REDUCED_RE = re.compile(
    r"(?i)(?:^|;)\s*(?:-webkit-)?(?:animation(?:-name)?\s*:\s*none\b"
    r"|animation-duration\s*:\s*(?:0(?:\.0+)?s|(?:0(?:\.\d+)?|1(?:\.0+)?)ms|0\.00[01]s)\b)"
    r"\s*(?P<important>!\s*important)?\s*(?=;|$)"
)
_LAYOUT_KEYFRAME_DECL_RE = re.compile(
    r"(?im)(^|[;{]\s*)(" + _LAYOUT_PROP_RE + r")\s*:")
_TRANSITION_LAYOUT_CLASS_RE = re.compile(
    r"(?<![\w-])transition-\[[^\]]*\b(" + _LAYOUT_PROP_RE + r")\b[^\]]*\]", re.I)
_EXIT_CONTEXT_RE = re.compile(
    r"(?i)(?:\bexit\b|\bleave\b|\bleaving\b|\bhide\b|\bhiding\b|\bclos(?:e|ed|ing)\b|"
    r"\bdismiss\b|\bremove\b|\bremoving\b|\bdestroy\b|fade-?out|scale-?out|slide-?out)")
_WEAK_WORDS = frozenset({"wip", "todo", "fixme", "ok", "later", "temp", "x"})
_COMMENT_SPAN = tuple[int, int, int, int, str]


def _is_reparse_dir(p: Path) -> bool:
    """Junction/symlink/reparse — delega ao canônico ``winpath.is_reparse_entry``.

    Fail-closed: ``OSError``/``AttributeError`` -> True (presença presumida).
    Só ``FileNotFoundError`` prova ausência, e aqui ele não ocorre — o nome
    veio de ``os.walk``.
    """
    return is_reparse_entry(p)


def _comment_spans(content: str) -> list[_COMMENT_SPAN]:
    """Localiza comentários //, /* */ e <!-- --> fora de strings, preservando linhas.

    Não é um parser completo de JSX; é um scanner lexical conservador suficiente
    para supressão e para impedir que comentários documentando o anti-padrão
    virem finding. Strings/template literals permanecem visíveis porque Tailwind
    e CSS-in-JS vivem dentro delas.
    """
    spans: list[_COMMENT_SPAN] = []
    i = 0
    n = len(content)
    quote: str | None = None
    escaped = False
    while i < n:
        ch = content[i]
        if quote is not None:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == quote:
                quote = None
            i += 1
            continue
        if ch in ("'", '"', "`"):
            quote = ch
            i += 1
            continue
        start = -1
        end = -1
        if content.startswith("/*", i):
            end = content.find("*/", i + 2)
            end = n if end == -1 else end + 2
            start = i
        elif content.startswith("<!--", i):
            end = content.find("-->", i + 4)
            end = n if end == -1 else end + 3
            start = i
        elif content.startswith("//", i) and (i == 0 or content[i - 1] in " \t\r\n({[,;=!<>"):
            nl = content.find("\n", i + 2)
            end = n if nl == -1 else nl
            start = i
        if start != -1:
            text = content[start:end]
            start_line = content.count("\n", 0, start) + 1
            end_line = start_line + text.count("\n")
            spans.append((start, end, start_line, end_line, text))
            i = end
            continue
        i += 1
    return spans


def _mask_comments(content: str, spans: list[_COMMENT_SPAN]) -> str:
    chars = list(content)
    for start, end, *_ in spans:
        for idx in range(start, min(end, len(chars))):
            if chars[idx] != "\n":
                chars[idx] = " "
    return "".join(chars)


def _mask_generated_css_text(content: str) -> str:
    """Mascara o texto de content sem ocultar estilos inline ou em templates."""
    def replace(match: re.Match[str]) -> str:
        if match["copy"] is not None:
            prefix = match[0][:match.start("copy") - match.start()]
            return prefix + re.sub(r"[^\n]", " ", match["copy"])
        group = match.lastgroup
        if group in ("inline", "template"):
            value = match[group]
            prefix = match[0][:match.start(group) - match.start() + 1]
            return prefix + _mask_generated_css_text(value[1:-1]) + value[-1]
        return match[0]

    return _CSS_COPY_TOKEN_RE.sub(replace, content)


def _markup_styles(
    content: str, extension: str,
) -> tuple[str, list[re.Match[str]], list[tuple[int, int]]] | None:
    tokens = list(_MARKUP_TOKEN_RE.finditer(content))
    if not tokens and extension != ".html":
        return None
    css = list(re.sub(r"[^\n]", " ", content))
    class_attrs = []
    inline_styles = []
    for token in tokens:
        if token["style"] is not None:
            start, end = token.span("style")
            css[start:end] = content[start:end]
            css[start - 1] = ";"
            if end < len(css):
                css[end] = ";"
        elif token["tag"] is not None:
            for attr in _MARKUP_ATTR_RE.finditer(content, token.start(), token.end()):
                if attr[1].lower() in {"style", ":style", "v-bind:style"}:
                    start, end = attr.span(2)
                    if content[start] in "'\"":
                        start, end = start + 1, end - 1
                    inline_styles.append((start, end))
                    css[start:end] = content[start:end]
                    css[attr.start()] = ";"
                    if end < len(css) and css[end] != "\n":
                        css[end] = ";"
                elif match := _CLASS_ATTR_RE.match(content, attr.start(), attr.end()):
                    class_attrs.append(match)
    return "".join(css), class_attrs, inline_styles


def _style_source(
    content: str, extension: str,
) -> tuple[str, list[re.Match[str]], list[tuple[int, int]]]:
    if extension in {".html", ".vue", ".svelte"}:
        markup = _markup_styles(content, extension)
        if markup is not None:
            css, class_attrs, inline_styles = markup
            return _mask_generated_css_text(css), class_attrs, inline_styles
    css = _mask_generated_css_text(content)
    class_attrs = list(_CLASS_ATTR_RE.finditer(css))
    inline_styles = [(style.start("inline") + 1, style.end("inline") - 1)
                     for style in _CSS_COPY_TOKEN_RE.finditer(css) if style["inline"] is not None]
    return css, class_attrs, inline_styles


def _reason_weak(reason: str) -> bool:
    r = reason.strip().lower()
    if len(r) < 8:
        return True
    toks = [t for t in re.split(r"[^a-z0-9]+", r) if t]
    return bool(toks) and all(t in _WEAK_WORDS for t in toks)


def _extract_suppressions(
    content: str, loc_prefix: str, spans: list[_COMMENT_SPAN]
) -> tuple[dict[int, set[str]], list[tuple[str, str, str]]]:
    """Extrai ui-craft-ok/hazard-ok somente de comentários reais."""
    suppressed: dict[int, set[str]] = {}
    invalid: list[tuple[str, str, str]] = []
    for _start, _end, start_line, end_line, text in spans:
        for rel, line_text in enumerate(text.splitlines()):
            lineno = start_line + rel
            if "ui-craft-ok" not in line_text and "hazard-ok" not in line_text:
                continue
            m = re.search(r"(?:ui-craft-ok|hazard-ok)(.*)$", line_text)
            tail = m.group(1).strip() if m else ""
            m_scoped = re.match(r"^:\s*([A-Z][A-Z0-9-]+)\s*(?:[—:-]|\s--)\s*(.+)$", tail)
            if not m_scoped:
                invalid.append((
                    "UNJUSTIFIED-SUPPRESSION", f"{loc_prefix}:{lineno}",
                    "suppression marker without mandatory rule and justification "
                    "(format: ui-craft-ok: RULE — motivo)",
                ))
                continue
            rule, reason = m_scoped.group(1), m_scoped.group(2).strip()
            if _reason_weak(reason):
                invalid.append((
                    "UNJUSTIFIED-SUPPRESSION", f"{loc_prefix}:{lineno}",
                    f"suppression for {rule} with weak/placeholder reason "
                    "(require >=8 chars and a meaningful justification)",
                ))
                continue
            suppressed.setdefault(lineno, set()).add(rule)
            if end_line != lineno:
                suppressed.setdefault(end_line, set()).add(rule)
    return suppressed, invalid


def _is_suppressed(suppressed: dict[int, set[str]], lineno: int, rule: str) -> bool:
    for ln in (lineno, lineno - 1):
        if rule in suppressed.get(ln, set()):
            return True
    return False


def _line_of(content: str, pos: int) -> int:
    return content.count("\n", 0, pos) + 1


def _context_is_exit(
    content: str, pos: int, keyframes: list[tuple[str, int, int, int]],
    class_attrs: list[re.Match[str]],
) -> bool:
    """Confere o seletor, keyframe ou classe que contém a declaração."""
    for attr in class_attrs:
        if attr.start(2) <= pos < attr.end(2):
            return bool(_EXIT_CONTEXT_RE.search(attr.group(2)))
    for name, _start, body_start, end in keyframes:
        if body_start <= pos < end:
            return bool(_EXIT_CONTEXT_RE.search(name))
    start = content.rfind("{", 0, pos)
    if start <= content.rfind("}", 0, pos):
        return False
    header_start = max(content.rfind(mark, 0, start) for mark in "{};`>") + 1
    return all(_EXIT_CONTEXT_RE.search(selector) for selector in content[header_start:start].split(","))


def _block_end(content: str, brace: int) -> int:
    depth = 0
    for token in re.finditer(r"[{}]", content[brace:]):
        depth += 1 if token[0] == "{" else -1
        if depth == 0:
            return brace + token.end()
    return len(content)


def _keyframe_blocks(content: str) -> list[tuple[str, int, int, int]]:
    """Retorna (nome, start_pos, body_start, end_pos) de cada bloco @keyframes."""
    blocks: list[tuple[str, int, int, int]] = []
    for m in _KEYFRAMES_START_RE.finditer(content):
        brace = content.find("{", m.end())
        if brace == -1:
            continue
        blocks.append((m.group(1), m.start(), brace + 1, _block_end(content, brace)))
    return blocks


def _scale_has_motion(
    content: str, pos: int, prop: str, keyframes: list[tuple[str, int, int, int]],
    inline_styles: list[tuple[int, int]], vue_enter_motion: dict[int, set[str]],
) -> bool:
    """Exige um keyframe ou motion no trecho de declarações da própria escala."""
    if any(start <= pos < end for _, _, start, end in keyframes):
        return True
    for start, end in inline_styles:
        if start <= pos < end:
            break
    else:
        brace = content.rfind("{", 0, pos)
        if brace <= content.rfind("}", 0, pos):
            return False
        next_brace = _BLOCK_BRACE_RE.search(content, pos)
        start, end = brace + 1, next_brace.start() if next_brace else len(content)
    return prop in vue_enter_motion.get(start, ()) or _declarations_animate_scale(content[start:end], prop)


def _declarations_animate_scale(block: str, prop: str) -> bool:
    transitions = _TRANSITION_DECL_RE.findall(block)
    for declaration, value in _SCALE_MOTION_AUX_DECL_RE.findall(block):
        if declaration.lower().startswith("animation") or not transitions:
            if not _DISABLED_MOTION_RE.fullmatch(value.strip().strip("'\"").strip()):
                return True
    if not transitions:
        return False
    declaration, value = transitions[-1]
    value = _IMPORTANT_RE.sub("", value.strip().strip("'\"")).strip()
    targets = {target.lower().removeprefix("-webkit-") for target in _SCALE_TRANSITION_TARGET_RE.findall(value)}
    return bool(targets & {"all", prop}) or (
        declaration.lower().endswith("transition")
        and not _DISABLED_MOTION_RE.fullmatch(value)
        and _IMPLICIT_TRANSITION_TARGET_RE.fullmatch(value) is not None
    )


def _css_declaration_blocks(content: str) -> Iterator[tuple[str, int, int]]:
    stack: list[tuple[str, int, int, list[tuple[int, int, bool]]]] = []
    previous = 0
    for token in _CSS_BRACE_TOKEN_RE.finditer(content):
        brace = token["brace"]
        if brace == "{":
            header_start = max(previous, *(content.rfind(char, previous, token.start()) + 1
                                           for char in ";`"))
            selector = content[header_start:token.start()].strip()
            stack.append((selector, header_start, token.end(), []))
        elif brace == "}" and stack:
            selector, header_start, start, children = stack.pop()
            is_media = bool(re.match(_MEDIA_START, selector, re.I))
            if stack:
                stack[-1][3].append((header_start, token.end(), is_media))
            if is_media:
                selector = stack[-1][0] if stack else ""
                if selector.startswith("@"):
                    selector = ""
            elif children and (selector.startswith("@") or not any(child[2] for child in children)):
                selector = ""
            if selector:
                for child_start, child_end, _ in children:
                    yield selector, start, child_start
                    start = child_end
                yield selector, start, token.start()
        if brace:
            previous = token.end()


def _vue_enter_motion(content: str) -> dict[int, set[str]]:
    active: dict[str, set[str]] = {}
    phases: dict[int, set[str]] = {}
    for selectors, start, end in _css_declaration_blocks(content):
        for selector in selectors.split(","):
            phase = _VUE_ENTER_PHASE_RE.fullmatch(selector.strip())
            if phase is None:
                continue
            if phase["phase"] == "active":
                active.setdefault(phase["name"], set()).update(
                    prop for prop in ("transform", "scale") if _declarations_animate_scale(content[start:end], prop)
                )
            else:
                phases.setdefault(start, set()).add(phase["name"])
    return {start: {prop for name in names for prop in active.get(name, ())} for start, names in phases.items()}


def _media_branches(query: str) -> _MediaBranches:
    """Normaliza AND/OR no topo da query, preservando condições opacas."""
    query = re.sub(r"\s*([():<>=])\s*", r"\1", " ".join(query.lower().split()))
    if _NEGATED_MEDIA_RE.search(query):
        # A negação de uma media query pode cobrir a expressão inteira.
        return (frozenset({query}),)

    branches: list[frozenset[str]] = []
    atoms: set[str] = set()
    start = depth = 0
    for operator in _MEDIA_OPERATOR_RE.finditer(query):
        token = operator[0]
        if token == "(":
            depth += 1
        elif token == ")":
            depth -= 1
        elif depth == 0:
            atoms.add(query[start:operator.start()].strip().removeprefix("only "))
            start = operator.end()
            if token != "and":
                branches.append(frozenset(atoms - {"all"}))
                atoms.clear()
    atoms.add(query[start:].strip().removeprefix("only "))
    branches.append(frozenset(atoms - {"all"}))
    return tuple(branches)


def _media_at(
    pos: int, media_blocks: list[tuple[int, int, _MediaBranches]],
) -> _MediaBranches | None:
    """Cada bloco de mídia aninhado acrescenta uma conjunção ao contexto."""
    branches = _UNCONDITIONAL_MEDIA
    for start, end, alternatives in media_blocks:
        if start <= pos < end:
            if len(branches) * len(alternatives) > 64:
                return None  # contexto grande demais para afirmar cobertura
            branches = tuple(left | right for left in branches for right in alternatives)
    return branches


def _uncovered_keyframes(
    content: str, keyframes: list[tuple[str, int, int, int]],
) -> list[tuple[str, int]]:
    if not keyframes:
        return []
    media_blocks = [(m.end(), _block_end(content, m.end() - 1), _media_branches(m[1]))
                    for m in _MEDIA_RE.finditer(content)]
    reductions: dict[str, list[tuple[bool, int, _MediaBranches]]] = {}
    uses: dict[str, list[tuple[str, bool, int, _MediaBranches | None]]] = {name: [] for name, *_ in keyframes}
    for header, start, end in _css_declaration_blocks(content):
        selectors = {" ".join(selector.split()) for selector in header.split(",")}
        body = content[start:end]
        media = _media_at(start, media_blocks)
        if media is not None and any(_REDUCED_MOTION in branch for branch in media):
            for decl in _ANIMATION_REDUCED_RE.finditer(body):
                reduction = bool(decl["important"]), start + decl.start(), media
                for selector in selectors:
                    reductions.setdefault(selector, []).append(reduction)
        for decl in _ANIMATION_DECL_RE.finditer(body):
            words = set(re.findall(r"[\w-]+", decl.group(1)))
            important = bool(_IMPORTANT_RE.search(decl.group(1)))
            position = start + decl.start()
            for name in words & uses.keys():
                uses[name].extend((selector, important, position, media) for selector in selectors)
    uncovered = []
    for name, start, *_ in keyframes:
        consumers = uses[name] or [(f".{name}", False, -1, _media_at(start, media_blocks))]
        for selector, important, position, media in consumers:
            overrides = [branches for priority, offset, branches in reductions.get(selector, ())
                         if (priority, offset) > (important, position)]
            if not important:
                overrides.extend(branches for priority, _, branches in reductions.get("*", ()) if priority)
            if media is None or not all(
                any(required <= active | {_REDUCED_MOTION} for branches in overrides for required in branches)
                for active in media
            ):
                uncovered.append((name, start))
                break
    return uncovered


def scan_ui_craft_content(content: str, loc_prefix: str) -> list[tuple[str, str, str]]:
    """Escaneia conteúdo de UI e retorna [(rule, 'file:line', detail)]."""
    spans = _comment_spans(content)
    extension = Path(loc_prefix).suffix.lower()
    masked, class_attrs, inline_styles = _style_source(_mask_comments(content, spans), extension)
    suppressed, findings = _extract_suppressions(content, loc_prefix, spans)

    def add(rule: str, lineno: int, detail: str) -> None:
        if not _is_suppressed(suppressed, lineno, rule):
            findings.append((rule, f"{loc_prefix}:{lineno}", detail))

    keyframes = _keyframe_blocks(masked)

    # 1. UI-TRANSITION-ALL — shorthand/property em CSS ou utility class em
    # atributo class/className. Strings soltas de texto/documentação não bastam.
    for m in _TRANSITION_DECL_RE.finditer(masked):
        prop_name, value = m.group(1), m.group(2)
        if re.search(r"(?<![\w-])all(?![\w-])", value, re.I):
            lineno = _line_of(masked, m.start())
            add("UI-TRANSITION-ALL", lineno,
                f"{prop_name} anima todos os canais; declare propriedades específicas")
    for attr in class_attrs:
        value_start = attr.start(2)
        for m in _TRANSITION_ALL_CLASS_RE.finditer(attr.group(2)):
            lineno = _line_of(masked, value_start + m.start())
            add("UI-TRANSITION-ALL", lineno,
                "Tailwind transition-all anima propriedades implícitas demais; use transition-opacity/transform/colors")

    # 2. UI-EASE-IN-ENTER — ease-in em declaração real de transition/animation
    # ou utility class; contexto explícito de saída é isento.
    ease_positions: list[int] = []
    for decl in _EASE_IN_DECL_RE.finditer(masked):
        for m in _EASE_IN_RE.finditer(decl.group(1)):
            ease_positions.append(decl.start(1) + m.start())
    for attr in class_attrs:
        for m in _EASE_IN_RE.finditer(attr.group(2)):
            ease_positions.append(attr.start(2) + m.start())
    for pos in sorted(set(ease_positions)):
        if _context_is_exit(masked, pos, keyframes, class_attrs):
            continue
        lineno = _line_of(masked, pos)
        add("UI-EASE-IN-ENTER", lineno,
            "ease-in acelera no início e parece travado em entrada; use ease-out ou cubic-bezier apropriado")

    # 3. UI-SCALE-ZERO — escala zero em motion, exceto saída explícita.
    scale_declarations: dict[int, str] = {}
    for decl in _SCALE_ZERO_DECL_RE.finditer(masked):
        for m in _SCALE_ZERO_CSS_RE.finditer(decl.group(2)):
            scale_declarations[decl.start(2) + m.start()] = decl.group(1).lower()
    for m in _SCALE_ZERO_PROP_RE.finditer(masked):
        scale_declarations[m.start()] = "scale"
    scale_positions: list[int] = []
    if scale_declarations:
        vue_enter_motion = _vue_enter_motion(masked) if extension == ".vue" else {}
        scale_positions.extend(pos for pos, prop in scale_declarations.items()
                               if _scale_has_motion(masked, pos, prop, keyframes, inline_styles, vue_enter_motion))
    for attr in class_attrs:
        classes = attr.group(2)
        if not _SCALE_MOTION_CLASS_RE.search(classes):
            continue
        for m in _SCALE_ZERO_CLASS_RE.finditer(classes):
            scale_positions.append(attr.start(2) + m.start())
    for pos in sorted(set(scale_positions)):
        if _context_is_exit(masked, pos, keyframes, class_attrs):
            continue
        lineno = _line_of(masked, pos)
        add("UI-SCALE-ZERO", lineno,
            "scale(0)/scale-0 em entrada cria popin físico agressivo; comece perto de 1 (ex.: 0.95/0.98)")

    # 4. UI-LAYOUT-PROP-ANIM — layout properties causam reflow; use transform/opacity.
    for m in _TRANSITION_DECL_RE.finditer(masked):
        props = {prop.lower() for prop in _TRANSITION_LAYOUT_PROP_RE.findall(m.group(2))}
        if props:
            lineno = _line_of(masked, m.start())
            add("UI-LAYOUT-PROP-ANIM", lineno,
                f"transition anima propriedade de layout ({', '.join(sorted(props))}); use transform/opacity")
    for attr in class_attrs:
        for m in _TRANSITION_LAYOUT_CLASS_RE.finditer(attr.group(2)):
            lineno = _line_of(masked, attr.start(2) + m.start())
            add("UI-LAYOUT-PROP-ANIM", lineno,
                f"Tailwind transition arbitrária anima layout property ({m.group(1)}); use transform/opacity")
    for name, _start, body_start, end in keyframes:
        body = masked[body_start:end]
        props_reported: set[str] = set()
        for m in _LAYOUT_KEYFRAME_DECL_RE.finditer(body):
            prop = m.group(2).lower()
            if prop in props_reported:
                continue
            props_reported.add(prop)
            lineno = _line_of(masked, body_start + m.start(2))
            add("UI-LAYOUT-PROP-ANIM", lineno,
                f"@keyframes {name} anima layout property '{prop}', causando reflow; use transform")

    # 5. A redução precisa cobrir os seletores que aplicam cada keyframe.
    for name, start in _uncovered_keyframes(masked, keyframes):
        lineno = _line_of(masked, start)
        add("UI-KEYFRAMES-NO-REDUCED-MOTION", lineno,
            f"@keyframes {name} sem redução correspondente em prefers-reduced-motion: reduce")

    # Dedup determinístico somente de achados idênticos. Não colapsamos por
    # regra+linha: uma linha TSX pode ter className e inline style com causas
    # distintas que exigem correções distintas.
    if len(findings) > 1:
        seen: set[tuple[str, str, str]] = set()
        deduped: list[tuple[str, str, str]] = []
        for item in findings:
            if item not in seen:
                seen.add(item)
                deduped.append(item)
        findings = deduped
    return findings


def scan_ui_craft_file(path: Path, root: Path | None = None) -> list[tuple[str, str, str]] | None:
    """Escaneia arquivo suportado. None = elegível porém ilegível/indecodificável."""
    p = Path(path)
    if not p.is_file() or p.suffix.lower() not in UI_EXTS:
        return []
    try:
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
    return scan_ui_craft_content(raw, loc)


def _load_scan_excludes(target: Path, extra_excludes: list[str] | None = None) -> list[str]:
    """Carrega .henke/scan-excludes subindo pais + padrões CLI, sem escrever estado."""
    excludes: list[str] = []
    cur = target if target.is_dir() else target.parent
    try:
        cur = cur.resolve()
    except OSError:
        pass
    for parent in (cur, *cur.parents):
        f = parent / ".henke" / "scan-excludes"
        if not f.is_file():
            continue
        try:
            for line in f.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line and not line.startswith("#"):
                    excludes.append(line)
        except (OSError, UnicodeDecodeError):
            continue
    excludes.extend(extra_excludes or [])
    return excludes


def _is_excluded(rel: str, excludes: list[str]) -> bool:
    rel_posix = rel.replace("\\", "/").lstrip("./")
    name = rel_posix.rsplit("/", 1)[-1]
    for pat in excludes:
        p = pat.strip().replace("\\", "/").lstrip("./")
        if not p:
            continue
        if fnmatch.fnmatch(rel_posix, p) or fnmatch.fnmatch(name, p):
            return True
        if p.endswith("/") and rel_posix.startswith(p.rstrip("/") + "/"):
            return True
    return False


def scan_ui_craft_path(
    target: Path | str,
    excludes: list[str] | None = None,
) -> tuple[int, list[tuple[str, str, str]], list[str]]:
    """Escaneia arquivo ou diretório recursivamente.

    Retorna (files_scanned, findings, unreadable). unreadable não-vazio é
    erro de infraestrutura → exit 2, nunca verde por omissão. Esta função é a
    ponte contratual Wave 9 consumida por tests/test_ui_craft_scan.py.
    """
    t = Path(target)
    if not t.exists():
        return 0, [], []
    pats = _load_scan_excludes(t, excludes)
    if t.is_file():
        if t.suffix.lower() not in UI_EXTS or _is_excluded(t.name, pats):
            return 0, [], []
        res = scan_ui_craft_file(t, root=t.parent)
        if res is None:
            return 0, [], [str(t)]
        return 1, res, []

    files_scanned = 0
    all_findings: list[tuple[str, str, str]] = []
    unreadable: list[str] = []
    root_resolved = t.resolve()
    for dirpath, dirnames, filenames in os.walk(t):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        dirnames[:] = [d for d in dirnames if not _is_reparse_dir(Path(dirpath) / d)]
        for fn in sorted(filenames):
            fp = Path(dirpath) / fn
            if fp.suffix.lower() not in UI_EXTS:
                continue
            try:
                rel = fp.resolve().relative_to(root_resolved).as_posix()
            except ValueError:
                rel = fp.as_posix()
            if _is_excluded(rel, pats):
                continue
            res = scan_ui_craft_file(fp, root=root_resolved)
            if res is None:
                unreadable.append(str(fp))
                continue
            files_scanned += 1
            all_findings.extend(res)
    return files_scanned, all_findings, unreadable


def _git_text(repo: Path, args: list[str]) -> tuple[int, str]:
    try:
        _suite_root = Path(__file__).resolve().parents[2]
        if str(_suite_root) not in sys.path:
            sys.path.insert(0, str(_suite_root))
        from henke.state_paths import sanitized_child_env
        env = sanitized_child_env(Path(repo).resolve())
    except Exception:
        return 2, "sanitized_child_env indisponível"
    env.setdefault("GIT_OPTIONAL_LOCKS", "0")
    env.setdefault("LC_ALL", "C")
    try:
        res = subprocess.run(
            ["git", "-c", "core.fsmonitor=false", "-c", "diff.external=", *args],
            cwd=str(repo), capture_output=True, timeout=10, env=env,
        )
        output = res.stdout if res.returncode == 0 else (res.stderr or res.stdout)
        return res.returncode, output.decode("utf-8")
    except (OSError, subprocess.TimeoutExpired, UnicodeDecodeError) as exc:
        return 2, str(exc)


def scan_ui_craft_staged(
    repo: Path | str,
    excludes: list[str] | None = None,
) -> tuple[int, list[tuple[str, str, str]], list[str], str | None]:
    """Escaneia o conteúdo real do índice Git (`git show :path`), não o worktree.

    Implementação deliberadamente pequena: snapshots staged são independentes
    por arquivo para este scanner; não copia a máquina de snapshot do cli_check.
    """
    root = Path(repo)
    if not root.is_dir():
        return 0, [], [], "repo path is not a directory"
    rc, out = _git_text(root, ["-c", "core.quotePath=false", "diff", "--cached", "--name-only", "-z", "--diff-filter=ACMR"])
    if rc != 0:
        return 0, [], [], out.strip() or "git diff --cached failed"
    names = [n for n in out.split("\x00") if n]
    pats = _load_scan_excludes(root, excludes)
    files_scanned = 0
    findings: list[tuple[str, str, str]] = []
    unreadable: list[str] = []
    for rel in sorted(names):
        rel_posix = rel.replace("\\", "/")
        if Path(rel_posix).suffix.lower() not in UI_EXTS or _is_excluded(rel_posix, pats):
            continue
        rc_show, blob = _git_text(root, ["show", ":" + rel_posix])
        if rc_show != 0:
            unreadable.append(rel_posix)
            continue
        files_scanned += 1
        findings.extend(scan_ui_craft_content(blob, rel_posix))
    return files_scanned, findings, unreadable, None


def _print_result(files_scanned: int, findings: list[tuple[str, str, str]], as_json: bool) -> None:
    if as_json:
        print(json.dumps({
            "scanner_version": SCANNER_VERSION,
            "files_scanned": files_scanned,
            "findings": [
                {"rule": r, "location": loc, "message": msg}
                for r, loc, msg in findings
            ],
        }, ensure_ascii=False, indent=2))
    else:
        for r, loc, msg in findings:
            print(f"{r:<32} {loc}  {msg}")
        print(f"{files_scanned} file(s) scanned, {len(findings)} finding(s)")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Scanner determinístico de anti-padrões de UI motion/craft.")
    parser.add_argument("path", type=Path, help="Arquivo ou diretório a escanear (repo root com --staged)")
    parser.add_argument("--json", action="store_true", help="Emite saída em formato JSON")
    parser.add_argument("--staged", action="store_true", help="Escaneia arquivos UI no índice Git staged")
    parser.add_argument("--exclude", action="append", default=[], help="Glob adicional de exclusão (repetível)")
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2

    if not args.path.exists():
        print(f"ERRO: caminho inexistente: {args.path}", file=sys.stderr)
        return 2

    if args.staged:
        files_scanned, findings, unreadable, error = scan_ui_craft_staged(args.path, args.exclude)
        if error:
            print(f"ERRO: staged scan indisponível: {error}", file=sys.stderr)
            return 2
    else:
        files_scanned, findings, unreadable = scan_ui_craft_path(args.path, args.exclude)

    if unreadable:
        print(
            f"ERRO: {len(unreadable)} arquivo(s) de UI ilegível(is): "
            f"{', '.join(unreadable[:5])} — inconclusivo, nunca verde.",
            file=sys.stderr,
        )
        return 2

    _print_result(files_scanned, findings, args.json)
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
