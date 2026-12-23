"""Version des Dashboards aus dem letzten Git-Tag (z. B. 1.0.0-1).

Dieses Modul kommt ohne Streamlit aus (siehe tests/test_version.py).
"""

import os
import subprocess
from functools import lru_cache
from pathlib import Path

ORDNER = Path(__file__).resolve().parent


def aus_describe(text):
    """Macht aus „git describe --long“ (Tag-Anzahl-gHash) eine lesbare Version.

    1.0.0-1-0-gabc1234 -> 1.0.0-1 (genau dieser Tag)
    1.0.0-1-3-gabc1234 -> 1.0.0-1 (+3 Änderungen, abc1234)
    """
    tag, anzahl, commit = text.strip().rsplit("-", 2)
    if anzahl == "0":
        return tag
    return f"{tag} (+{anzahl} {'Änderung' if anzahl == '1' else 'Änderungen'}, {commit[1:]})"


def _git(ordner, *args):
    # Nur das eigene Repository, nicht ein übergeordnetes (z. B. nach ZIP-Download)
    umgebung = {**os.environ, "GIT_CEILING_DIRECTORIES": str(Path(ordner).parent)}
    return subprocess.run(["git", *args], cwd=ordner, env=umgebung, capture_output=True,
                          text=True, encoding="utf-8", timeout=5, check=True).stdout.strip()


def lesen(ordner=ORDNER):
    """Version des Programms oder „unbekannt“ (kein Git, kein Repository)."""
    try:
        return aus_describe(_git(ordner, "describe", "--tags", "--long", "--match", "[v0-9]*"))
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    try:
        return f"ohne Tag ({_git(ordner, 'rev-parse', '--short', 'HEAD')})"
    except (OSError, subprocess.SubprocessError):
        return "unbekannt"


@lru_cache(maxsize=1)
def version():
    """Version beim Programmstart; ändert sich erst nach einem Neustart."""
    return lesen()
