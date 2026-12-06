"""Seleção proporcional e limites do contexto físico das Skills Henke."""
from __future__ import annotations

import hashlib
import re
from collections.abc import Collection, Iterable, Iterator, Mapping
from pathlib import Path

try:
    from henke.skills_manifest import SKILL_MANIFEST
except ImportError:  # henke_router.py standalone
    from skills_manifest import SKILL_MANIFEST

MAX_SKILLS = 6
MAX_SKILL_BYTES = 98_304
MAX_ENVELOPE_BYTES = 262_144

DESIGN = "henke-ui-antislop"
DESKTOP = "henke-ui-desktop"
TYPE = "henke-ui-tipografia"
RESPONSIVE = "henke-ui-responsivo"
STATES = "henke-ui-estados"
FORM = "henke-code-formulario"
AUTH = "henke-code-autentica"
HARDENING = "henke-app-hardening"

# O alvo da construção vem logo após o verbo. "Cria mocks para a tela"
# continua uma tarefa de mocks, mesmo que mencione uma interface.
_BUILD = (r"(?:cri(?:a|ar|e)|constru(?:a|ir)|mont[ae]|prototip\w*|implement\w*|"
          r"desenh[ae]|adicion\w*|mete|bota|faz|faca|fazer|add|create|build|design|make)\s+(?:(?:um|uma|a|o|an?|the|nova?|novo|new)\s+)*")
_SURFACE = r"(?:ui|interface|tela|pagina|screen|page|site|website|landing(?: page)?|dashboard|(?:app|aplicativo|aplicacao) (?:web|desktop|hibrid[oa])|web app)"
_WEB = r"\b(?:site|website|web|landing(?: page)?|pagina|page)\b"
_DESKTOP = r"\b(?:desktop|(?:app|aplicativo|aplicacao|interface) hibrid[oa]|electron|tauri)\b"
_HARD = r"\b(?:hardening|anti-tampering|licenciamento defensivo|threat model|endureci\w*)\b"
_AUTH = r"\b(?:login|logout|cadastro|autentic\w*|sign[ -](?:in|up)|oauth|sessao|session)\b"
_ASPECTS = (
    (FORM, r"\b(?:formularios?|forms?|submit)\b"),
    ("henke-ui-paleta", r"\b(?:paleta|palette|cores)\b"),
    (TYPE, r"\b(?:tipografia|typography|tamanho da fonte)\b"),
    (RESPONSIVE, r"\b(?:responsiv\w*|breakpoints?|mobile|celular)\b"),
    (STATES, r"\b(?:loading|skeleton|estados|estado (?:visual|de|vazio))\b"),
    ("henke-ui-estresse", r"\b(?:overflow|layout estoura|layout quebra|textos? longos?|nomes? longos?)\b"),
    ("henke-ui-feedback", r"\b(?:microinterac\w*|micro-interac\w*|feedback visual)\b"),
)
UI_FEATURE_TERMS = "|".join([_AUTH, *(pattern for name, pattern in _ASPECTS if name == FORM)])


def _requested(text: str, pattern: str) -> bool:
    return any(not re.search(r"(?:\bsem|\bnao (?:inclua|adicion\w*|use)|\bwithout)\s+(?:\w+\s+){0,1}$",
                             text[:m.start()]) for m in re.finditer(pattern, text))


def eligible(name: str, prompt: str) -> bool:
    if name == HARDENING:
        return _requested(prompt, _HARD) or _requested(prompt, re.escape(name))
    if name == AUTH:
        return _requested(prompt, _AUTH) or _requested(prompt, re.escape(name))
    return True


def requested_skills(prompt: str, mode: str) -> tuple[list[str], dict[str, list[str]]]:
    """Retorna raízes por prioridade e arestas condicionais, sem ler corpos."""
    named = [n for n in SKILL_MANIFEST if n != "henke-skills" and
             _requested(prompt, rf"(?<![\w-]){re.escape(n)}(?![\w-])")]
    named.sort(key=prompt.index)

    surface = bool(re.search(r"\b" + _BUILD + _SURFACE + r"\b", prompt) or
                   re.match(_SURFACE + r"\b", prompt) or
                   re.search(r"\b(?:nova (?:ui|interface|tela|pagina)|(?:ui|interface|tela|pagina) nova)\b", prompt))
    web = bool(re.search(_WEB, prompt))
    desktop = bool(re.search(_DESKTOP, prompt))
    publication = re.search(r"\b(?:public\w*|publiqu\w*|deploy|suba|sobe|publish)\b", prompt)
    roots = list(named)
    edges = {}
    if desktop and _requested(prompt, _HARD):
        roots.append(HARDENING)
    desktop_ui = desktop and (surface or re.match(r"(?:app|aplicativo|interface|desktop)\b", prompt)
                              or re.search(r"\b(?:teclado|splitter|command palette|foco)\b", prompt))
    if desktop_ui:
        roots.append(DESKTOP)
        edges[DESKTOP] = [STATES]
    elif surface or re.search(r"\b(?:redesign|redesenh\w*|corrig\w*|corrij\w*)\s+(?:(?:a|o|the)\s+)?(?:landing page|site inteiro)\b", prompt):
        roots.append(DESIGN)
        edges[DESIGN] = [TYPE, RESPONSIVE if web else STATES]
        if web and re.search(r"\b(?:dashboard|app web|web app|aplicacao web)\b", prompt):
            edges[DESIGN].append(STATES)
    if publication and web and mode == "EXECUTAR":
        roots.append("henke-ops-deploy")

    visual = DESIGN in roots or DESKTOP in roots
    ui_context = visual or bool(re.search(
        r"\b(?:tela|interface|ui|app|aplicativo|site|web|layout|design|menu|botao|css|formulario|"
        r"tipografia|responsiv\w*|overflow|loading|skeleton|paleta de cores|microinterac\w*)\b", prompt)
        or re.search(r"\b(?:ajust\w*|mud[ae]|troc[ae]) (?:a |as )?(?:paleta|cores|fontes?)\b", prompt))
    build = re.search(r"\b" + _BUILD, prompt)
    target = prompt[build.end():] if build else prompt
    if (visual or re.match(UI_FEATURE_TERMS, target)) and _requested(prompt, _AUTH):
        roots.append(AUTH)
    for name, pattern in _ASPECTS:
        if not _requested(prompt, pattern):
            continue
        if name == RESPONSIVE and DESIGN in roots and web:
            continue  # já é dependência da composição web
        if ui_context or re.search(r"\bsubmit\b", prompt):
            roots.append(name)
    if not roots and eligible(AUTH, prompt) and (
            re.fullmatch(_AUTH, prompt) or re.search(r"\blogout\b", prompt)
            or re.search(r"\b" + _BUILD + _AUTH, prompt)):
        roots.append(AUTH)
    return roots, edges


def resolve_selection(roots: Iterable[str], edges: Mapping[str, list[str]], allowed: Collection[str]) -> list[str]:
    """Raízes primeiro, depois dependências em ordem declarada; rejeita ciclos."""
    selected = list(dict.fromkeys(roots))
    visited = set()

    def visit(name, active):
        if name in active:
            raise ValueError(f"SKILL-CYCLE: {name}")
        if name not in allowed:
            raise ValueError(f"SKILL-MISSING: {name}")
        if name in visited:
            return
        for dep in edges.get(name, ()):
            if dep not in selected:
                selected.append(dep)
            visit(dep, active | {name})
        visited.add(name)

    for name in selected:
        visit(name, set())
    if len(selected) > MAX_SKILLS:
        raise ValueError(f"SKILL-LIMIT: {len(selected)} > {MAX_SKILLS}")
    return selected


def skill_chunks(root: Path, name: str, path: str, remaining: int) -> Iterator[bytes]:
    """Lê o mesmo arquivo canônico no roteamento (digest) e no despacho (conteúdo)."""
    if name not in SKILL_MANIFEST:
        raise ValueError(f"SKILL-UNKNOWN: {name}")
    root = root.resolve()
    canonical = root / name / "SKILL.md"
    if canonical.resolve() != canonical or Path(path).resolve() != canonical:
        raise ValueError(f"SKILL-PATH-ESCAPE: {name}")
    with canonical.open("rb") as source:
        while chunk := source.read(min(16384, remaining + 1)):
            remaining -= len(chunk)
            if remaining < 0:
                raise ValueError(f"SKILL-BYTES: limite de {MAX_SKILL_BYTES} bytes")
            yield chunk


def selection_entries(root, tasks, mode, catalog):
    roots = []
    edges = {}
    scores = {}
    for clause, ranked in tasks:
        requested, dependencies = requested_skills(clause, mode)
        roots.extend(requested or [name for _, name, _, _ in ranked[:1]])
        for parent, children in dependencies.items():
            edges[parent] = list(dict.fromkeys([*edges.get(parent, ()), *children]))
        for score, name, _, reason in ranked:
            if name not in scores or score > scores[name][0]:
                scores[name] = score, reason
    visual = DESIGN in roots or DESKTOP in roots
    if AUTH in roots and visual and DESKTOP not in roots:
        edges[AUTH] = list(dict.fromkeys([*edges.get(AUTH, ()), STATES]))
    if FORM in roots and visual:
        edges[FORM] = [STATES]
    selected = resolve_selection(roots, edges, catalog.keys())
    result = []
    remaining = MAX_SKILL_BYTES
    for name in selected:
        path = catalog[name]["path"]
        digest = hashlib.sha256()
        size = 0
        for chunk in skill_chunks(root, name, path, remaining):
            digest.update(chunk)
            size += len(chunk)
        remaining -= size
        parents = [parent for parent in edges if name in edges[parent]]
        score, reason = scores.get(name, (4.5, "domínio solicitado"))
        if name not in roots:
            reason = "dependência de " + ", ".join(parents)
        result.append(dict(name=name, path=path, score=score, reason=reason,
                           dependencies=edges.get(name, []), bytes=size,
                           sha256=digest.hexdigest()))
    return result
