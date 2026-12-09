#!/usr/bin/env python3
"""Verify the bundled skills and optionally copy them into an existing project."""
import argparse
import json
from pathlib import Path
import re
import shutil
import sys

ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / ".opencode" / "skills"
SLUG = re.compile(r"kwikmart-[a-z0-9]+(?:-[a-z0-9]+)*")
LINK = re.compile(r"\[[^\]\n]+\]\(([^)\s]+)\)")


def tree(directory):
    """Only plain files/directories; reject links and special files."""
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError(f"not a plain directory: {directory}")
    entries = {}
    for p in sorted(directory.rglob("*")):
        if p.is_symlink() or not (p.is_dir() or p.is_file()):
            raise ValueError(f"not a plain file or directory: {p}")
        entries[p.relative_to(directory)] = p.read_bytes() if p.is_file() else None
    return entries


def verify_pack():
    entries = json.loads((ROOT / "catalog.json").read_text(encoding="utf-8"))["skills"]
    if not isinstance(entries, dict) or not entries or set(entries) != {p.name for p in SOURCE.iterdir()}:
        raise ValueError("catalog does not match the skill directories")
    for name, description in entries.items():
        if not SLUG.fullmatch(name) or len(name) > 64 or not isinstance(description, str) or not description:
            raise ValueError(f"invalid skill metadata: {name}")
        folder = SOURCE / name
        contents = tree(folder)
        page = contents.get(Path("SKILL.md"))
        if not page:
            raise ValueError(f"missing SKILL.md: {name}")
        lines = page.decode("utf-8").splitlines()
        if len(lines) < 6 or lines[0] != "---" or lines[3] != "---" or lines[1] != "name: " + name:
            raise ValueError(f"bad frontmatter or ID mismatch: {name}")
        if not lines[2].startswith("description: ") or json.loads(lines[2][13:]) != description:
            raise ValueError(f"description mismatch: {name}")
        for p, data in contents.items():
            if p.suffix != ".md" or data is None:
                continue
            for match in LINK.findall(data.decode("utf-8")):
                if "://" in match or match.startswith("#"):
                    continue
                target = (folder / p.parent / match.split("#", 1)[0]).resolve()
                if SOURCE not in target.parents or not target.is_file():
                    raise ValueError(f"broken or out-of-pack link in {p}: {match}")
    return sorted(entries)


def install(project, names, dry_run):
    project = project.resolve(strict=True)
    if not project.is_dir():
        raise ValueError("project must be an existing directory")
    config = project / ".opencode"
    destination = config / "skills"
    for folder in (config, destination):
        if folder.is_symlink() or (folder.exists() and not folder.is_dir()):
            raise ValueError(f"refusing non-directory or symlink: {folder}")

    pending, existing, conflicts = [], [], []
    for name in names:
        current = destination / name
        if not current.exists() and not current.is_symlink():
            pending.append(name)
        elif current.is_symlink() or not current.is_dir():
            conflicts.append(name)
        else:
            try:
                identical = tree(current) == tree(SOURCE / name)
            except ValueError:
                identical = False
            (existing if identical else conflicts).append(name)
    if conflicts:
        raise ValueError("no changes made; existing skills differ: " + ", ".join(conflicts))

    if not dry_run and pending:
        destination.mkdir(parents=True, exist_ok=True)
        for name in pending:
            current = destination / name
            current.mkdir()  # Exclusive creation; do not overwrite a racing install.
            try:
                for p, data in tree(SOURCE / name).items():
                    target = current / p
                    if data is None:
                        target.mkdir()
                    else:
                        with target.open("xb") as file:
                            file.write(data)
            except OSError:
                shutil.rmtree(current)
                raise
    print(f"{'Would install' if dry_run else 'Installed'} {len(pending)} skill(s); "
          f"{len(existing)} already identical in {destination}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", nargs="?", type=Path, help="existing KwikMart project root")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--check", action="store_true", help="validate only the extracted bundle")
    action.add_argument("--dry-run", action="store_true", help="preflight installation without writes")
    args = parser.parse_args()
    if args.check and args.project is not None:
        parser.error("--check does not take a project")
    if not args.check and args.project is None:
        parser.error("provide a project or use --check")
    try:
        names = verify_pack()
        if args.check:
            print(f"Validated {len(names)} bundled skills and their local links.")
        else:
            install(args.project, names, args.dry_run)
    except (OSError, ValueError, KeyError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
