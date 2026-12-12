#!/usr/bin/env python3
"""构建可直接解压到 HA 配置根目录的压缩包。

产物: <输出目录>/jomoo_zs860_ble-<version>.zip
顶层结构: custom_components/jomoo_zs860_ble/...

用法:
    python3 scripts/build_zip.py            # 输出到项目上层目录（/Users/l/Documents）
    python3 scripts/build_zip.py <输出目录>  # 输出到指定目录（例如 CI 的 dist/）
"""
from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DOMAIN = "jomoo_zs860_ble"
SRC = REPO_ROOT / "custom_components" / DOMAIN
MANIFEST = SRC / "manifest.json"

EXCLUDE_DIR_PARTS = {"__pycache__", ".git"}
EXCLUDE_SUFFIXES = {".pyc", ".pyo"}


def main() -> None:
    out_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else REPO_ROOT.parent
    out_dir.mkdir(parents=True, exist_ok=True)

    version = json.loads(MANIFEST.read_text(encoding="utf-8"))["version"]
    out = out_dir / f"{DOMAIN}-{version}.zip"

    files: list[tuple[Path, str]] = []
    for p in sorted(SRC.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(SRC)
        if any(part in EXCLUDE_DIR_PARTS for part in rel.parts):
            continue
        if p.suffix in EXCLUDE_SUFFIXES or p.name == ".DS_Store":
            continue
        arcname = Path("custom_components") / DOMAIN / rel
        files.append((p, arcname.as_posix()))

    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for p, arc in files:
            zf.write(p, arc)

    print(f"built: {out}")
    print(f"version: {version}")
    print(f"files: {len(files)}")


if __name__ == "__main__":
    main()
