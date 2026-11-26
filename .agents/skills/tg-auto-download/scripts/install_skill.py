#!/usr/bin/env python3
"""
将 tg-auto-download 技能安装到本机各 Agent / Bot 技能目录，或打包为 .skill 归档包。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import zipfile
from pathlib import Path


SKILL_NAME = "tg-auto-download"
SKILL_DIR = Path(__file__).resolve().parent.parent
WORKTREE_ROOT = SKILL_DIR.parents[2]
SOURCE_FILES = [
    "SKILL.md",
    os.path.join("scripts", "tg_download_cli.py"),
    os.path.join("scripts", "install_skill.py"),
]


def _detect_primary_repo_dir() -> str | None:
    candidates = [
        Path(r"F:\gitpush\TG_Auto_Download"),
        WORKTREE_ROOT,
    ]
    for path in candidates:
        if (path / "main.py").is_file() and (path / ".env").is_file():
            return str(path.resolve())
    for path in candidates:
        if (path / "main.py").is_file():
            return str(path.resolve())
    return None


def _target_dirs(primary_repo: str | None = None) -> dict[str, Path]:
    home = Path.home()
    repo_root = Path(primary_repo) if primary_repo else WORKTREE_ROOT
    targets = {
        "project": repo_root / ".agents" / "skills" / SKILL_NAME,
        "agents": home / ".agents" / "skills" / SKILL_NAME,
        "codex": home / ".codex" / "skills" / SKILL_NAME,
        "claude": home / ".claude" / "skills" / SKILL_NAME,
        "openclaw": home / ".openclaw" / "skills" / SKILL_NAME,
        "bot3": home / ".orca" / "bots" / "bot-3" / ".agents" / "skills" / SKILL_NAME,
    }
    appdata = os.environ.get("APPDATA")
    if appdata:
        targets["orca"] = Path(appdata) / "orca" / "antigravity-chat" / "config" / "skills" / SKILL_NAME
    else:
        targets["orca"] = home / ".config" / "orca" / "antigravity-chat" / "config" / "skills" / SKILL_NAME
    return targets


def sync_to_dir(dest: Path, repo_dir: str | None, write_local_config: bool = True) -> None:
    if dest.exists():
        shutil.rmtree(dest)
    for rel in SOURCE_FILES:
        src = SKILL_DIR / rel
        dst = dest / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
    if write_local_config and repo_dir:
        (dest / "config.local.json").write_text(
            json.dumps({"repo_dir": repo_dir}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    print(f"Installed skill -> {dest}")


def build_package(out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel in SOURCE_FILES:
            src = SKILL_DIR / rel
            arcname = Path(SKILL_NAME, rel).as_posix()
            zf.write(src, arcname)
    print(f"Packaged skill archive -> {out_path}")


def main() -> None:
    detected_repo = _detect_primary_repo_dir()
    placeholder_targets = _target_dirs(detected_repo)
    parser = argparse.ArgumentParser(description="安装或打包 tg-auto-download 技能")
    parser.add_argument(
        "--target",
        nargs="+",
        choices=[*placeholder_targets.keys(), "all", "zip"],
        default=["project", "codex", "agents", "orca"],
        help="安装目标（可多选）",
    )
    parser.add_argument(
        "--repo-dir",
        default=detected_repo,
        help="服务部署目录（project 目标也会安装到该目录下的 .agents/skills）",
    )
    parser.add_argument(
        "--out",
        default=str(WORKTREE_ROOT / "dist" / f"{SKILL_NAME}.skill"),
        help="当包含 zip 时输出的 .skill 包路径",
    )
    args = parser.parse_args()

    targets = _target_dirs(args.repo_dir)
    chosen = set(args.target)
    if "all" in chosen:
        chosen = set(targets.keys()) | {"zip"}

    for name, dest in targets.items():
        if name in chosen:
            sync_to_dir(dest, args.repo_dir, write_local_config=(name != "project"))

    if "zip" in chosen:
        build_package(Path(args.out))


if __name__ == "__main__":
    main()
