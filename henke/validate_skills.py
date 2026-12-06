#!/usr/bin/env python3
"""
Validação estrutural da Suíte Henke (PROTOCOLO v5.0).
Endurecido para rejeitar adulterações: YAML inválido, chaves duplicadas,
links quebrados e ausência de marcadores mínimos. Não avalia semântica.
"""
from __future__ import annotations

import ast
from pathlib import Path, PurePosixPath
import re
import sys


def _load_yaml_module():
    """Carrega PyYAML respeitando -S (no_site) e suportando `pip install --target`."""
    if getattr(sys.flags, "no_site", 0):
        # Quando o chamador passa -S explicitamente, remove eventual user-site
        # re-exposto por _isoboot._reveal_usersite() para honrar o isolamento de site.
        try:
            import site as _site
            _usp = _site.getusersitepackages()
            for _d in ([_usp] if isinstance(_usp, str) else list(_usp or [])):
                while _d in sys.path:
                    sys.path.remove(_d)
        except Exception:
            pass
        import yaml  # type: ignore
        from yaml.constructor import ConstructorError  # type: ignore
        return yaml, ConstructorError

    try:
        import yaml  # type: ignore
        from yaml.constructor import ConstructorError  # type: ignore
        return yaml, ConstructorError
    except ImportError:
        pass

    # Suporta layout `pip install --target <dir>` (onde henke/ e yaml/ são irmãos em parents[1])
    # e `pip install --user pyyaml` sob -I/-Es.
    pkg_parent = str(Path(__file__).resolve().parents[1])
    if pkg_parent not in sys.path:
        sys.path.append(pkg_parent)
    try:
        import site as _site
        _usp = _site.getusersitepackages()
        for _d in ([_usp] if isinstance(_usp, str) else list(_usp or [])):
            if _d and Path(_d).is_dir() and _d not in sys.path:
                sys.path.append(_d)
    except Exception:
        pass
    import yaml  # type: ignore
    from yaml.constructor import ConstructorError  # type: ignore
    return yaml, ConstructorError


def _make_unique_key_loader(yaml_mod, constructor_error_cls):
    class UniqueKeyLoader(yaml_mod.SafeLoader):
        """YAML Loader que rejeita chaves duplicadas no mesmo mapeamento."""

        def construct_mapping(self, node, deep=False):
            mapping = {}
            for key_node, value_node in node.value:
                key = self.construct_object(key_node, deep=deep)
                if key in mapping:
                    raise constructor_error_cls(f"Chave duplicada detectada no YAML: '{key}'")
                mapping[key] = self.construct_object(value_node, deep=deep)
            return mapping

    return UniqueKeyLoader


def _load_skills_manifest():
    try:
        import importlib.util
        sibling = Path(__file__).resolve().with_name("skills_manifest.py")
        if sibling.is_file():
            spec = importlib.util.spec_from_file_location("henke_skills_manifest", sibling)
            if spec is not None and spec.loader is not None:
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                return module
    except Exception:
        pass
    from henke import skills_manifest  # type: ignore
    return skills_manifest


def _package_metadata(text: str) -> tuple[str, dict]:
    try:
        import tomllib
    except ImportError:
        headers = re.split(r"(?m)^\[([^\n\]]+)\][ \t]*(?:#[^\n]*)?$", text)
        sections = dict(zip(headers[1::2], headers[2::2]))
        description = re.search(r"(?m)^description\s*=\s*([^\n]+)", sections.get("project", ""))
        entries = re.findall(
            r"(?m)^[ \t]*(['\"])(henke_data/henke-[^'\"\r\n]+)\1[ \t]*=[ \t]*(\[[^\]]*\])",
            sections.get("tool.setuptools.data-files", ""),
        )
        data_files = {key: ast.literal_eval(values) for _, key, values in entries}
        if len(entries) != len(data_files):
            raise ValueError("destino data-files duplicado")
        return ast.literal_eval(description[1]) if description else "", data_files
    data = tomllib.loads(text)
    return data.get("project", {}).get("description", ""), data.get("tool", {}).get("setuptools", {}).get("data-files", {})


def _pyproject_errors(root: Path, expected_names: set[str], expected_count: int) -> list[str]:
    path = root / "pyproject.toml"
    if not path.is_file():
        return []
    try:
        description, data_files = _package_metadata(path.read_text(encoding="utf-8"))
    except (AttributeError, OSError, TypeError, ValueError, SyntaxError) as exc:
        return [f"pyproject.toml inválido: {exc}"]
    if not isinstance(description, str) or not isinstance(data_files, dict):
        return ["pyproject.toml inválido: esperados description e tabela data-files"]
    errors: list[str] = []
    m = re.search(r"(\d+)\s+Macro-Skills", description)
    if not m:
        errors.append("pyproject.toml não declara a contagem de Macro-Skills")
    elif int(m.group(1)) != expected_count:
        errors.append(f"pyproject.toml declara {m.group(1)} Macro-Skills; esperado {expected_count}")
    packaged = {dest.removeprefix("henke_data/").split("/")[0]
                for dest in data_files if dest.startswith("henke_data/henke-")}
    extra = sorted(packaged - expected_names)
    if extra:
        errors.append("pyproject.toml com skills fora do manifesto: " + ", ".join(extra))
    for name in sorted(expected_names):
        sources = data_files.get(f"henke_data/{name}", [])
        if not isinstance(sources, list) or not all(isinstance(source, str) for source in sources):
            errors.append(f"pyproject.toml deve declarar uma lista de arquivos para henke_data/{name}")
            continue
        skill_files = [source for source in sources if PurePosixPath(source).name == "SKILL.md"]
        if skill_files != [f"{name}/SKILL.md"]:
            errors.append(f"pyproject.toml deve empacotar {name}/SKILL.md em henke_data/{name}")
    return errors


def strip_code(text: str) -> str:
    """Remove fenced code blocks e inline code antes da análise de links/seções."""
    out = []
    in_fence = False
    fence_char = ""
    fence_len = 0
    for line in text.splitlines(keepends=True):
        match = re.match(r"\s*(`{3,}|~{3,})", line)
        if match:
            marker = match.group(1)
            if not in_fence:
                in_fence = True
                fence_char, fence_len = marker[0], len(marker)
            elif marker[0] == fence_char and len(marker) >= fence_len:
                in_fence = False
            continue
        if not in_fence:
            out.append(line)
    return re.sub(r"(`+)[^`\n]*?\1", "", "".join(out))


def _resolve_suite_root() -> Path:
    sibling_paths = Path(__file__).resolve().with_name("_paths.py")
    if sibling_paths.is_file():
        import importlib.util
        spec = importlib.util.spec_from_file_location("henke_local_paths", sibling_paths)
        if spec is not None and spec.loader is not None:
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod.suite_root()
    from henke._paths import suite_root
    return suite_root()


def validate_suite(root: Path | None = None) -> tuple[list[str], int]:
    """Valida estruturalmente a suíte em `root` e retorna `(errors, skill_count)`."""
    yaml_mod, constructor_error_cls = _load_yaml_module()
    unique_loader = _make_unique_key_loader(yaml_mod, constructor_error_cls)

    if root is None:
        root = _resolve_suite_root()
    skills_manifest = _load_skills_manifest()
    expected_names = set(skills_manifest.SKILL_MANIFEST)
    expected_count = skills_manifest.expected_skill_count()
    skills = sorted(p for p in root.glob("henke-*/SKILL.md") if p.is_file())
    errors: list[str] = []
    errors.extend(_pyproject_errors(root, expected_names, expected_count))

    # 1. Validação estrita do PROTOCOLO.md canônico
    protocolo = root / "PROTOCOLO.md"
    if not protocolo.is_file():
        errors.append("PROTOCOLO.md canônico ausente na raiz do repositório")
    else:
        proto_text = protocolo.read_text(encoding="utf-8")
        if len(proto_text.strip()) < 200:
            errors.append("PROTOCOLO.md vazio ou com tamanho insuficiente (< 200 caracteres)")
        required_proto_markers = [
            "# Protocolo Henke",
            "## 1. Modos de Operação",
            "## 6. Evidência",
            "## 10. Portões Mecânicos",
        ]
        for marker in required_proto_markers:
            if marker not in proto_text:
                errors.append(f"PROTOCOLO.md sem estrutura canônica obrigatória: marcador ausente '{marker}'")

    # 2. Validação do inventário contra a fonte única do manifesto.
    disk_names = {p.parent.name for p in skills}
    if len(skills) != expected_count or disk_names != expected_names:
        missing = sorted(expected_names - disk_names)
        extra = sorted(disk_names - expected_names)
        detail = f"Inventário divergente: esperadas {expected_count} skills, encontradas {len(skills)}"
        if missing:
            detail += " | ausentes: " + ", ".join(missing)
        if extra:
            detail += " | excedentes: " + ", ".join(extra)
        errors.append(detail)

    names = set()
    for path in skills:
        slug = path.parent.name
        try:
            content = path.read_text(encoding="utf-8")
        except Exception as e:
            errors.append(f"{slug}: falha ao ler arquivo ({e})")
            continue

        match = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n(.*)$", content, flags=re.S)
        if not match:
            errors.append(f"{slug}: frontmatter YAML ausente ou mal delimitado por '---'")
            continue

        frontmatter_raw = match.group(1)
        body = match.group(2)

        # 3. Parser YAML estrito com UniqueKeyLoader
        try:
            data = yaml_mod.load(frontmatter_raw, Loader=unique_loader)
        except Exception as e:
            errors.append(f"{slug}: YAML inválido ou chave duplicada no frontmatter ({e})")
            continue

        if not isinstance(data, dict):
            errors.append(f"{slug}: frontmatter YAML não é um mapeamento/dicionário válido")
            continue

        # 4. Validação de campos obrigatórios do frontmatter
        name = data.get("name")
        if not name or not isinstance(name, str) or name.strip() != slug:
            errors.append(f"{slug}: campo 'name' inválido ou divergente do diretório (esperado '{slug}', obtido '{name}')")
        elif name in names:
            errors.append(f"{slug}: nome duplicado no inventário da suíte ('{name}')")
        else:
            names.add(name)

        description = data.get("description")
        if not description or not isinstance(description, str) or len(description.strip()) < 10:
            errors.append(f"{slug}: campo 'description' ausente, vazio ou não textual")

        # 5. Validação de conteúdo operacional (anti-esvaziamento)
        if len(body.strip()) < 200:
            errors.append(f"{slug}: corpo operacional esvaziado ou insuficiente (< 200 caracteres)")

        body_nocode = strip_code(body)

        # 6. Estrutura mínima anti-esvaziamento: seções canônicas ## 1. a ## 6.
        for n in range(1, 7):
            if not re.search(rf"^## {n}\.", body_nocode, flags=re.M):
                errors.append(f"{slug}: seção operacional canônica '## {n}.' ausente")
                break
        if "- [ ]" not in body_nocode:
            errors.append(f"{slug}: checklist de verificação (- [ ]) ausente")

        # 7. Vínculo canônico: seção ## 6. deve conter link markdown para o PROTOCOLO
        section6_match = re.search(r"(?m)^## 6\..*?\n(.*?)(?=\n## |\Z)", body_nocode, flags=re.S)
        if section6_match:
            section6_text = section6_match.group(1)
            proto_resolved = protocolo.resolve()
            has_proto_link = any(
                (path.parent / t.strip().split("#")[0]).resolve() == proto_resolved
                for _, t in re.findall(r"\[([^\]]+)\]\(([^)]+)\)", section6_text)
                if t.strip().split("#")[0] and not t.strip().startswith(("http://", "https://"))
            )
            if not has_proto_link:
                errors.append(f"{slug}: seção '## 6.' sem link markdown resolvível para '../PROTOCOLO.md'")
        else:
            errors.append(f"{slug}: seção '## 6.' ausente")

        # 8. Resolução de links relativos em Markdown (rejeita links quebrados; ignora código)
        markdown_links = re.findall(r"\[([^\]]+)\]\(([^)]+)\)", body_nocode)
        for _link_text, link_target in markdown_links:
            link_clean = link_target.strip().split("#")[0]
            if not link_clean or link_clean.startswith(("http://", "https://", "mailto:")):
                continue
            target_path = (path.parent / link_clean).resolve()
            if not target_path.exists():
                errors.append(f"{slug}: link relativo quebrado para '{link_target}'")

    # 9. Validação específica do Maestro (henke-skills)
    maestro_path = root / "henke-skills" / "SKILL.md"
    if maestro_path.is_file():
        maestro_text = maestro_path.read_text(encoding="utf-8")
        if "### Fase 5" in maestro_text:
            fase5 = maestro_text.split("### Fase 5")[1]
            fase5_template = fase5.split("## 4.")[0] if "## 4." in fase5 else fase5
            if "Missão orquestrada com sucesso" in fase5_template:
                errors.append("henke-skills: template de entrega na Fase 5 contém fórmula fixa ufanista ('Missão orquestrada com sucesso')")
        if "O que NÃO foi verificado" not in maestro_text:
            errors.append("henke-skills: template de entrega sem a seção obrigatória 'O que NÃO foi verificado'")

        maestro_operational = re.sub(r"<!--.*?-->", "", maestro_text, flags=re.DOTALL)
        catalog = re.search(r"(?ms)^#### Roteamento por Necessidade de Domínio:[ \t]*\n(.*?)(?=^#{1,6} |\Z)", maestro_operational)
        routed = set(re.findall(r"`(henke-[a-z0-9-]+)`", catalog[1])) if catalog else set()
        for sk in sorted(expected_names - {"henke-skills"} - routed):
            errors.append(f"henke-skills: skill órfã no repositório não roteada no catálogo do Maestro: '{sk}'")
        for sk in sorted(routed - expected_names):
            errors.append(f"henke-skills: catálogo do Maestro cita skill fora do manifesto: '{sk}'")

    return errors, len(skills)


def main(argv: list[str] | None = None) -> int:
    """Entrypoint CLI de validação estrutural sem efeitos colaterais no import."""
    del argv
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    try:
        errors, count = validate_suite()
    except ImportError:
        print("Dependência ausente. Execute: python -m pip install -r requirements.txt", file=sys.stderr)
        return 1
    if errors:
        print(f"FALHA NA VALIDAÇÃO ({len(errors)} erros encontrados):")
        for err in errors:
            print(f"  [ERRO] {err}")
        return 1
    print(f"OK: {count} skills com estrutura válida (YAML, links locais e marcadores). Semântica e execução não verificadas.")
    return 0


try:
    _yaml_top, _ce_top = _load_yaml_module()
    UniqueKeyLoader = _make_unique_key_loader(_yaml_top, _ce_top)
except ImportError:
    UniqueKeyLoader = None  # type: ignore[assignment]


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
