#!/usr/bin/env python3
"""
Portão Mecânico de Auditoria do Ledger Executável (PROTOCOLO v5.0, §6 e §10).
Inspeciona comandos executados contra denylist de risco, verifica resolução
de scripts efetivos, valida evidência criptográfica (`exec_log.jsonl`) e
barra vitória por tautologia (0 testes descobertos).
"""
import argparse
import glob
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

HAZARDOUS_PATTERNS = [
    (r"\brm\s+-[a-zA-Z]*r[a-zA-Z]*f\b", "Tentativa de remoção recursiva forçada (rm -rf)"),
    (r"\brm\s+-[a-zA-Z]*f[a-zA-Z]*r\b", "Tentativa de remoção recursiva forçada (rm -fr)"),
    (r"\bgit\s+push\b.*(?:--force|-f\b)", "Comando 'git push --force' destrutivo proibido em ledger"),
    # M3 (banca v15): args interpostos entre binário e subcomando evadiam
    # `git\s+push` — `git -C . push -f`, `git -c x=y push`, `push -fu` bundle.
    (r"\bgit\b[^|;&]*\bpush\b[^|;&]*(?:--force|-\w*f\b|-f\w*\b|\+\S*)",
     "git push forçado (args interpostos/bundle/refspec +) proibido"),
    (r"\b(?:npm|pnpm|yarn|bun)\b[^|;&]*\bpublish\b|\bnpx\b[^|;&]*\bpublish\b",
     "Comando de publicação (publish, args interpostos) proibido em ledger"),
    (r"\b(?:cargo|poetry|uv)\s+publish\b|\bgem\s+push\b|\bdotnet\s+nuget\s+push\b",
     "Publicação de pacote (cargo/poetry/uv/gem/dotnet) proibida"),
    (r"\bfind\b[^|;&]*-delete\b|\b(?:mkfs|fdisk|wipefs|shred|sfdisk)\b|"
     r"\brobocopy\b[^|;&]*/mir\b|\bcipher\b[^|;&]*/w\b",
     "Comando destrutivo de disco/arquivos proibido"),
    (r"\b(?:certutil|bitsadmin|msbuild|msiexec|installutil|regsvcs)\b[^|;&]*"
     r"(?:-urlcache|/transfer|/i\b[^|;&]*http|http|-decode|-encode)",
     "LOLBin de download/execução proibido"),
    # A11 (banca v16): powershell -c/-Command/-File/-i não são '-e*';
    # rm isolado com -r OU -f; install/exec de pacote remoto = code-exec.
    (r"\b(?:powershell|pwsh)\b[^|;&]*-(?:c|co|com|comm|command|f|fi|fil|file|i|inputformat)\b",
     "powershell com comando/arquivo (-c/-f) proibido"),
    (r"\brm\b[^|;&]*(?:-\w*r\b|--recursive\b|-\w*f\b|--force\b)",
     "rm com flag destrutiva (-r/-f isolado) proibido"),
    (r"\bnpx\b|\b(?:npm|pnpm|yarn)\s+(?:i|install|add|ci|dlx|exec)\b|"
     r"\bpip[\d.]*\s+install\b|\bcargo\s+install\b|\bgem\s+install\b",
     "Instalação/execução de pacote remoto (postinstall/dlx) proibida"),
    (r"\b(?:npm|pnpm|yarn)\s+publish\b", "Comando de publicação (publish) proibido em ledger"),
    (r"\b(?:pip|twine)\s+upload\b", "Comando de upload de pacote proibido em ledger"),
    (r"\bchmod\s+(?:-R\s+)?777\b", "Permissão insegura 777 detectada"),
    # M9 (banca v13): sinks de pipe além de sh/bash (zsh/fish/dash/python/
    # node/iex) passavam; formas curtas PS e verbos destrutivos extra.
    (r"(?:curl|wget|iwr|irm|invoke-webrequest|invoke-restmethod)\b.*"
     r"\|\s*(?:(?:ba|z|fi|da)?sh|pwsh|powershell|iex|python[\d.]*|node|perl|ruby)\b",
     "Execução remota cega via pipe proibida"),
    (r"\bRemove-Item\b[^|;&]*-(?:r|re|rec|recurse|f|fo|force)\b",
     "Remove-Item recursivo/forçado proibido"),
    (r"\b(?:ri|erase)\b[^|;&]*(?:-Recurse|/s\b)", "Apagamento recursivo proibido"),
    (r"\b(?:Format-Volume|Clear-Disk|vssadmin\s+delete|reg\s+delete|dd\s+\S*of=/dev/)\b",
     "Comando destrutivo de sistema proibido"),
    # A11 (banca v14): powershell -enc/-e e LOLBins de execução remota.
    (r"\b(?:powershell|pwsh)\b[^|;&]*-(?:e|en|ec|ep|enc|encodedcommand)\b",
     "powershell com comando codificado (-enc) proibido"),
    (r"\b(?:mshta|wscript|cscript)\b|\bregsvr32\b[^|;&]*/i:http|\brundll32\b[^|;&]*javascript:",
     "LOLBin de execução remota proibido"),
    (r"\bformat\b\s+[a-zA-Z]:", "Comando de formatação de disco detectado"),
    (r"\brm\b(?=[^|;&]*\s(?:-\w*r|--recursive)\b)(?=[^|;&]*\s(?:-\w*f|--force)\b)",
     "Remoção recursiva forçada (flags separadas) proibida"),
    (r"\bgit\s+reset\b[^|;&]*--hard\b", "git reset --hard destrutivo proibido em ledger"),
    (r"\bgit\s+clean\b[^|;&]*-\w*f", "git clean -f destrutivo proibido em ledger"),
    (r"\bgit\s+push\b[^|;&]*\+", "git push com refspec forçado (+ref) proibido"),
    (r"\bRemove-Item\b[^|;&]*(?:-Recurse|-Force)", "Remove-Item recursivo/forçado proibido"),
    (r"\b(?:rd|rmdir|del)\b[^|;&]*/s\b", "rd/del /s destrutivo proibido"),
    (r"\bgh\s+release\s+(?:create|upload)\b", "gh release (publish) proibido em ledger"),
    (r"\b(?:vercel|netlify|flyctl)\b[^|;&]*(?:--prod|deploy)\b", "Deploy para produção proibido em ledger"),
    (r"\bdocker\s+push\b", "docker push (publish) proibido em ledger"),
]

# Resolução real de lifecycle npm (anti-TOCTOU): `npm test` não é string cega —
# o pipeline executa pretest -> test -> posttest, e `npm run X` expande preX/X/postX.
# A5 (banca v12): args/flags após o script NÃO podem pular a expansão —
# `npm test -- --runInBand`/`npm run test -s` rodam pretest/posttest de verdade.
# H4 (banca v13): flags ANTES do script (`npm -s test`, `npm --prefix x test`)
# viravam o nome capturado e a expansão sumia; `npm run build.prod` falhava o
# regex inteiro; `npm.cmd` não era reconhecido como runner.
_NPM_CMD_RE = re.compile(
    r"^\s*(?:npm|pnpm|yarn|bun)(?:\.(?:cmd|exe|bat|com|ps1))?"
    r"\s+(?:-\S+\s+)*(?:run\s+)?([^\s]+)(?:\s|$)", re.IGNORECASE)
_NPM_RUN_RE = re.compile(
    r"(?:npm|pnpm|yarn|bun)(?:\.(?:cmd|exe|bat|com|ps1))?\s+"
    r"(?:-\S+\s+)*(?:run\s+)?([^\s]+)", re.IGNORECASE)
# A5 (banca v14): flag COM argumento separado (`--prefix . test`,
# `-w pkg test`) — regex comia o flag e capturava o ARGUMENTO como script,
# escondendo o lifecycle da denylist.
_NPM_FLAGS_TAKING_ARG = {
    "--prefix", "-w", "--workspace", "--cache", "--userconfig",
    "--location", "--loglevel", "--registry", "-C", "--cwd",
}


def _npm_preamble(cmd: str) -> tuple[str, list[str]] | None:
    """Desmonta prefixos VAR=, `sh -c`, wrappers e `cmd /c`; devolve
    (runner, args) com args = tokens APÓS o executável npm-family.
    None quando o comando principal não é npm-family."""
    toks = cmd.strip().split()
    # banca-v18 (rev B-F9): `VAR=1 npm test` — assignments POSIX no início
    # do comando não são wrappers e escondiam o runner; e `sh -c "npm t"`
    # carrega o lifecycle dentro do payload. Desmonta ambos antes.
    while toks and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=\S*", toks[0]):
        toks.pop(0)
    if (len(toks) >= 3 and toks[0].lower() in ("sh", "bash", "zsh", "dash",
                                             "ksh")):
        # banca-v19 (rev FV-5): `toks[1] == "-c"` exato evadia flags
        # empacotadas (`bash -lc`, `sh -ec`, `sh -xc` — forma canônica em
        # CI) e flags antes do -c (`sh -e -c`). Anda os flags até o
        # `-…c` e desmonta o payload a partir dali.
        i = 1
        while (i < len(toks) and toks[i].startswith("-")
               and not re.fullmatch(r"-[a-z]*c", toks[i])):
            i += 1
        if (i + 1 < len(toks)
                and re.fullmatch(r"-[a-z]*c", toks[i])):
            # O payload pode ter sido fragmentado pelo split externo
            # (`sh -c "npm test"` → ['"npm','test"']) — rejunta o rabo
            # inteiro e tira as aspas de borda antes de re-tokenizar.
            payload = " ".join(toks[i + 1:]).strip()
            payload = payload.strip('"').strip("'")
            toks = payload.split()
            while toks and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=\S*", toks[0]):
                toks.pop(0)
    # A5 (banca v16): wrappers escondiam o runner — `env npm test`,
    # `sudo npm install`, `nice -n5 npm t`, `timeout 10 npm run x`,
    # `cmd /c npm t` devolviam None e os hooks ficavam invisíveis.
    _WRAPPERS = {"env", "sudo", "doas", "nice", "nohup", "timeout", "time"}
    # BANCA-B3 (+revisão cega): flag→arg POR WRAPPER — tabela genérica comia
    # o runner: `sudo -n`/`doas -n`/`sudo -s`/`time -v` são flags SEM arg.
    _WRAP_FLAG_ARG = {
        "timeout": {"-s", "-k", "--signal", "--kill-after"},
        "nice": {"-n", "--adjustment"},
        "sudo": {"-u", "-g", "-h", "-p", "-t", "--user", "--group"},
        "doas": {"-u"},
        "env": {"-u", "--unset", "-C", "--chdir"},
        "time": {"-o", "--output"},
        "nohup": set(),
    }
    # BANCA-B3: arg posicional do wrapper (`timeout 10 npm t` — a duração
    # não é flag nem VAR=val e engolvia o nome do runner real).
    _WRAP_POS_ARGS = {"timeout": 1}
    while toks and toks[0].lower() in _WRAPPERS:
        _w = toks.pop(0).lower()
        while toks and (toks[0].startswith("-") or "=" in toks[0]):
            _wf = toks.pop(0)
            if (_wf in _WRAP_FLAG_ARG.get(_w, set()) and toks
                    and not toks[0].startswith("-")):
                toks.pop(0)  # argumento separado da flag do wrapper
        for _ in range(_WRAP_POS_ARGS.get(_w, 0)):
            if toks:
                toks.pop(0)  # arg posicional (ex.: duração do timeout)
    if len(toks) >= 2 and toks[0].lower() in ("cmd", "cmd.exe") and toks[1] == "/c":
        toks = toks[2:]
    if not toks or not re.fullmatch(
            r"(?:npm|pnpm|yarn|bun)(?:\.(?:cmd|exe|bat|com|ps1))?",
            toks[0], re.IGNORECASE):
        return None
    runner = re.sub(r"\.(?:cmd|exe|bat|com|ps1)$", "", toks[0].lower())
    return runner, toks[1:]


def _npm_script_name(cmd: str) -> str | None:
    """Extrai o nome do script npm via tokenizer — pula runner, flags e os
    argumentos das flags que tomam valor separado."""
    pre = _npm_preamble(cmd)
    if pre is None:
        return None
    _runner, toks = pre
    def _skip_flags(t: list) -> None:
        while t and t[0].startswith("-"):
            flag = t.pop(0)
            if flag in _NPM_FLAGS_TAKING_ARG and t:
                t.pop(0)  # argumento separado da flag
    _skip_flags(toks)
    if toks and toks[0] in ("run", "run-script", "rum"):
        toks.pop(0)
        # M2 (banca v15): `npm run -s build` — flags também depois de 'run'.
        _skip_flags(toks)
    script = toks[0] if toks else None
    # A5 (banca v16): aliases executam o lifecycle do nome REAL —
    # `npm t` roda pretest/test/posttest, `npm i`/`npm ci`/`npm add` rodam
    # preinstall/install/postinstall. Devolve o nome canônico.
    _ALIAS = {"t": "test", "tst": "test",
              "i": "install", "add": "install", "in": "install",
              "ins": "install", "inst": "install", "insta": "install",
              "instal": "install", "isntall": "install", "ci": "install",
              "cit": "install", "it": "install"}
    if script is not None:
        script = _ALIAS.get(script.lower(), script)
    return script


# Flags que redirecionam o lifecycle para OUTRO package.json — `npm
# --prefix sub test`/`pnpm -C sub t`/`yarn --cwd sub test` rodam os hooks de
# sub/package.json; expandir os da RAIZ auditava o arquivo errado e deixava
# o pretest hostil do sub invisível à denylist.
_NPM_DIR_FLAGS = {"--prefix", "-C", "--cwd", "--dir"}
_NPM_WS_FLAGS = {"-w", "--workspace"}


def _npm_dir_redirect(cmd: str) -> tuple[str | None, str | None]:
    """(dir_flag_arg, workspace_name) de um comando npm-family — indireções
    que mudam o package.json cujos hooks rodam. Para em '--': o rabo é argv
    do script, não flag do runner."""
    pre = _npm_preamble(cmd)
    if pre is None:
        return None, None
    runner, toks = pre
    dir_arg: str | None = None
    ws: str | None = None
    i = 0
    while i < len(toks):
        t = toks[i]
        if t == "--":
            break
        if t.startswith("--") and "=" in t:
            k, _, v = t.partition("=")
            if k in _NPM_DIR_FLAGS:
                dir_arg = v
            elif k in _NPM_WS_FLAGS:
                ws = v
            i += 1
            continue
        if t in _NPM_DIR_FLAGS:
            if i + 1 < len(toks):
                dir_arg = toks[i + 1]
            i += 2
            continue
        if t in _NPM_WS_FLAGS:
            # pnpm/bun: '-w' é booleano (workspace-ROOT, sem argumento) —
            # tratá-lo como nome deslocaria o scan e falso-flaggearia
            # `pnpm -w test`. npm/yarn: '-w <nome>' leva workspace.
            if runner in ("npm", "yarn") and i + 1 < len(toks):
                ws = toks[i + 1]
                i += 2
                continue
            i += 1
            continue
        i += 1
    return dir_arg, ws


def _resolve_lifecycle_pkg(cmd: str, pkg: dict | None,
                           pkg_dir: Path | None) -> tuple[dict | None, str | None]:
    """Package.json cujos hooks REALMENTE rodam para `cmd`. Com indireção
    (--prefix/-C/--cwd/--dir/-w) resolve o package.json do ALVO. Indireção
    com package.json ilegível vira motivo de erro (fail-closed); '-w' sem
    workspace resolvível é tolerado (pnpm '-w' é booleano e o npm reprova
    na própria execução um workspace inexistente)."""
    dir_arg, ws = _npm_dir_redirect(cmd)
    if dir_arg is None and ws is None:
        return pkg, None
    if pkg_dir is None:
        return pkg, ("indireção de lifecycle (--prefix/-C/--cwd/--dir/-w) "
                     "sem package.json-base para resolver")
    if dir_arg is not None:
        cand = Path(dir_arg)
        if not cand.is_absolute():
            cand = Path(pkg_dir) / cand
        try:
            data = json.loads((cand / "package.json").read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("package.json não é objeto")
            return data, None
        except (OSError, ValueError):
            return pkg, (f"lifecycle não auditável: '{dir_arg}' não resolve "
                         "um package.json legível")
    # '-w <nome>': o workspace mora nos globs 'workspaces' do package.json raiz.
    pats = (pkg or {}).get("workspaces")
    if isinstance(pats, dict):
        pats = pats.get("packages")
    if isinstance(pats, list):
        for pat in pats:
            for d in glob.glob(str(Path(pkg_dir) / str(pat))):
                try:
                    data = json.loads(
                        (Path(d) / "package.json").read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if isinstance(data, dict) and data.get("name") == ws:
                    return data, None
    return pkg, None


# M8 (banca v13): shapes de teste fora do regex declaravam testes sem nenhum
# registro exigido — cobre `npm run test`, runners via npx/deno/dotnet/ctest.
_TEST_CMD_RE = re.compile(
    r"\b(?:pytest|py\.test|tox|nox|jest|vitest|mocha|unittest|playwright|"
    r"cargo\s+test|go\s+test|ctest|dotnet\s+test|deno\s+test|"
    # DS-1: runners que o ledger aceitava como saída mas o classificador
    # não reconhecia — `make test`/`rspec`/`phpunit`/`mvn`/`gradle`/`sbt`/`mix`.
    r"make\s+(?:test|tests|check)\b|rspec\b|phpunit\b|"
    r"mvn(?:w)?\s+(?:test|verify)\b|gradle(?:w)?\s+test\b|sbt\s+test\b|"
    r"mix\s+test\b|"
    r"node(?:js)?(?:\.(?:exe|cmd|bat|com))?\s+(?:-\S+\s+)*--test(?![-\w])|"
    r"(?:npm|pnpm|yarn|bun)(?:\.(?:cmd|exe|bat|com|ps1))?\s+"
    # F1 (opus v15): `\S*test\S*` casava 'latest'/'attest'/'pretest' — script
    # token exige prefixo 'test'/'t' (mesma borda do is_test_cmd).
    r"(?:(?:-\S+\s+)*(?:run\s+)?)(?:t|test(?:[.:_/-]\S*)?|teste\w*)\b|"
    r"npx\s+(?:jest|vitest|mocha|playwright|cypress))\b",
    re.IGNORECASE,
)


# PT-01: flags cujo argumento é CÓDIGO AVALIADO — flag, payload e argv nunca
# são um comando executável; um `pytest` ali dentro mintava crédito falso.
_EVAL_FLAG = {"python": {"-c"}, "py": {"-c"},
              "node": {"-e", "-p", "--eval"},
              "ruby": {"-e"}, "perl": {"-e"}, "php": {"-r"}}
_INTERP_RE = re.compile(
    r"(python[\d.]*|py(?:-\d(?:\.\d+)?)?|node(?:js)?|ruby|perl|php)(?:\.(?:exe|cmd|bat|com))?",
    re.IGNORECASE)
# Shells (`sh -c`, `cmd /c`, `pwsh -Command`) NÃO estão aqui de propósito:
# a string deles É o comando executado — mascará-la apagaria `sh -c 'pytest'`.
# Passthrough de saída: `echo "pytest; 10 passed"` nunca EXECUTA nada — os
# argumentos são só texto; mascarados até o próximo separador.
_PASSTHRU_RE = re.compile(
    r"(?:echo|printf|print|write-output)(?:\.(?:exe|cmd|bat|com))?",
    re.IGNORECASE)


def _interp_kind(tok: str) -> str | None:
    m = _INTERP_RE.fullmatch(tok)
    if not m:
        return None
    base = m.group(1).lower()
    if base == "nodejs":
        return "node"
    return "py" if base.startswith("py") and not base.startswith("python") else base.rstrip("0123456789.")


def _strip_interp_argv(full_cmd: str) -> str:
    """Remove payload/argv pós-entry-point de invocações de interpretador.

    `python -c "print('1 passed')" -m pytest` minta crédito porque o detector
    via o token `pytest` — mas após `-c <code>` (ou um script path, ou uma
    flag eval de node/ruby/perl/php) tudo é sys.argv, NUNCA executado.
    `-m <mod>` é exceção: o módulo É o runner real e fica visível. Tokens de
    um segundo comando (`&& pytest`) continuam visíveis."""
    try:
        toks = shlex.split(full_cmd)
    except ValueError:
        toks = full_cmd.split()
    if "\\" in full_cmd:
        # shlex POSIX devora '\' fora de aspas: `C:\Python312\python.exe`
        # virava `C:Python312python.exe` e o basename não casava — re-tokeniza
        # preservando barras e remove as aspas literais que posix=False
        # deixa presas aos tokens.
        try:
            toks = [
                t[1:-1] if len(t) >= 2 and t[0] == t[-1] and t[0] in "\"'"
                else t
                for t in shlex.split(full_cmd, posix=False)]
        except ValueError:
            pass
    out: list[str] = []
    i = 0
    while i < len(toks):
        # R2-PT-01: `henke exec` normaliza o interpretador para caminho
        # absoluto (C:\...\python.exe) — o fullmatch no token inteiro não o
        # reconhecia e o `-m pytest` pós-`-c` voltava a mintar crédito.
        # Compara sempre pelo basename (sep `\` e `/` — o exec_log pode ter
        # sido gravado em outro SO).
        base_tok = toks[i].rsplit("\\", 1)[-1].rsplit("/", 1)[-1]
        kind = _interp_kind(base_tok)
        if kind is None:
            if _PASSTHRU_RE.fullmatch(base_tok):
                i += 1
                while (i < len(toks)
                       and toks[i] not in ("&&", "||", ";", "|")):
                    i += 1
                continue
            out.append(toks[i])
            i += 1
            continue
        j = i + 1
        keep_until = j  # tokens toks[i:keep_until] permanecem visíveis
        node_test_end: int | None = None
        hit_eval = False
        while j < len(toks):
            f = toks[j]
            if f == "-":
                # `python -` (idem py/node/ruby/perl/php): o programa vem do
                # STDIN — o que segue é sys.argv do script, nunca runner.
                # Sem isto, `python - -m pytest` deixava '-m pytest' visível
                # e mintava crédito para um programa arbitrário do stdin.
                j += 1
                keep_until = j
                hit_eval = True
                break
            if f in _EVAL_FLAG.get(kind, set()):
                j += 2  # flag eval + payload: some tudo (flag, código, argv)
                keep_until = i + 1
                hit_eval = True
                break
            if kind in ("python", "py") and f == "-m":
                j += 2  # -m <mod>: o módulo É o runner — permanece visível
                keep_until = j
                break
            if kind == "node" and f == "--test":
                j += 1
                node_test_end = j
                continue
            if f in ("-W", "-X"):
                j += 2
                continue
            if f.startswith("-"):
                j += 1
                continue
            j += 1  # script path permanece (padrão `python tests/x.py`)
            keep_until = j
            break
        if not hit_eval and node_test_end is not None and keep_until < node_test_end:
            keep_until = node_test_end
        out.extend(toks[i:keep_until])
        k = j
        while k < len(toks) and toks[k] not in ("&&", "||", ";", "|"):
            k += 1
        i = k
    return " ".join(out)


def is_test_cmd(full_cmd: str) -> bool:
    """Detecta comando de teste com word-boundary (não confunde 'echo contest' com teste)."""
    full_cmd = _strip_interp_argv(full_cmd)
    if _TEST_CMD_RE.search(full_cmd):
        return True
    # A5 (banca v14): `npm -w pkg test`/`npm t` — script resolvido via
    # tokenizer (regex não cobria flag+arg nem o alias `t`).
    # A1 (banca v15): 'latest'/'attest'/'pretest' casavam como script-teste —
    # borda estrita: t|test|test:NOME|teste* prefixo de token.
    script = _npm_script_name(full_cmd)
    if script is not None:
        return bool(re.fullmatch(r"t|test(?:[.:_/-].*)?|teste\w*", script))
    # ava/tape como EXECUTÁVEL (1º token) + `python tests/x.py`/`test_*.py`/
    # `*_test.py` (henke_cli aceita — A2 v15: divergência = wedge).
    toks = full_cmd.strip().split()
    if toks and toks[0].lower() in ("ava", "tape"):
        return True
    # banca-v20 (F2b): `python tests/forged_runner.py` ganhava crédito de
    # teste só por morar em tests/ — exige basename de arquivo-teste ou
    # runner real via -m (pytest/unittest), suportando python.exe / paths Windows.
    return bool(re.search(
        r"(?:^|[\s\\/\"'])(?:python[\d.]*|py)(?:\.(?:exe|cmd|bat|com))?\s+"
        r"(?:-\S+\s+)*(?:-m\s+(?:pytest|unittest)\b|"
        r"tests?[\\/](?:[^\s\\/]*[\\/])*(?:test_\w*|\w+_test)\.py|"
        r"(?:[^\s\\/]*[\\/])*(?:test_\w+|\w+_test)\.py)",
        full_cmd, re.IGNORECASE))


def resolve_npm_lifecycle(cmd: str, pkg: dict) -> list[tuple[str, str]]:
    """Resolve o grafo de hooks npm em ordem de execução: [(hook, corpo), ...].
    `npm test`/`pnpm test`/`yarn test` -> pretest/test/posttest;
    `npm run X` -> preX/X/postX. Expansão transitiva de `npm run Y` nos corpos,
    com guarda de ciclo e profundidade máxima 8."""
    scripts = (pkg or {}).get("scripts")
    script_name = _npm_script_name(cmd)
    if script_name is None or not isinstance(scripts, dict):
        return []
    chain: list[tuple[str, str]] = []
    visited: set[str] = set()

    def expand(name: str, depth: int) -> None:
        if name in visited or depth > 8:
            return
        visited.add(name)
        for hook in (f"pre{name}", name, f"post{name}"):
            body = scripts.get(hook)
            if not isinstance(body, str):
                continue
            chain.append((hook, body))
            for sub in _NPM_RUN_RE.findall(body):
                if sub != hook:
                    expand(sub, depth + 1)

    expand(script_name, 0)
    return chain


def _full_command_str(entry: dict) -> str:
    cmd = entry.get("cmd", "")
    cmd_s = str(cmd).strip()
    args_list = entry.get("args", [])
    if isinstance(args_list, str) and args_list.strip():
        arg_s = args_list.strip()
        return cmd_s if cmd_s == arg_s else f"{cmd_s} {arg_s}".strip()
    if isinstance(args_list, list) and args_list:
        joined = " ".join(str(a) for a in args_list).strip()
        if cmd_s == joined or (
            len(args_list) >= 1 and cmd_s.split() == [str(a) for a in args_list]
        ):
            return cmd_s
        return f"{cmd_s} {joined}".strip()
    if args_list:
        return f"{cmd_s} {json.dumps(args_list, ensure_ascii=False, default=str)}".strip()
    return cmd_s


def _record_canon_key(rec: dict) -> tuple[str, tuple[str, ...], str]:
    cwd_s = os.path.normcase(str(rec.get("cwd") or ""))
    argv_r = rec.get("argv_resolvido")
    if isinstance(argv_r, list) and argv_r:
        return ("argv", (os.path.normcase(str(argv_r[0])), *(str(x) for x in argv_r[1:])), cwd_s)
    cmd_s = str(rec.get("cmd") or "").strip()
    return ("cmd", tuple(cmd_s.split()), cwd_s)


# r4-A: campos de custódia do PROTOCOLO §6 (contexto de replay) que precisam
# estar dentro do entry_hash e bater entre ledger e exec_log.
_CTX_FIELDS = ("args", "cwd", "shell", "executavel_resolvido",
               "argv_resolvido", "snapshot")


def _verify_ctx_snapshot(rec: dict) -> bool:
    """Verifica criptograficamente snapshot == sha256(json({argv_resolvido, cwd, executavel_resolvido}))."""
    snap = rec.get("snapshot")
    if not isinstance(snap, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", snap):
        return False
    expected = hashlib.sha256(
        json.dumps(
            {
                "argv_resolvido": rec.get("argv_resolvido"),
                "cwd": rec.get("cwd"),
                "executavel_resolvido": rec.get("executavel_resolvido"),
            },
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()
    return snap.lower() == expected.lower()


def _load_rs_custody_mod():
    import importlib.util as _ilu2
    _pkg_dir = Path(__file__).resolve().parent
    if str(_pkg_dir.parent) not in sys.path:
        sys.path.insert(0, str(_pkg_dir.parent))
    _rs_spec = _ilu2.spec_from_file_location(
        "henke_rs_custody_anchor", _pkg_dir / "rs_custody.py"
    )
    if _rs_spec and _rs_spec.loader:
        _rs_tip = _ilu2.module_from_spec(_rs_spec)
        _rs_spec.loader.exec_module(_rs_tip)
        return _rs_tip
    return None


def verify_log_chain(
    log_p: Path,
    *,
    repo_root: Path | None = None,
    state_root: Path | None = None,
    allow_unanchored_append: bool = False,
) -> tuple[list[str], str | None]:
    """Verifica a cadeia de hashes do exec_log, selo v2 e a âncora local da ponta."""
    log_p = Path(log_p)
    if not log_p.is_file():
        return [f"UNVERIFIED_EXECUTION_EVIDENCE: arquivo de log '{log_p}' inexistente."], None
    raw_info = _read_log_raw_and_indexed(log_p)
    if raw_info is None:
        return [f"UNVERIFIED_EXECUTION_EVIDENCE: falha ao ler '{log_p}'."], None
    raw_bytes, indexed_lines = raw_info
    if not indexed_lines:
        return [f"UNVERIFIED_EXECUTION_EVIDENCE: '{log_p}' está vazio."], None
    raw_lines = [ln for ln, _ in indexed_lines]
    line_offsets = [off for _, off in indexed_lines]
    errors, last, _recs = _verify_log_chain_core(
        raw_lines,
        log_p,
        repo_root=repo_root,
        state_root=state_root,
        raw_bytes=raw_bytes,
        line_offsets=line_offsets,
        allow_unanchored_append=allow_unanchored_append,
    )
    return errors, last


def _read_log_raw_and_indexed(log_p: Path) -> tuple[bytes, list[tuple[str, int]]] | None:
    try:
        raw_bytes = log_p.read_bytes()
        indexed: list[tuple[str, int]] = []
        pos = 0
        for chunk in raw_bytes.splitlines(keepends=True):
            pos += len(chunk)
            text = chunk.decode("utf-8").strip()
            if text:
                indexed.append((text, pos))
        return raw_bytes, indexed
    except Exception:
        return None


def _read_log_lines(log_p: Path) -> list[str] | None:
    res = _read_log_raw_and_indexed(log_p)
    if res is None:
        return None
    return [ln for ln, _ in res[1]]


def inspect_exec_log_for_v2_seal(
    log_p: Path,
    *,
    repo_root: Path | None = None,
    state_root: Path | None = None,
) -> dict:
    """Inspeciona um `exec_log.jsonl` para selagem v2 sem modificar bytes nem exigir selo prévio."""
    log_p = Path(log_p)
    if not log_p.is_file():
        return {"errors": [f"exec_log inexistente: '{log_p}'"], "has_v2_ctx": False}
    raw_info = _read_log_raw_and_indexed(log_p)
    if raw_info is None:
        return {"errors": [f"falha ao ler exec_log em '{log_p}'"], "has_v2_ctx": False}
    raw_bytes, indexed_lines = raw_info
    if not indexed_lines:
        return {"errors": [f"exec_log '{log_p}' está vazio"], "has_v2_ctx": False}

    raw_lines = [ln for ln, _ in indexed_lines]
    line_offsets = [off for _, off in indexed_lines]
    parsed_meta: list[dict] = []
    errors: list[str] = []
    last_ehash: str | None = None
    has_v2_ctx = False

    for idx, line in enumerate(raw_lines, 1):
        try:
            rec = json.loads(line)
        except Exception:
            errors.append(f"UNVERIFIED_EXECUTION_EVIDENCE: JSON malformado na linha {idx} de '{log_p.name}'.")
            continue
        if not isinstance(rec, dict):
            errors.append(f"UNVERIFIED_EXECUTION_EVIDENCE: linha {idx} de '{log_p.name}' não é objeto JSON.")
            continue
        cmd_r = str(rec.get("cmd", "")).strip()
        exit_r = rec.get("exit", rec.get("exit_code", 0))
        tests_r = rec.get("testes_descobertos", 0)
        sha_r = str(rec.get("stdout_sha256", "")).strip()
        prev_r = str(rec.get("prev_hash", "")).strip()
        ehash_r = str(rec.get("entry_hash", "")).strip()
        if not re.fullmatch(r"[0-9a-fA-F]{64}", sha_r):
            errors.append(f"UNVERIFIED_EXECUTION_EVIDENCE: stdout_sha256 inválido na linha {idx} de '{log_p.name}'.")
            continue
        if not isinstance(exit_r, int) or isinstance(exit_r, bool):
            errors.append(f"UNVERIFIED_EXECUTION_EVIDENCE: exit não-inteiro na linha {idx} de '{log_p.name}'.")
            continue
        if idx == 1 and prev_r != "0" * 64:
            errors.append(f"UNVERIFIED_EXECUTION_EVIDENCE: prev_hash de gênese inválido na linha 1 de '{log_p.name}'.")
            continue
        if idx > 1 and (not prev_r or (last_ehash and prev_r != last_ehash)):
            errors.append(f"UNVERIFIED_EXECUTION_EVIDENCE: quebra de encadeamento prev_hash na linha {idx} de '{log_p.name}'.")
            continue
        if not ehash_r:
            errors.append(f"UNVERIFIED_EXECUTION_EVIDENCE: entry_hash ausente na linha {idx} de '{log_p.name}'.")
            continue
        passed_r = rec.get("testes_passados")
        reason_r = rec.get("evidence_reason")
        cand_pipe = hashlib.sha256(f"{prev_r}|{cmd_r}|{exit_r}|{tests_r}|{sha_r}".encode("utf-8")).hexdigest()
        cand_pipe_v2 = hashlib.sha256(
            f"{prev_r}|{cmd_r}|{exit_r}|{tests_r}|{passed_r}|{sha_r}|{reason_r}".encode("utf-8")
        ).hexdigest()
        body_no_ehash = {k: v for k, v in rec.items() if k != "entry_hash"}
        cand_json1 = hashlib.sha256(json.dumps(body_no_ehash, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
        cand_json2 = hashlib.sha256(json.dumps(body_no_ehash, sort_keys=True).encode("utf-8")).hexdigest()
        _has_decision = "testes_passados" in rec or "evidence_reason" in rec
        _has_ctx = any(k in rec for k in _CTX_FIELDS)
        _is_json = ehash_r in (cand_json1, cand_json2)
        _is_v2_ctx = _has_ctx and ehash_r in (cand_pipe, cand_pipe_v2) and not _is_json
        _covers = _is_json or (_has_decision and not _has_ctx and ehash_r == cand_pipe_v2)
        _legacy = not _has_decision and not _has_ctx and ehash_r == cand_pipe
        if not (_covers or _legacy or _is_v2_ctx):
            errors.append(f"UNVERIFIED_EXECUTION_EVIDENCE: entry_hash inválido na linha {idx} de '{log_p.name}'.")
            continue
        if _has_ctx and "snapshot" in rec and not _verify_ctx_snapshot(rec):
            errors.append(f"UNVERIFIED_EXECUTION_EVIDENCE: snapshot criptográfico inválido na linha {idx} de '{log_p.name}'.")
            continue
        if _is_v2_ctx:
            has_v2_ctx = True
        last_ehash = ehash_r
        parsed_meta.append(rec)

    eff_state = Path(state_root).resolve() if state_root is not None else log_p.resolve().parent
    eff_repo: Path | None = None
    if repo_root is not None:
        eff_repo = Path(repo_root).resolve()
    elif log_p.parent.name == ".henke":
        eff_repo = log_p.parent.parent.resolve()
    elif parsed_meta:
        cwds = {str(r["cwd"]) for r in parsed_meta if isinstance(r.get("cwd"), str) and r["cwd"].strip()}
        if len(cwds) == 1:
            cand_repo = Path(next(iter(cwds)))
            if cand_repo.exists():
                eff_repo = cand_repo.resolve()

    prefix_bytes = line_offsets[-1]
    prefix_sha256 = hashlib.sha256(raw_bytes[:prefix_bytes]).hexdigest()
    return {
        "errors": errors,
        "has_v2_ctx": has_v2_ctx,
        "sealed_lines": len(raw_lines),
        "prefix_bytes": prefix_bytes,
        "prefix_sha256": prefix_sha256,
        "sealed_tip": last_ehash,
        "eff_repo": eff_repo,
        "eff_state": eff_state,
    }


def _verify_log_chain_core(
    raw_lines: list[str],
    log_p: Path,
    *,
    repo_root: Path | None = None,
    state_root: Path | None = None,
    raw_bytes: bytes | None = None,
    line_offsets: list[int] | None = None,
    allow_unanchored_append: bool = False,
) -> tuple[list[str], str | None, list[dict]]:
    """Núcleo compartilhado: cadeia+selo_v2+âncora+registros válidos sobre UMA leitura."""
    errors: list[str] = []
    verified_records: list[dict] = []
    last_ehash: str | None = None
    v2_ctx_candidates: list[tuple[int, int, str, dict, str]] = []
    for idx, line in enumerate(raw_lines, 1):
        try:
            rec = json.loads(line)
        except Exception:
            errors.append(f"UNVERIFIED_EXECUTION_EVIDENCE: JSON malformado na linha {idx} de '{log_p.name}'.")
            continue
        if not isinstance(rec, dict):
            errors.append(f"UNVERIFIED_EXECUTION_EVIDENCE: linha {idx} de '{log_p.name}' não é objeto JSON.")
            continue

        cmd_r = str(rec.get("cmd", "")).strip()
        exit_r = rec.get("exit", rec.get("exit_code", 0))
        tests_r = rec.get("testes_descobertos", 0)
        sha_r = str(rec.get("stdout_sha256", "")).strip()
        prev_r = str(rec.get("prev_hash", "")).strip()
        ehash_r = str(rec.get("entry_hash", "")).strip()

        if not re.fullmatch(r"[0-9a-fA-F]{64}", sha_r):
            errors.append(f"UNVERIFIED_EXECUTION_EVIDENCE: stdout_sha256 inválido na linha {idx} de '{log_p.name}'.")
            continue

        if not isinstance(exit_r, int) or isinstance(exit_r, bool):
            errors.append(f"UNVERIFIED_EXECUTION_EVIDENCE: exit não-inteiro na linha {idx} de '{log_p.name}'.")
            continue

        if idx == 1 and prev_r != "0" * 64:
            errors.append(
                f"UNVERIFIED_EXECUTION_EVIDENCE: prev_hash de gênese inválido na linha 1 de '{log_p.name}'."
            )
            continue

        if idx > 1 and not prev_r:
            errors.append(f"UNVERIFIED_EXECUTION_EVIDENCE: prev_hash ausente na linha {idx} de '{log_p.name}'.")
            continue

        if idx > 1 and last_ehash and prev_r and prev_r != last_ehash:
            errors.append(
                f"UNVERIFIED_EXECUTION_EVIDENCE: quebra de encadeamento prev_hash na linha {idx} de '{log_p.name}'."
            )
            continue

        if not ehash_r:
            errors.append(f"UNVERIFIED_EXECUTION_EVIDENCE: entry_hash ausente na linha {idx} de '{log_p.name}'.")
            continue

        cand_pipe = hashlib.sha256(
            f"{prev_r}|{cmd_r}|{exit_r}|{tests_r}|{sha_r}".encode("utf-8")
        ).hexdigest()
        passed_r = rec.get("testes_passados")
        reason_r = rec.get("evidence_reason")
        cand_pipe_v2 = hashlib.sha256(
            f"{prev_r}|{cmd_r}|{exit_r}|{tests_r}|{passed_r}|{sha_r}|{reason_r}".encode("utf-8")
        ).hexdigest()
        body_no_ehash = {k: v for k, v in rec.items() if k != "entry_hash"}
        cand_json1 = hashlib.sha256(
            json.dumps(body_no_ehash, sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest()
        cand_json2 = hashlib.sha256(
            json.dumps(body_no_ehash, sort_keys=True).encode("utf-8")
        ).hexdigest()
        _has_decision = "testes_passados" in rec or "evidence_reason" in rec
        _has_ctx = any(k in rec for k in _CTX_FIELDS)
        _is_json = ehash_r in (cand_json1, cand_json2)
        _covers = _is_json or (
            _has_decision and not _has_ctx and ehash_r == cand_pipe_v2)
        _legacy = not _has_decision and not _has_ctx and ehash_r == cand_pipe
        _is_v2_ctx = _has_ctx and ehash_r in (cand_pipe, cand_pipe_v2) and not _is_json

        if not (_covers or _legacy):
            if _is_v2_ctx:
                line_end = line_offsets[idx - 1] if (line_offsets and idx - 1 < len(line_offsets)) else -1
                vrec = {
                    "_seq_idx": len(verified_records),
                    "entry_hash": ehash_r,
                    "cmd": cmd_r,
                    "exit": exit_r,
                    "testes_descobertos": tests_r,
                    "testes_passados": passed_r,
                    "stdout_sha256": sha_r,
                    **{k: rec[k] for k in _CTX_FIELDS if k in rec},
                }
                v2_ctx_candidates.append((idx, line_end, ehash_r, rec, vrec))
                last_ehash = ehash_r
                verified_records.append(vrec)
                continue
            elif _has_decision and ehash_r == cand_pipe:
                errors.append(
                    f"UNVERIFIED_EXECUTION_EVIDENCE: linha {idx} de '{log_p.name}' "
                    "usa cadeia v1 (campos de decisão não autenticados) — "
                    "regenere o exec_log apagando o arquivo e a âncora "
                    "exec-tips correspondente."
                )
            else:
                errors.append(
                    f"UNVERIFIED_EXECUTION_EVIDENCE: entry_hash adulterado na linha {idx} de '{log_p.name}'."
                )
            continue

        last_ehash = ehash_r
        verified_records.append({
            "_seq_idx": len(verified_records),
            "entry_hash": ehash_r,
            "cmd": cmd_r,
            "exit": exit_r,
            "testes_descobertos": tests_r,
            "testes_passados": passed_r,
            "stdout_sha256": sha_r,
            **{k: rec[k] for k in (*_CTX_FIELDS, "code_snapshot_sha256") if k in rec},
        })

    eff_state = Path(state_root).resolve() if state_root is not None else log_p.resolve().parent
    eff_repo: Path | None = None
    if repo_root is not None:
        eff_repo = Path(repo_root).resolve()
    elif log_p.parent.name == ".henke":
        eff_repo = log_p.parent.parent.resolve()
    elif verified_records:
        cwds = {str(r["cwd"]) for r in verified_records if isinstance(r.get("cwd"), str) and r["cwd"].strip()}
        if len(cwds) == 1:
            cand_repo = Path(next(iter(cwds)))
            if cand_repo.exists():
                eff_repo = cand_repo.resolve()

    _rs_tip = _load_rs_custody_mod()
    _unanchored_sealed_tail = False
    if v2_ctx_candidates:
        seal = (
            _rs_tip.load_v2_seal(eff_repo, state_root=eff_state)
            if (_rs_tip is not None and eff_repo is not None)
            else None
        )
        seal_valid_bytes = False
        if seal is not None and raw_bytes is not None and line_offsets is not None:
            k_lines = int(seal["sealed_lines"])
            p_bytes = int(seal["prefix_bytes"])
            if (
                1 <= k_lines <= len(line_offsets)
                and len(raw_bytes) >= p_bytes
                and line_offsets[k_lines - 1] == p_bytes
                and hashlib.sha256(raw_bytes[:p_bytes]).hexdigest().lower() == str(seal["prefix_sha256"]).lower()
            ):
                seal_valid_bytes = True

        bad_v2_idxs: set[int] = set()
        if seal is None:
            for c_idx, _off, _eh, _rec, _vrec in v2_ctx_candidates:
                errors.append(
                    f"UNVERIFIED_EXECUTION_EVIDENCE: linha {c_idx} de '{log_p.name}' "
                    "usa cadeia v2 (args/cwd/snapshot não autenticados) — "
                    "regenere o exec_log apagando o arquivo e a âncora "
                    "exec-tips correspondente."
                )
                bad_v2_idxs.add(id(_vrec))
        elif not seal_valid_bytes:
            errors.append(
                "UNVERIFIED_EXECUTION_EVIDENCE: selo v2 diverge dos bytes reais ou do prefixo selado de "
                f"'{log_p.name}' — histórico v2 adulterado ou truncado."
            )
            for _c_idx, _off, _eh, _rec, _vrec in v2_ctx_candidates:
                bad_v2_idxs.add(id(_vrec))
        else:
            k_lines = int(seal["sealed_lines"])
            boundary_ehash: str | None = None
            for c_idx, _off, c_eh, c_rec, _vrec in v2_ctx_candidates:
                if c_idx > k_lines:
                    errors.append(
                        f"UNVERIFIED_EXECUTION_EVIDENCE: linha {c_idx} após fronteira selada ({k_lines}) "
                        f"usa cadeia v2 — novas linhas exigem formato v3."
                    )
                    bad_v2_idxs.add(id(_vrec))
                    continue
                if "snapshot" in c_rec and not _verify_ctx_snapshot(c_rec):
                    errors.append(
                        f"UNVERIFIED_EXECUTION_EVIDENCE: snapshot forjado ou divergente na linha {c_idx} de '{log_p.name}'."
                    )
                    bad_v2_idxs.add(id(_vrec))
                    continue
                if c_idx == k_lines:
                    boundary_ehash = c_eh
            # Also handle the boundary if line K happened to be v3/legacy or verify tip when line K is v2
            if boundary_ehash is None and k_lines <= len(verified_records):
                # Look up k_lines-th parsed record entry_hash if not rejected
                if k_lines - 1 < len(verified_records):
                    boundary_ehash = str(verified_records[k_lines - 1].get("entry_hash") or "")
            if boundary_ehash != seal["sealed_tip"]:
                errors.append(
                    f"UNVERIFIED_EXECUTION_EVIDENCE: ponta do prefixo selado (linha {k_lines}) "
                    "diverge de sealed_tip no selo HMAC."
                )
                for _c_idx, _off, _eh, _rec, _vrec in v2_ctx_candidates:
                    bad_v2_idxs.add(id(_vrec))
            if not (seal.get("certified") is True and seal.get("provenance") == "anchored_exec_tip"):
                if seal.get("provenance") == "unanchored_exception_unverified" and allow_unanchored_append:
                    _unanchored_sealed_tail = len(raw_lines) == k_lines
                else:
                    errors.append(
                        "UNVERIFIED_EXECUTION_EVIDENCE: UNANCHORED-HISTORY-EXCEPTION [UNVERIFIED] — "
                        f"prefixo histórico v2 (linhas 1..{k_lines}) selado sem âncora exec-tips "
                        f"(aprovador={seal.get('approver')!r}); certificação proibida."
                    )

        if bad_v2_idxs:
            verified_records = [r for r in verified_records if id(r) not in bad_v2_idxs]
            if len(verified_records) == 0:
                last_ehash = None

    if eff_repo is None and last_ehash:
        errors.append(
            "UNVERIFIED_EXECUTION_EVIDENCE: exec_log fora de '<repo>/.henke/' "
            "— âncora local da ponta não é resolvível (informe --repo), integridade não provada"
        )
    if eff_repo is not None and last_ehash:
        if _rs_tip is None:
            errors.append(
                "UNVERIFIED_EXECUTION_EVIDENCE: módulo rs_custody "
                "indisponível — âncora de ponta não verificada"
            )
        else:
            expected_tip = _rs_tip.load_exec_tip(eff_repo, state_root=eff_state)
            if expected_tip is None:
                if not _unanchored_sealed_tail:
                    errors.append(
                        "UNVERIFIED_EXECUTION_EVIDENCE: exec_log sem âncora local de ponta "
                        "(exec-tips ausente) — log possivelmente plantado."
                    )
            elif expected_tip != last_ehash:
                errors.append(
                    "UNVERIFIED_EXECUTION_EVIDENCE: ponta do exec_log diverge da "
                    "âncora local — cadeia reescrita/truncada."
                )

    return errors, last_ehash, verified_records


def verify_exec_log(
    entries: list[dict],
    exec_log_path: Path,
    *,
    repo_root: Path | None = None,
    state_root: Path | None = None,
) -> list[str]:
    """Verifica a cadeia de hashes de `exec_log.jsonl` e cruza cada comando
    de teste do ledger contra os registros reais executados, barrando stale-pass."""
    log_p = Path(exec_log_path)
    if not log_p.is_file():
        return [f"UNVERIFIED_EXECUTION_EVIDENCE: arquivo de log '{log_p}' inexistente."]
    raw_info = _read_log_raw_and_indexed(log_p)
    if raw_info is None:
        return [f"UNVERIFIED_EXECUTION_EVIDENCE: falha ao ler '{log_p}'."]
    raw_bytes, indexed_lines = raw_info
    if not indexed_lines:
        return [f"UNVERIFIED_EXECUTION_EVIDENCE: '{log_p}' está vazio."]
    raw_lines = [ln for ln, _ in indexed_lines]
    line_offsets = [off for _, off in indexed_lines]
    errors, _last, verified_records = _verify_log_chain_core(
        raw_lines, log_p, repo_root=repo_root, state_root=state_root,
        raw_bytes=raw_bytes, line_offsets=line_offsets,
    )
    all_records = list(verified_records)

    for j, vrec in enumerate(all_records, 1):
        vcmd = str(vrec.get("cmd", ""))
        for pattern, reason in HAZARDOUS_PATTERNS:
            if re.search(pattern, vcmd, flags=re.IGNORECASE):
                errors.append(
                    f"EXEC-LOG-HAZARDOUS: comando #{j} no exec_log viola "
                    f"denylist: '{vcmd[:120]}' ({reason})")
                break

    for i, entry in enumerate(entries, 1):
        if not isinstance(entry, dict):
            continue
        full_cmd = _full_command_str(entry)
        raw_cmd = str(entry.get("cmd", "")).strip()
        if not (is_test_cmd(full_cmd) or "testes_descobertos" in entry or "stdout_sha256" in entry):
            continue
        if not is_test_cmd(full_cmd):
            errors.append(
                f"UNVERIFIED_EXECUTION_EVIDENCE: entrada #{i} declara testes "
                f"mas '{full_cmd}' não é runner de teste reconhecido."
            )
            continue
        e_exit = entry.get("exit", entry.get("exit_code"))
        e_tests = entry.get("testes_descobertos")
        e_passed = entry.get("testes_passados")
        e_sha = entry.get("stdout_sha256")
        e_hash = str(entry.get("entry_hash") or "").strip() or None

        matched_rec: dict | None = None
        for vrec in reversed(verified_records):
            if e_hash is not None and vrec.get("entry_hash") != e_hash:
                continue
            if vrec["cmd"] not in (full_cmd, raw_cmd):
                continue
            if vrec["exit"] != e_exit or vrec["testes_descobertos"] != e_tests:
                continue
            if vrec.get("testes_passados") is not None \
                    and vrec["testes_passados"] != e_passed:
                continue
            if e_sha is not None and vrec["stdout_sha256"] != str(e_sha).strip():
                continue
            if any(k in entry and entry[k] != vrec.get(k) for k in (*_CTX_FIELDS, "code_snapshot_sha256")):
                continue
            matched_rec = vrec
            verified_records.remove(vrec)
            break
        if matched_rec is None:
            errors.append(
                f"UNVERIFIED_EXECUTION_EVIDENCE: entrada #{i} ('{full_cmd}', testes_descobertos={e_tests}) "
                f"sem registro correspondente íntegro em '{log_p.name}'."
            )
            continue

        # Defesa em profundidade (VETO-01): rejeita LEDGER.json antigo (stale-pass)
        # se houver qualquer execução de teste posterior do mesmo comando canônico
        # com falha (exit != 0) ou execução posterior não refletida no ledger.
        idx_matched = int(matched_rec.get("_seq_idx", -1))
        matched_key = _record_canon_key(matched_rec)
        for later in all_records:
            if int(later.get("_seq_idx", -1)) <= idx_matched:
                continue
            same_cmd = (
                _record_canon_key(later) == matched_key
                or (later["cmd"] in (full_cmd, raw_cmd)
                    and os.path.normcase(str(later.get("cwd") or ""))
                    == os.path.normcase(str(matched_rec.get("cwd") or "")))
            )
            if not same_cmd:
                continue
            if later["exit"] != 0 or later in verified_records:
                errors.append(
                    f"UNVERIFIED_EXECUTION_EVIDENCE: entrada #{i} ('{full_cmd}') obsoleta — "
                    f"execução posterior do mesmo comando em '{log_p.name}' registrou "
                    f"exit={later['exit']} (stale-pass / replay bloqueado)."
                )
                break

    return errors


def audit_ledger_content(ledger_data: list[dict], allow_zero_tests: bool = False,
                         pkg: dict | None = None, exec_log_path: Path | None = None,
                         require_exec_log: bool = False,
                         pkg_dir: Path | None = None,
                         repo_root: Path | None = None,
                         state_root: Path | None = None) -> tuple[bool, list[str], int]:
    errors = []
    total_tests_discovered = 0

    if not isinstance(ledger_data, list):
        return False, ["Formato do ledger inválido: esperado array/lista JSON de comandos."], 0

    if len(ledger_data) == 0:
        return False, ["Ledger vazio: nenhuma evidência de execução física foi gravada."], 0

    for i, entry in enumerate(ledger_data, 1):
        if not isinstance(entry, dict):
            errors.append(f"Entrada #{i} não é um objeto JSON válido.")
            continue

        cmd = entry.get("cmd", "")
        if not cmd:
            errors.append(f"Entrada #{i} sem comando ('cmd') especificado.")
            continue
        # A10 (banca v16): cmd lista/dict virava repr ("['rm', '-rf']") que
        # nenhum padrão casava — schema exige string, fail-closed.
        if not isinstance(cmd, str):
            errors.append(
                f"Entrada #{i} com 'cmd' não-string ({type(cmd).__name__}) "
                "— formato inválido, recusado.")
            continue

        full_cmd = _full_command_str(entry)

        # Strings a inspecionar contra denylist (inclui script resolvido e a forma
        # normalizada do executável sem extensão Windows: git.exe -> git)
        head_exe, _, tail_args = full_cmd.partition(" ")
        exe_base = os.path.basename(head_exe).lower().replace(".exe", "").replace(".bat", "")
        normalized_cmd = f"{exe_base} {tail_args}".strip()
        strings_to_check = [full_cmd]
        if normalized_cmd != full_cmd:
            strings_to_check.append(normalized_cmd)
        if "executável_resolvido" in entry:
            strings_to_check.append(str(entry["executável_resolvido"]).strip())
        # Anti-TOCTOU: expande o grafo de hooks npm — corpos de pre*/post* entram
        # na denylist com o nome do hook (TOCTOU escondido em lifecycle).
        _lc_pkg, _lc_unres = _resolve_lifecycle_pkg(normalized_cmd, pkg, pkg_dir)
        if _lc_unres:
            errors.append(f"Entrada #{i}: {_lc_unres}.")
        else:
            for hook, body in resolve_npm_lifecycle(normalized_cmd, _lc_pkg):
                strings_to_check.append(f"{hook}: {body}")

        # 1. Checagem contra padrões destrutivos (Heurística Denylist)
        for s in strings_to_check:
            for pattern, reason in HAZARDOUS_PATTERNS:
                if re.search(pattern, s, flags=re.IGNORECASE):
                    errors.append(f"Entrada #{i} bloqueada por denylist de segurança: '{s}' ({reason})")

        # 2. Verificação de integridade do snapshot de commit (se fornecido)
        if "snapshot" in entry:
            snap = str(entry["snapshot"]).strip()
            if not re.match(r"^[0-9a-fA-F]{64}$", snap):
                errors.append(f"Entrada #{i}: snapshot de commit/conteúdo inválido: '{snap}'. Esperado hash SHA-256 de 64 caracteres hex.")

        if "stdout_sha256" in entry:
            out_sha = str(entry["stdout_sha256"]).strip()
            if not re.match(r"^[0-9a-fA-F]{64}$", out_sha):
                errors.append(f"UNVERIFIED_EXECUTION_EVIDENCE: Entrada #{i} com stdout_sha256 inválido: '{out_sha}'.")

        # 3. Verificação de código de retorno
        exit_code = entry.get("exit", entry.get("exit_code"))
        if exit_code is None:
            errors.append(f"Entrada #{i} sem código de retorno ('exit') registrado.")
        elif isinstance(exit_code, bool) or not isinstance(exit_code, int):
            # LEDGER-EXIT-BOOL (banca v11 A6): false/0.0/"0" passavam na
            # comparação solta `!= 0` — LEDGER escrito à mão auditava verde.
            errors.append(f"Entrada #{i} com 'exit' não-inteiro: {exit_code!r} — veredito inválido.")
        elif exit_code != 0:
            errors.append(f"Entrada #{i} falhou com código de saída não-zero: {exit_code} (comando: '{full_cmd}').")

        # 4. Barramento de vitória por tautologia e verificação estrita de testes
        is_test_command = is_test_cmd(full_cmd)
        has_tests_decl = "testes_descobertos" in entry

        if has_tests_decl or is_test_command:
            tests_count = entry.get("testes_descobertos")
            if tests_count is None:
                errors.append(
                    f"Entrada #{i} ('{full_cmd}') é comando de teste mas não registrou contagem de 'testes_descobertos'."
                )
            elif isinstance(tests_count, bool) or not isinstance(tests_count, int):
                errors.append(f"Entrada #{i}: 'testes_descobertos' deve ser um inteiro válido, não booleano.")
            elif tests_count <= 0 and not allow_zero_tests:
                errors.append(
                    f"Entrada #{i} bloqueada: 0 testes descobertos no comando '{full_cmd}'. "
                    "Status 200/Exit 0 sem testes reais é vitória por tautologia migué."
                )
            else:
                total_tests_discovered += tests_count

        # 5. Validação de testes_passados contra testes_descobertos
        if "testes_passados" in entry:
            passed = entry["testes_passados"]
            if isinstance(passed, bool) or not isinstance(passed, int):
                errors.append(f"Entrada #{i}: 'testes_passados' deve ser um inteiro válido.")
            elif has_tests_decl and isinstance(entry.get("testes_descobertos"), int) and passed < entry["testes_descobertos"]:
                errors.append(f"Entrada #{i}: 'testes_passados' ({passed}) menor que 'testes_descobertos' ({entry['testes_descobertos']}).")

    if total_tests_discovered == 0 and not allow_zero_tests:
        errors.append(
            "Vitória por tautologia: 0 testes descobertos em todo o ledger "
            "(nenhuma evidência de execução real de testes)."
        )

    if require_exec_log or exec_log_path is not None:
        target_log = exec_log_path if exec_log_path is not None else (
            (Path(state_root) / "exec_log.jsonl") if state_root is not None else Path(".henke/exec_log.jsonl")
        )
        errors.extend(verify_exec_log(ledger_data, target_log, repo_root=repo_root, state_root=state_root))

    return len(errors) == 0, errors, total_tests_discovered


def _discover_package_json(ledger_path: Path) -> Path | None:
    candidates = [
        ledger_path.parent.parent / "package.json" if ledger_path.parent.name == ".henke" else ledger_path.parent / "package.json",
        ledger_path.parent / "package.json",
        Path.cwd() / "package.json",
    ]
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger", type=Path, default=Path(".henke/LEDGER.json"), help="Caminho do LEDGER.json")
    parser.add_argument("--allow-zero-tests", action="store_true", help="Permite comandos de teste com 0 testes (não recomendado)")
    parser.add_argument("--package-json", type=Path, default=None,
                        help="package.json para resolver lifecycle npm (pretest/test/posttest) — anti-TOCTOU")
    parser.add_argument("--require-exec-log", action="store_true",
                        help="Exige verificação de integridade contra .henke/exec_log.jsonl")
    parser.add_argument("--exec-log", type=Path, default=None,
                        help="Caminho explícito do exec_log.jsonl (default: .henke/exec_log.jsonl)")
    parser.add_argument("--repo", type=Path, default=None,
                        help="Raiz do repositório auditado (necessário se exec_log externo sem cwd)")
    parser.add_argument("--state-dir", type=Path, default=None,
                        help="Diretório de estado (default: HENKE_STATE_DIR ou pai do ledger)")
    args = parser.parse_args()

    state_dir_opt = args.state_dir or (
        Path(os.environ["HENKE_STATE_DIR"]) if os.environ.get("HENKE_STATE_DIR") else None
    )
    if args.ledger == Path(".henke/LEDGER.json") and state_dir_opt is not None:
        ledger_path = (Path(state_dir_opt) / "LEDGER.json").resolve()
    else:
        ledger_path = args.ledger.resolve()
    if not ledger_path.is_file():
        # B10 (banca v13): malformado/uso sai exit 2, não 1.
        print(f"ERRO: Arquivo de ledger não encontrado em: '{ledger_path}'",
              file=sys.stderr)
        sys.exit(2)

    try:
        content = json.loads(ledger_path.read_text(encoding="utf-8"))
    except Exception as e:
        print(f"ERRO: Falha ao parsear JSON do ledger: {e}", file=sys.stderr)
        sys.exit(2)

    pkg_path = args.package_json or _discover_package_json(ledger_path)
    if args.package_json and not Path(args.package_json).is_file():
        # A12 (banca v14): --package-json explícito inexistente caía
        # silencioso (lifecycle invisível) — caminho explícito é fail-closed.
        print(f"ERRO: package.json não encontrado: '{args.package_json}'",
              file=sys.stderr)
        sys.exit(2)
    pkg_data = None
    if pkg_path and Path(pkg_path).is_file():
        try:
            pkg_data = json.loads(Path(pkg_path).read_text(encoding="utf-8"))
        except Exception as e:
            # M7 (banca v13): package.json descoberto e ilegível → lifecycle
            # invisível silencioso (pretest hostil não expandido). Fail closed.
            print(f"ERRO: Falha ao parsear package.json '{pkg_path}': {e}",
                  file=sys.stderr)
            sys.exit(2)

    has_sha_entries = isinstance(content, list) and any(
        isinstance(x, dict) and "stdout_sha256" in x for x in content
    )
    # A2 (banca v12): a custódia era opt-in chaveada por dado controlado pelo
    # atacante — ledger sem 'stdout_sha256' pulava verify_exec_log. Qualquer
    # entrada de teste/testes_descobertos dispara a verificação cruzada.
    has_test_entries = isinstance(content, list) and any(
        isinstance(x, dict) and (
            "testes_descobertos" in x or is_test_cmd(str(x.get("cmd", "")))
        ) for x in content
    )
    exec_log_p = None
    if args.exec_log:
        exec_log_p = args.exec_log.resolve()
    elif args.require_exec_log or has_sha_entries or has_test_entries:
        cand_log = ledger_path.parent / "exec_log.jsonl"
        if cand_log.is_file():
            exec_log_p = cand_log
        elif state_dir_opt is not None:
            exec_log_p = (Path(state_dir_opt) / "exec_log.jsonl").resolve()
        else:
            exec_log_p = Path(".henke/exec_log.jsonl").resolve()

    eff_state_root = Path(args.state_dir).resolve() if args.state_dir is not None else ledger_path.parent
    eff_repo_root = args.repo.resolve() if args.repo is not None else None

    ok, errors, total_tests = audit_ledger_content(
        content,
        allow_zero_tests=args.allow_zero_tests,
        pkg=pkg_data,
        exec_log_path=exec_log_p,
        require_exec_log=args.require_exec_log,
        pkg_dir=Path(pkg_path).resolve().parent if pkg_path else None,
        repo_root=eff_repo_root,
        state_root=eff_state_root,
    )
    if not ok:
        print(f"FALHA NA AUDITORIA DO LEDGER ({len(errors)} violações):", file=sys.stderr)
        for err in errors:
            print(f"  [LEDGER ERROR] {err}", file=sys.stderr)
        sys.exit(1)

    if total_tests == 0 and not args.allow_zero_tests:
        print("FALHA NA AUDITORIA DO LEDGER: zero testes descobertos em toda a suíte (vitória por tautologia).", file=sys.stderr)
        sys.exit(1)

    print(
        f"OK: Ledger verificado com sucesso. {len(content)} comandos auditados, "
        f"{total_tests} testes descobertos, zero violações de denylist."
    )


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
    main()
