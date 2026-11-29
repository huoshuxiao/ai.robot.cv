#!/usr/bin/env python3
"""审计项目代码注释覆盖，输出文件、函数与参数级缺口。"""
from __future__ import annotations

import argparse
import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]


def python_gaps(path: Path) -> list[str]:
    """检查单个 Python 文件的模块、函数与参数 docstring。

    Args:
        path: 待检查的 Python 文件路径。

    Returns:
        人类可读的缺口列表；为空表示该文件满足注释要求。
    """
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError) as exc:
        return [f"{path}: 解析失败 {type(exc).__name__}: {exc}"]
    gaps = []
    if not ast.get_docstring(tree):
        gaps.append(f"{path}: 缺少模块 docstring")
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        doc = ast.get_docstring(node) or ""
        if not doc:
            gaps.append(f"{path}:{node.lineno}: {node.name} 缺少函数 docstring")
            continue
        args = list(node.args.posonlyargs) + list(node.args.args)
        args += list(node.args.kwonlyargs)
        if node.args.vararg:
            args.append(node.args.vararg)
        if node.args.kwarg:
            args.append(node.args.kwarg)
        missing = [
            arg.arg for arg in args
            if arg.arg not in ("self", "cls") and not re.search(rf"\b{re.escape(arg.arg)}\s*:", doc)
        ]
        if missing:
            gaps.append(f"{path}:{node.lineno}: {node.name} 缺少参数说明 {', '.join(missing)}")
    return gaps


def javascript_gaps(path: Path) -> list[str]:
    """检查 JavaScript 文件头注释与命名函数 JSDoc。

    Args:
        path: 待检查的 JavaScript 文件路径。

    Returns:
        人类可读的缺口列表；为空表示该文件满足注释要求。
    """
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    gaps = []
    header = "\n".join(lines[:8])
    if "/**" not in header and "//" not in header:
        gaps.append(f"{path}: 缺少文件功能注释")
    pattern = re.compile(r"(?m)^\s*(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\(([^)]*)\)")
    for match in pattern.finditer(text):
        name, params = match.group(1), match.group(2)
        before = text[max(0, match.start() - 1200):match.start()]
        if "/**" not in before:
            gaps.append(f"{path}: {name} 缺少 JSDoc")
            continue
        for raw_param in params.split(","):
            match_param = re.match(r"\s*\[?([A-Za-z_$][\w$]*)", raw_param)
            if not match_param:
                continue
            param = match_param.group(1)
            if not re.search(rf"@param\s+(?:\{{[^}}]+\}}\s*)?\[?{re.escape(param)}\b", before):
                gaps.append(f"{path}: {name} 缺少参数 @param {param}")
                break
    return gaps


def main() -> int:
    """解析命令行并执行注释覆盖审计。

    Args:
        无显式参数；从进程命令行读取参数。

    Returns:
        0 表示无缺口，1 表示存在缺口，2 表示参数错误。
    """
    parser = argparse.ArgumentParser(description="检查文件、函数与参数注释覆盖")
    parser.add_argument("--root", type=Path, default=ROOT, help="项目根目录")
    args = parser.parse_args()
    root = args.root.resolve()
    python_files = list((root / "src" / "jobbot").rglob("*.py"))
    python_files += list((root / "tests").rglob("*.py"))
    python_files += list((root / "data" / "verify-20261104").glob("*.py"))
    python_files += list((root / ".qoder" / "skills").rglob("*.py"))
    if (root / "start_jobbot.py").exists():
        python_files.append(root / "start_jobbot.py")
    js_files = list((root / "extension").glob("*.js"))
    gaps = []
    for path in sorted(set(python_files)):
        gaps.extend(python_gaps(path))
    for path in sorted(js_files):
        gaps.extend(javascript_gaps(path))
    print(f"python_files={len(set(python_files))} javascript_files={len(js_files)} gaps={len(gaps)}")
    for gap in gaps[:200]:
        print(gap)
    if len(gaps) > 200:
        print(f"...另有 {len(gaps) - 200} 条缺口未展示")
    return 1 if gaps else 0


if __name__ == "__main__":
    raise SystemExit(main())
