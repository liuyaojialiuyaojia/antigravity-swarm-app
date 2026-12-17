"""The board's skill library: every folder of ~/skills that holds a SKILL.md, the skills the user wrote for their own
work. Together with the role skills (runner/home.py) it is what the board gives all three engines: the runner links
each library skill into Codex's and Antigravity's skill folders and into the folder its Claude Code reads. Each engine
keeps its own skills besides. The hub keeps ~/skills the same on every machine (runner/shared.py). Standard library
only."""

import os
from pathlib import Path

FOLDER = "skills"  # under the home folder
ROLES = ".local/share/agentix/skills"  # the rendered role skills (runner/home.py)


def root(home):
    return Path(home) / FOLDER


def names(home):
    """The library's skills, by folder name."""
    base = root(home)
    try:
        entries = sorted(os.listdir(base))
    except OSError:
        return []
    return [name for name in entries if not name.startswith(".") and (base / name / "SKILL.md").is_file()]


def is_ours(home, path):
    """True when `path` is a link to a library skill or a role skill: what the board gives its engines."""
    path = Path(path)
    if not path.is_symlink():
        return False
    return path.readlink().parent in (root(home), Path(home) / ROLES)


def link(home, folders):
    """Point `<folder>/<name>` at the library's `<name>` in each of `folders` (relative to home). A link of the board's
    is repointed, and one whose skill left the library goes; anything else already there stays, and is returned as a
    note."""
    home, base, notes = Path(home), root(home), []
    wanted = names(home)
    for folder in folders:
        where = home / folder
        where.mkdir(parents=True, exist_ok=True)
        for name in wanted:
            path, target = where / name, base / name
            if path.is_symlink() and path.readlink() == target:
                continue
            if os.path.lexists(path) and not is_ours(home, path):
                notes.append("left %s as it is" % path)
                continue
            if path.is_symlink():
                path.unlink()
            path.symlink_to(target)
        for path in where.iterdir():
            if path.is_symlink() and path.name not in wanted and path.readlink().parent == base:
                path.unlink()
    return notes
