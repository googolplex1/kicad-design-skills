"""Install the committed skill folders into skills directories, replacing older copies.

    python tools/install_skills.py ~/.claude/skills ~/.agents/skills
    python tools/install_skills.py --configured

Each skill folder in a target becomes the folder as committed at HEAD:
uncommitted edits and caches stay behind, and files removed from the
repository disappear from the installed copy too. ``--configured`` installs
into the folders listed by ``git config --get-all kicad-skills.install``;
the hooks in ``.githooks`` run it after each commit and merge.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ("kicad-pcb", "kicad-schematic")
CONFIG_KEY = "kicad-skills.install"


def _git(*args: str) -> subprocess.CompletedProcess[bytes]:
    """Run git in the repository and return the finished process; a failure raises CalledProcessError."""
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, check=True)


def configured() -> list[Path]:
    """Return the skills directories named in the repository's git config, with ``~`` expanded."""
    done = subprocess.run(["git", "-C", str(ROOT), "config", "--get-all", CONFIG_KEY],
                          capture_output=True, text=True, check=False)  # exit code 1 when the key is unset
    return [Path(line.strip()).expanduser() for line in done.stdout.splitlines() if line.strip()]


def export(folder: Path) -> str:
    """Write the skill folders as committed at HEAD into ``folder`` and return the short commit id."""
    archive = _git("archive", "--format=tar", "HEAD", *SKILLS).stdout
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        try:
            tar.extractall(folder, filter="data")
        except TypeError:  # Python before 3.11.4 has no extraction filters; the archive comes from git
            tar.extractall(folder)
    return _git("rev-parse", "--short", "HEAD").stdout.decode().strip()


def _is_link(path: Path) -> bool:
    """Return whether a path is a symbolic link or, on Windows, a directory junction."""
    return path.is_symlink() or bool(getattr(os.path, "isjunction", lambda _: False)(path))


def install(source: Path, target: Path) -> list[str]:
    """Replace each skill folder in ``target`` with the one in ``source`` and return what was done.

    A skill folder reached through a link is left alone, because it follows
    its own source already. A folder of a skill's name without a
    ``SKILL.md`` is refused, as it is not an installed skill.
    """
    for name in SKILLS:
        old = target / name
        if old.exists() and not _is_link(old) and not (old / "SKILL.md").is_file():
            raise ValueError(f"{old} holds no SKILL.md, so it is not an installed skill; move it away first")
    target.mkdir(parents=True, exist_ok=True)
    done = []
    for name in SKILLS:
        old = target / name
        if _is_link(old):
            done.append(f"{old}: a link, left as it is")
            continue
        staged = target / f".{name}-installing"
        if staged.exists():
            shutil.rmtree(staged)
        shutil.copytree(source / name, staged)
        if old.exists():
            shutil.rmtree(old)
        staged.rename(old)
        done.append(f"{old}: installed")
    return done


def main(argv: Sequence[str] | None = None) -> int:
    """Install into the named or configured directories. Exit 0: installed or nothing to do; 1: an error."""
    parser = argparse.ArgumentParser(description="Install the committed kicad-pcb and kicad-schematic skills.")
    parser.add_argument("targets", nargs="*", type=Path, help="skills directories, such as ~/.claude/skills")
    parser.add_argument("--configured", action="store_true",
                        help=f"also install into the directories in git config {CONFIG_KEY}")
    args = parser.parse_args(argv)
    targets = [path.expanduser() for path in args.targets] + (configured() if args.configured else [])
    if not targets:
        if not args.configured:
            parser.error("name a skills directory, or use --configured")
        return 0
    try:
        with tempfile.TemporaryDirectory(prefix="kicad-skills-") as folder:
            commit = export(Path(folder))
            for target in targets:
                for line in install(Path(folder), target):
                    print(f"{line} ({commit})")
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        detail = ""
        if isinstance(error, subprocess.CalledProcessError):
            detail = error.stderr.decode(errors="replace").strip()
        print(f"install_skills.py: {error}{': ' + detail if detail else ''}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
