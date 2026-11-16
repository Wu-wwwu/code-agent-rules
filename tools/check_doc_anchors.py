"""检查项目文档中的代码锚点是否仍能在项目中检索到。

锚点指项目文档中用反引号标出的标识符、连接键、路由或路径。脚本只验证存在性：检索零命中即报告失效；
命中不证明语义仍然正确，注释或字符串中的提及也算命中。只使用标准库，只读文件，不导入或执行被检查项目的代码。

用法：py -3 tools/check_doc_anchors.py --root <项目根目录> [--docs documents] [--exclude 目录] [--json]
退出码：0 无失效锚点；1 存在失效锚点；2 参数、路径或读取错误。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath


DEFAULT_DOCS = ("documents",)
DEFAULT_MAX_FILE_BYTES = 2_000_000
EXCLUDED_DIR_NAMES = frozenset({
    ".git", ".hg", ".svn", ".idea", ".vs", ".vscode", "__pycache__", ".pytest_cache",
    ".mypy_cache", ".tox", ".venv", "venv", "node_modules", "dist", "build", "target",
})
MARKDOWN_SUFFIXES = (".md", ".markdown")
SENSITIVE_NAMES = frozenset({"id_rsa", "id_ed25519", ".netrc", ".npmrc", ".pypirc", ".git-credentials"})
SENSITIVE_SUFFIXES = frozenset({".pem", ".key", ".p12", ".pfx", ".jks", ".kdb"})
TEMPLATE_MARKERS = frozenset({("document_status", "template"), ("project_facts", "none")})

SPAN = re.compile(r"`([^`\n]+)`")
FENCE = re.compile(r"^\s*(`{3,}|~{3,})")
HTML_COMMENT = re.compile(r"<!--.*?-->")
MARKER = re.compile(r"<!--\s*anchor-check:\s*(ignore|off|on)\s*-->", re.IGNORECASE)
EXAMPLE_MARK = re.compile(r"\s*[（(]\s*(?:示例|example)", re.IGNORECASE)
PLACEHOLDER = re.compile(r"<[^<>]+>")
ROUTE = re.compile(r"^(?:GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\s+(/\S*)$", re.IGNORECASE)
PATH_SYMBOL = re.compile(r"^(?P<path>[^\s:]+)::(?P<symbol>\w+(?:(?:::|\.)\w+)*)$")
FILE_NAME = re.compile(r"^[\w.-]+\.[A-Za-z0-9]{1,8}$")
WORD = re.compile(r"\w+")
WORD_ONLY = re.compile(r"^\w+$")


@dataclass(frozen=True)
class Span:
    document: str
    line: int
    text: str


@dataclass(frozen=True)
class Target:
    kind: str
    value: str
    symbols: tuple = ()
    original: str = ""


@dataclass
class CorpusStats:
    files_searched: int = 0
    skipped_large: int = 0
    skipped_binary: int = 0
    skipped_sensitive: int = 0
    unreadable: int = 0


def normalize(value: str) -> str:
    candidate = value.strip().replace("\\", "/")
    while candidate.startswith("./"):
        candidate = candidate[2:]
    return candidate.rstrip("/") or candidate


def safe_relative(value: str) -> bool:
    candidate = normalize(value)
    if not candidate or candidate.startswith("/") or "://" in candidate:
        return False
    if ":" in candidate.split("/", 1)[0]:
        return False
    return ".." not in PurePosixPath(candidate).parts


def path_like(value: str) -> bool:
    return ("/" in value or "\\" in value) and safe_relative(value)


def inside(root: Path, path: Path) -> bool:
    try:
        path.resolve().relative_to(root)
    except (OSError, ValueError):
        return False
    return True


def decode(raw: bytes) -> str:
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def is_template(text: str) -> bool:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return False
    for line in lines[1:]:
        if line.strip() == "---":
            break
        key, _, value = line.partition(":")
        if (key.strip(), value.strip()) in TEMPLATE_MARKERS:
            return True
    return False


def front_matter_end(lines: list) -> int:
    if lines and lines[0].strip() == "---":
        for index in range(1, len(lines)):
            if lines[index].strip() == "---":
                return index + 1
    return 0


def extract_spans(document: str, text: str) -> tuple:
    """Return candidate spans and the example spans skipped with their reason."""
    spans, skipped = [], []
    lines = text.splitlines()
    fence = ""
    enabled = True
    for number in range(front_matter_end(lines) + 1, len(lines) + 1):
        line = lines[number - 1]
        opening = FENCE.match(line)
        if fence:
            if opening and opening.group(1)[0] == fence[0] and len(opening.group(1)) >= len(fence):
                fence = ""
            continue
        if opening:
            fence = opening.group(1)
            continue
        markers = {marker.lower() for marker in MARKER.findall(line)}
        if "off" in markers:
            enabled = False
        elif "on" in markers:
            enabled = True
            continue
        if not enabled or "ignore" in markers:
            continue
        visible = HTML_COMMENT.sub(lambda match: " " * len(match.group(0)), line)
        for match in SPAN.finditer(visible):
            span = Span(document, number, match.group(1).strip())
            if EXAMPLE_MARK.match(visible, match.end()):
                skipped.append((span, "示例"))
            else:
                spans.append(span)
    return spans, skipped


def classify(text: str) -> tuple:
    """Map a span to a search target, or return None with the reason it is not an anchor."""
    body = text.strip()
    if not any(character.isalnum() for character in body):
        return None, "不含字母或数字"
    lowered = body.lower()
    if lowered.endswith(MARKDOWN_SUFFIXES) or ".md#" in lowered:
        return None, "文档引用"
    if PLACEHOLDER.search(body):
        return None, "含占位符"
    route = ROUTE.match(body)
    if route:
        return Target("text", route.group(1), (), body), ""
    if any(character.isspace() for character in body):
        return None, "含空白，不是单个锚点"
    if body.endswith("()") and len(body) > 2:
        body = body[:-2]
    reference = PATH_SYMBOL.match(body)
    if reference and safe_relative(reference.group("path")):
        symbols = tuple(part for part in re.split(r"::|\.", reference.group("symbol")) if part)
        return Target("path_symbol", normalize(reference.group("path")), symbols, body), ""
    if "*" in body and safe_relative(body):
        return Target("glob", normalize(body), (), body), ""
    return Target("text", body, (), body), ""


def existing_path(root: Path, value: str):
    if not safe_relative(value):
        return None
    relative = normalize(value)
    path = root / relative
    return relative if inside(root, path) and path.exists() else None


def check_symbols(root: Path, relative: str, symbols: tuple):
    """Check `path::symbol` anchors; return None when the file does not exist."""
    path = root / relative
    if not inside(root, path) or not path.is_file():
        return None
    try:
        raw = path.read_bytes()
    except OSError:
        return False, "文件无法读取，无法核对符号"
    if b"\0" in raw[:8192]:
        return False, "文件为二进制，无法核对符号"
    tokens = set(WORD.findall(decode(raw)))
    missing = [symbol for symbol in symbols if symbol not in tokens]
    if missing:
        return False, "文件存在但未找到符号：" + "、".join(missing)
    return True, relative


def glob_match(root: Path, pattern: str, excluded_names: frozenset):
    try:
        for match in root.glob(pattern):
            relative = match.relative_to(root)
            if not excluded_names.intersection(relative.parts):
                return relative.as_posix()
    except (OSError, ValueError, NotImplementedError):
        return None
    return None


def is_sensitive(name: str) -> bool:
    lowered = name.lower()
    return (
        lowered in SENSITIVE_NAMES
        or lowered.startswith(".env")
        or os.path.splitext(lowered)[1] in SENSITIVE_SUFFIXES
    )


def is_excluded(relative: PurePosixPath, names: frozenset, prefixes: tuple) -> bool:
    if names.intersection(relative.parts):
        return True
    text = relative.as_posix()
    return any(text == prefix or text.startswith(prefix + "/") for prefix in prefixes)


def boundary_pattern(term: str):
    left = r"(?<!\w)" if WORD.match(term[0]) else ""
    right = r"(?!\w)" if WORD.match(term[-1]) else ""
    return re.compile(left + re.escape(term) + right)


def scan_corpus(root: Path, terms: set, names: set, excluded_names: frozenset, prefixes: tuple,
                search_markdown: bool, max_bytes: int, stats: CorpusStats) -> tuple:
    """Walk the project once and return the first file that contains each term or file name."""
    pending_terms, pending_names = set(terms), set(names)
    found_terms, found_names = {}, {}
    patterns = {term: boundary_pattern(term) for term in pending_terms if not WORD_ONLY.match(term)}
    for current, directories, files in os.walk(root):
        if not pending_terms and not pending_names:
            break
        base = PurePosixPath(Path(current).relative_to(root).as_posix())
        directories[:] = sorted(
            name for name in directories
            if not is_excluded(base / name, excluded_names, prefixes)
            and not (Path(current) / name).is_symlink()
        )
        for name in sorted(files):
            if not pending_terms and not pending_names:
                break
            relative = base / name
            path = Path(current) / name
            if is_excluded(relative, frozenset(), prefixes) or path.is_symlink():
                continue
            if name in pending_names:
                found_names[name] = relative.as_posix()
                pending_names.discard(name)
            if not pending_terms:
                continue
            if is_sensitive(name):
                stats.skipped_sensitive += 1
                continue
            if not search_markdown and name.lower().endswith(MARKDOWN_SUFFIXES):
                continue
            try:
                if path.stat().st_size > max_bytes:
                    stats.skipped_large += 1
                    continue
                raw = path.read_bytes()
            except OSError:
                stats.unreadable += 1
                continue
            if b"\0" in raw[:8192]:
                stats.skipped_binary += 1
                continue
            stats.files_searched += 1
            text = decode(raw)
            tokens = None
            for term in sorted(pending_terms):
                if term in patterns:
                    hit = term in text and patterns[term].search(text) is not None
                else:
                    if tokens is None:
                        tokens = set(WORD.findall(text))
                    hit = term in tokens
                if hit:
                    found_terms[term] = relative.as_posix()
                    pending_terms.discard(term)
    return found_terms, found_names


def collect_documents(root: Path, entries: list) -> list:
    documents = set()
    for entry in entries:
        if not safe_relative(entry):
            raise ValueError(f"文档路径必须是项目根目录内的相对路径：{entry}")
        relative = normalize(entry)
        path = root / relative
        if path.is_file():
            documents.add(relative)
        elif path.is_dir():
            for candidate in path.rglob("*"):
                if candidate.is_file() and candidate.name.lower().endswith(MARKDOWN_SUFFIXES):
                    documents.add(candidate.relative_to(root).as_posix())
        else:
            raise FileNotFoundError(f"未找到文档目录或文件：{entry}")
    return sorted(documents)


def location(entry: dict) -> tuple:
    return entry["document"], entry["line"], entry["anchor"]


def check(root: Path, doc_entries: list, excludes: list, search_markdown: bool, max_bytes: int) -> dict:
    checked, templates, spans, skipped = [], [], [], []
    for relative in collect_documents(root, doc_entries):
        try:
            text = decode((root / relative).read_bytes())
        except OSError as error:
            raise ValueError(f"无法读取文档：{relative}（{error.strerror or error}）") from error
        if is_template(text):
            templates.append(relative)
            continue
        checked.append(relative)
        found, examples = extract_spans(relative, text)
        spans.extend(found)
        skipped.extend(examples)

    targets = {}
    for span in spans:
        target, reason = classify(span.text)
        if target is None:
            skipped.append((span, reason))
        else:
            targets.setdefault(target, []).append(span)

    exclusions = [entry for entry in (normalize(value) for value in excludes) if entry]
    excluded_names = EXCLUDED_DIR_NAMES | frozenset(entry for entry in exclusions if "/" not in entry)
    prefixes = tuple(sorted(
        {entry for entry in exclusions if "/" in entry} | {normalize(entry) for entry in doc_entries}
    ))
    results, deferred = {}, {}
    for target in targets:
        if target.kind == "path_symbol":
            outcome = check_symbols(root, target.value, target.symbols)
            if outcome is None:
                deferred[target] = (target.original, None, "文件不存在，原文也未在代码中检索到")
            else:
                results[target] = outcome
        elif target.kind == "glob":
            match = glob_match(root, target.value, excluded_names)
            results[target] = (True, match) if match else (False, "通配路径没有匹配文件")
        else:
            existing = existing_path(root, target.value)
            if existing:
                results[target] = (True, existing)
            else:
                reason = "路径不存在，原文也未在代码中检索到" if path_like(target.value) else "代码中未检索到"
                name = target.value if FILE_NAME.match(target.value) else None
                deferred[target] = (target.value, name, reason)

    stats = CorpusStats()
    found_terms, found_names = {}, {}
    if deferred:
        found_terms, found_names = scan_corpus(
            root,
            {term for term, _, _ in deferred.values()},
            {name for _, name, _ in deferred.values() if name},
            excluded_names, prefixes, search_markdown, max_bytes, stats,
        )
    for target, (term, name, reason) in deferred.items():
        if name and name in found_names:
            results[target] = (True, found_names[name])
        elif term in found_terms:
            results[target] = (True, found_terms[term])
        else:
            results[target] = (False, reason)

    stale, live = [], []
    for target, occurrences in targets.items():
        passed, detail = results[target]
        for span in occurrences:
            entry = {"document": span.document, "line": span.line, "anchor": span.text}
            if passed:
                entry["evidence"] = detail
                live.append(entry)
            else:
                entry["reason"] = detail
                stale.append(entry)
    skipped_entries = [
        {"document": span.document, "line": span.line, "anchor": span.text, "reason": reason}
        for span, reason in skipped
    ]
    return {
        "status": "failed" if stale else "passed",
        "root": str(root),
        "documents": checked,
        "skipped_templates": templates,
        "anchor_occurrences": sum(len(occurrences) for occurrences in targets.values()),
        "unique_anchors": len(targets),
        "stale": sorted(stale, key=location),
        "live": sorted(live, key=location),
        "skipped": sorted(skipped_entries, key=location),
        "corpus": asdict(stats),
    }


def render(report: dict, verbose: bool) -> str:
    lines = []
    if report["stale"]:
        lines.append(f"失效锚点（{len(report['stale'])} 处）：")
        lines.extend(
            f"  {item['document']}:{item['line']} `{item['anchor']}`：{item['reason']}"
            for item in report["stale"]
        )
    if verbose and report["live"]:
        lines.append("有效锚点：")
        lines.extend(
            f"  {item['document']}:{item['line']} `{item['anchor']}` → {item['evidence']}"
            for item in report["live"]
        )
    if verbose and report["skipped"]:
        lines.append("跳过的片段：")
        lines.extend(
            f"  {item['document']}:{item['line']} `{item['anchor']}`：{item['reason']}"
            for item in report["skipped"]
        )
    verdict = "锚点检查未通过" if report["stale"] else "锚点检查通过"
    lines.append(
        f"{verdict}：检查 {len(report['documents'])} 个文档中的 {report['anchor_occurrences']} 处锚点"
        f"（{report['unique_anchors']} 个不同锚点），失效 {len(report['stale'])} 处；"
        f"跳过模板文档 {len(report['skipped_templates'])} 个、非锚点片段 {len(report['skipped'])} 处。"
    )
    if report["corpus"]["skipped_large"]:
        lines.append(
            f"注意：{report['corpus']['skipped_large']} 个文件超过大小上限未检索，可用 --max-file-bytes 调整。"
        )
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="检查项目文档中的代码锚点是否仍能在项目中检索到；只验证存在性，不验证语义。",
    )
    parser.add_argument("--root", default=".", help="项目根目录，默认当前目录")
    parser.add_argument("--docs", action="append",
                        help="相对项目根目录的文档目录或 Markdown 文件，可重复；默认 documents")
    parser.add_argument("--exclude", action="append", default=[],
                        help="检索时额外排除的目录名（任意层级）或相对路径，可重复")
    parser.add_argument("--search-markdown", action="store_true",
                        help="也在文档范围以外的 Markdown 文件中检索")
    parser.add_argument("--max-file-bytes", type=int, default=DEFAULT_MAX_FILE_BYTES,
                        help=f"跳过超过该字节数的被检索文件，默认 {DEFAULT_MAX_FILE_BYTES}")
    parser.add_argument("--json", action="store_true", help="输出 JSON 报告")
    parser.add_argument("--verbose", action="store_true", help="同时列出有效锚点的命中位置和跳过的片段")
    return parser


def main(argv=None) -> int:
    arguments = build_parser().parse_args(argv)
    root = Path(arguments.root).resolve()
    if not root.is_dir():
        print(f"项目根目录不存在：{arguments.root}", file=sys.stderr)
        return 2
    if arguments.max_file_bytes <= 0:
        print("--max-file-bytes 必须是正整数", file=sys.stderr)
        return 2
    try:
        report = check(root, arguments.docs or list(DEFAULT_DOCS), arguments.exclude,
                       arguments.search_markdown, arguments.max_file_bytes)
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2) if arguments.json else render(report, arguments.verbose))
    return 1 if report["stale"] else 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    sys.exit(main())
