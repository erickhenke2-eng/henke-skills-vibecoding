"""Pacote principal da Suíte Henke (PROTOCOLO v5.0).

Mantido deliberadamente mínimo e sem efeitos colaterais em import-time para
garantir pacote regular (não-PEP 420), resolução determinística de submódulos
em Python >= 3.10 e zero ciclos de inicialização.
"""
from __future__ import annotations

__version__ = "5.1.0rc2"
__all__: list[str] = ["__version__"]
