"""Privacy audit (M3-INT-04, MASTER_SPEC §10): no image or audio bytes in the
database, the logs or the server disk.

    python scripts/privacy_audit.py                    # offline checks, table on stdout
    python scripts/privacy_audit.py --live --schema test   # also query the database
    python scripts/privacy_audit.py --run-tests        # also run the no-spool tests
    python scripts/privacy_audit.py --markdown docs/design-v1/PRIVACY_AUDIT.md

Checks:
  A. Database: migrations (offline) have no bytea/oid/large-object column, no column
     whose name suggests media, and every text column has a length cap (uncapped ones
     are listed as WARN). With ``--live``: the same on ``information_schema``, the
     largest stored text/json value, and no large objects. DATABASE_URL comes from the
     settings and is never printed.
  B. Logs: the JSON formatter's allow-list holds no body/media field; no log or print
     call in the server code is given a body, bytes or upload; ``extra=`` keys are
     allow-listed.
  C. Server disk: no file writes, temp files or image saves in the server and worker
     packages; Modal Volumes hold model weights only and no Modal Dict/Queue is used;
     BodyLimit is installed on the upload routes and the no-spool tests are present
     (source checks); ``--run-tests`` runs those tests, the only check that verifies it.
  D. Git: .gitignore ignores media in any letter case and no media file is tracked.

Exit code 1 when any check FAILs. WARN is reported but does not fail the audit.
"""

from __future__ import annotations

import argparse
import ast
import re
import subprocess
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MIGRATIONS_DIR = ROOT / "db" / "migrations"
# Code that runs on the server or the GPU worker (scripts/ and tests/ are not deployed).
SERVER_DIRS = (
    "backend/secondlook_api",
    "shared/secondlook_shared",
    "text/secondlook_text",
    "vision/secondlook_vision",
    "infra",
)
# Check B scans every server package, not only the backend (Text and Vision log too).
LOG_SCAN_DIRS = SERVER_DIRS
LOGS_MODULE = "backend/secondlook_api/logs.py"

# Column names that suggest a column holds media (or an encoding of it).
MEDIA_NAME = re.compile(
    r"(image|photo|picture|jpe?g|png|heic|audio|sound|voice|wav|m4a|blob|bytes|base64"
    r"|raw_|_raw|media|thumbnail|snapshot|recording)",
    re.IGNORECASE,
)
BINARY_TYPES = {"bytea", "oid", "lo"}
UNCAPPED_TYPES = {"text", "json", "jsonb", "character varying", "varchar"}
# A stored text value above this is suspicious (a 300 KB JPEG is ~400 KB as base64).
MAX_VALUE_BYTES = 16 * 1024

# Identifiers that must never reach a log call or the log allow-list.
SENSITIVE_NAME = re.compile(
    r"^(body|raw_body|request_body|content|payload|image|images|photo|photos|picture"
    r"|audio|frame_bytes|image_bytes|jpeg|data|upload|uploads|file|files|blob|b64"
    r"|base64)$|(_bytes|_b64|_base64|_jpeg|_image|_audio|_upload|_body)$",
    re.IGNORECASE,
)
LOG_METHODS = {"debug", "info", "warning", "warn", "error", "exception", "critical", "log"}

MEDIA_EXTENSIONS = (
    "jpg",
    "jpeg",
    "png",
    "heic",
    "heif",
    "gif",
    "webp",
    "bmp",
    "tif",
    "tiff",
    "mp4",
    "mov",
    "m4v",
    "webm",
    "avi",
    "3gp",
    "wav",
    "m4a",
    "mp3",
    "aac",
    "caf",
    "ogg",
    "flac",
    "opus",
    "amr",
)
ALLOWED_VOLUMES = {"secondlook-models"}  # model weights only (§9, ADR-0001)


@dataclass(frozen=True)
class Finding:
    check: str  # "A. Database", ...
    item: str  # what was checked
    status: str  # PASS, WARN, FAIL, SKIP, UNVERIFIED
    detail: str = ""


# ---------------------------------------------------------------------------- A. database


@dataclass(frozen=True)
class Column:
    table: str
    name: str
    type: str
    definition: str


def _strip_sql_comments(sql: str) -> str:
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.DOTALL)
    return re.sub(r"--[^\n]*", " ", sql)


def _split_top_level(body: str) -> list[str]:
    parts, depth, start = [], 0, 0
    for i, ch in enumerate(body):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif ch == "," and depth == 0:
            parts.append(body[start:i])
            start = i + 1
    parts.append(body[start:])
    return [p.strip() for p in parts if p.strip()]


_CREATE = re.compile(r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?([\w.\"]+)\s*\(", re.IGNORECASE)
_ADD_COLUMN = re.compile(
    r"ALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?(?:ONLY\s+)?([\w.\"]+)\s+ADD\s+(?:COLUMN\s+)?"
    r"(?:IF\s+NOT\s+EXISTS\s+)?(\w+)\s+([^,;]+)",
    re.IGNORECASE,
)
_NOT_COLUMN = {"constraint", "primary", "unique", "foreign", "check", "exclude", "like"}


def parse_columns(sql: str) -> list[Column]:
    """Columns of every CREATE TABLE and ALTER TABLE ... ADD COLUMN in ``sql``."""
    sql = _strip_sql_comments(sql)
    columns: list[Column] = []
    for match in _CREATE.finditer(sql):
        table = match.group(1).strip('"').split(".")[-1]
        depth, i = 1, match.end()
        while i < len(sql) and depth:
            depth += {"(": 1, ")": -1}.get(sql[i], 0)
            i += 1
        for element in _split_top_level(sql[match.end() : i - 1]):
            tokens = element.split()
            if tokens[0].lower() in _NOT_COLUMN or len(tokens) < 2:
                continue
            columns.append(Column(table, tokens[0].strip('"'), _type_of(tokens[1:]), element))
    for match in _ADD_COLUMN.finditer(sql):
        table = match.group(1).strip('"').split(".")[-1]
        definition = f"{match.group(2)} {match.group(3)}"
        columns.append(Column(table, match.group(2), _type_of(match.group(3).split()), definition))
    return columns


def _type_of(tokens: list[str]) -> str:
    first = tokens[0].lower()
    if first in {"character", "double", "timestamp", "time"} and len(tokens) > 1:
        first = f"{first} {tokens[1].lower()}"
    return first


def _capped(column: Column) -> bool:
    base = column.type.split("(")[0].rstrip("[]")
    if base in {"varchar", "character varying", "char", "character"} and "(" in column.type:
        return True
    pattern = rf"(char_length|octet_length|length)\s*\(\s*{re.escape(column.name)}\s*\)"
    return re.search(pattern, column.definition, re.IGNORECASE) is not None


def audit_columns(columns: Iterable[Column], source: str) -> list[Finding]:
    check = "A. Database"
    columns = list(columns)
    found: list[Finding] = []
    binary = [c for c in columns if c.type.rstrip("[]").split("(")[0] in BINARY_TYPES]
    media = [c for c in columns if MEDIA_NAME.search(c.name)]
    uncapped = [
        c for c in columns if c.type.rstrip("[]").split("(")[0] in UNCAPPED_TYPES and not _capped(c)
    ]
    found.append(
        Finding(check, f"{source}: no binary columns (bytea, oid, lo)", "FAIL", _cols(binary))
        if binary
        else Finding(
            check,
            f"{source}: no binary columns (bytea, oid, lo)",
            "PASS",
            f"{len(columns)} columns checked",
        )
    )
    found.append(
        Finding(check, f"{source}: no column named like media", "FAIL", _cols(media))
        if media
        else Finding(check, f"{source}: no column named like media", "PASS")
    )
    found.append(
        Finding(
            check,
            f"{source}: text/json columns have a length cap",
            "WARN",
            "uncapped (metadata, check by hand): " + _cols(uncapped),
        )
        if uncapped
        else Finding(check, f"{source}: text/json columns have a length cap", "PASS")
    )
    return found


def _cols(columns: Iterable[Column]) -> str:
    return ", ".join(f"{c.table}.{c.name} ({c.type})" for c in columns)


def audit_migrations(directory: Path = MIGRATIONS_DIR) -> list[Finding]:
    files = sorted(directory.glob("[0-9][0-9][0-9][0-9]_*.sql"))
    if not files:
        return [Finding("A. Database", "migrations", "FAIL", f"no migrations in {directory}")]
    columns = [c for f in files for c in parse_columns(f.read_text(encoding="utf-8"))]
    return audit_columns(columns, "migrations")


Query = Callable[[str, tuple], list[tuple]]


def audit_live(query: Query, schema: str) -> list[Finding]:
    """Live checks through ``query(sql, params) -> rows``. Identifiers are quoted."""
    check = "A. Database"
    rows = query(
        "SELECT table_name, column_name, data_type, udt_name FROM information_schema.columns"
        " WHERE table_schema = %s ORDER BY table_name, ordinal_position",
        (schema,),
    )
    columns = []
    for table, name, data_type, udt in rows:
        kind = udt.lstrip("_") + "[]" if data_type == "ARRAY" else data_type
        columns.append(Column(table, name, "oid" if udt == "oid" else kind, ""))
    found = [
        f
        for f in audit_columns(columns, f"live schema {schema}")
        if "length cap" not in f.item  # caps are CHECK constraints: covered offline
    ]
    if not columns:
        found.append(Finding(check, f"live schema {schema}", "FAIL", "no tables found"))
        return found

    largest, where = 0, ""
    for c in columns:
        if c.type.rstrip("[]") not in {"text", "json", "jsonb", "character varying"}:
            continue
        sql = f'SELECT coalesce(max(octet_length("{c.name}"::text)), 0) FROM "{schema}"."{c.table}"'
        (size,) = query(sql, ())[0]
        if size > largest:
            largest, where = size, f"{c.table}.{c.name}"
    found.append(
        Finding(
            check,
            f"live schema {schema}: largest stored text value",
            "FAIL",
            f"{where} holds {largest} bytes (> {MAX_VALUE_BYTES})",
        )
        if largest > MAX_VALUE_BYTES
        else Finding(
            check,
            f"live schema {schema}: largest stored text value",
            "PASS",
            f"{largest} bytes{f' ({where})' if where else ''}",
        )
    )
    (objects,) = query("SELECT count(*) FROM pg_largeobject_metadata", ())[0]
    found.append(
        Finding(
            check,
            "live: no large objects",
            "FAIL" if objects else "PASS",
            f"{objects} large objects",
        )
    )
    return found


def run_live(schema: str) -> list[Finding]:
    if str(ROOT / "scripts") not in sys.path:
        sys.path.insert(0, str(ROOT / "scripts"))
    from db_migrate import check_schema, connect, database_url, redact

    check_schema(schema)
    url = database_url()  # exits without echoing when unset
    try:
        with connect(url) as conn:

            def query(sql: str, params: tuple) -> list[tuple]:
                with conn.cursor() as cur:
                    cur.execute(sql, params)
                    return cur.fetchall()

            return audit_live(query, schema)
    except Exception as exc:  # noqa: BLE001 - report without the URL
        return [
            Finding(
                "A. Database",
                f"live schema {schema}",
                "FAIL",
                redact(f"{type(exc).__name__}: {exc}", url),
            )
        ]


# ---------------------------------------------------------------------------- B. logs


def _python_files(root: Path, dirs: Iterable[str]) -> list[Path]:
    out: list[Path] = []
    for d in dirs:
        base = root / d
        if base.is_file():
            out.append(base)
        elif base.is_dir():
            out.extend(p for p in sorted(base.rglob("*.py")) if "__pycache__" not in p.parts)
    return out


def _names_in(node: ast.AST) -> set[str]:
    names = set()
    for sub in ast.walk(node):
        if isinstance(sub, ast.Name):
            names.add(sub.id)
        elif isinstance(sub, ast.Attribute):
            names.add(sub.attr)
        elif (
            isinstance(sub, ast.Call)
            and isinstance(sub.func, ast.Attribute)
            and sub.func.attr in {"body", "read", "json", "form", "stream"}
        ):
            names.add(f"{sub.func.attr}()")
    return names


def _is_log_call(call: ast.Call) -> bool:
    func = call.func
    if not isinstance(func, ast.Attribute) or func.attr not in LOG_METHODS:
        return False
    target = func.value
    label = (
        target.id
        if isinstance(target, ast.Name)
        else target.attr
        if isinstance(target, ast.Attribute)
        else ""
    )
    if isinstance(target, ast.Call):  # get_logger().info / logging.getLogger(x).info
        inner = target.func
        label = inner.attr if isinstance(inner, ast.Attribute) else getattr(inner, "id", "")
    return "log" in label.lower()


def _sensitive(names: Iterable[str]) -> list[str]:
    return sorted(
        n for n in names if SENSITIVE_NAME.search(n) or n in {"body()", "read()", "form()"}
    )


def allowed_log_fields(root: Path = ROOT) -> tuple[str, ...]:
    path = root / LOGS_MODULE
    if not path.exists():
        return ()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "ALLOWED_FIELDS" for t in node.targets
        ):
            return tuple(ast.literal_eval(node.value))
    return ()


def _local_entrypoint_lines(tree: ast.AST) -> set[int]:
    """Lines inside a ``@app.local_entrypoint()`` function: that code runs on the
    operator's machine (``modal run``), not on the server, so its print() is not a
    server log. Its calls are still checked for bodies and bytes."""
    lines: set[int] = set()
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for dec in node.decorator_list:
            target = dec.func if isinstance(dec, ast.Call) else dec
            name = target.attr if isinstance(target, ast.Attribute) else getattr(target, "id", "")
            if name == "local_entrypoint":
                lines.update(range(node.lineno, (node.end_lineno or node.lineno) + 1))
    return lines


def audit_logs(root: Path = ROOT, dirs: Iterable[str] = LOG_SCAN_DIRS) -> list[Finding]:
    check = "B. Logs"
    found: list[Finding] = []
    allowed = allowed_log_fields(root)
    if not allowed:
        found.append(
            Finding(
                check,
                "log allow-list excludes body and media fields",
                "FAIL",
                f"ALLOWED_FIELDS not found in {LOGS_MODULE}",
            )
        )
    else:
        bad = _sensitive(allowed)
        found.append(
            Finding(check, "log allow-list excludes body and media fields", "FAIL", ", ".join(bad))
            if bad
            else Finding(
                check,
                "log allow-list excludes body and media fields",
                "PASS",
                f"{len(allowed)} fields",
            )
        )

    leaks, extras, prints, calls = [], [], [], 0
    for path in _python_files(root, dirs):
        rel = path.relative_to(root).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"))
        local = _local_entrypoint_lines(tree)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            is_print = isinstance(node.func, ast.Name) and node.func.id == "print"
            if not (is_print or _is_log_call(node)):
                continue
            calls += 1
            values = list(node.args) + [k.value for k in node.keywords if k.arg != "extra"]
            bad = _sensitive(n for v in values for n in _names_in(v))
            if bad:
                leaks.append(f"{rel}:{node.lineno} ({', '.join(bad)})")
            if is_print and node.lineno not in local:
                prints.append(f"{rel}:{node.lineno}")
            for k in node.keywords:
                if k.arg == "extra" and isinstance(k.value, ast.Dict):
                    for key in k.value.keys:
                        if isinstance(key, ast.Constant) and key.value not in allowed:
                            extras.append(f"{rel}:{node.lineno} ({key.value})")
                    bad = _sensitive(n for v in k.value.values for n in _names_in(v))
                    if bad:
                        leaks.append(f"{rel}:{node.lineno} extra ({', '.join(bad)})")
    found.append(
        Finding(
            check,
            "log and print calls never receive a body, bytes or upload",
            "FAIL",
            "; ".join(leaks),
        )
        if leaks
        else Finding(
            check,
            "log and print calls never receive a body, bytes or upload",
            "PASS",
            f"{calls} calls scanned",
        )
    )
    found.append(
        Finding(
            check,
            "extra= keys are in the log allow-list",
            "WARN",
            "dropped by the formatter: " + "; ".join(extras),
        )
        if extras
        else Finding(check, "extra= keys are in the log allow-list", "PASS")
    )
    found.append(
        Finding(check, "no print() in server code", "WARN", "; ".join(prints))
        if prints
        else Finding(check, "no print() in server code", "PASS")
    )
    return found


# ---------------------------------------------------------------------------- C. disk

_WRITE_ATTRS = {
    "write_bytes",
    "write_text",
    "imwrite",
    "mkstemp",
    "mkdtemp",
    "NamedTemporaryFile",
    "TemporaryFile",
    "SpooledTemporaryFile",
    "TemporaryDirectory",
    "copyfile",
    "copy",
    "copy2",
    "copyfileobj",
    "move",
}
_SAVE_MODULES = {"np", "numpy", "torch", "cv2", "Image", "img", "image", "pil"}


def _call_name(call: ast.Call) -> tuple[str, str]:
    func = call.func
    if isinstance(func, ast.Name):
        return "", func.id
    if isinstance(func, ast.Attribute):
        owner = func.value
        label = owner.id if isinstance(owner, ast.Name) else getattr(owner, "attr", "")
        return label, func.attr
    return "", ""


def _bytesio_names(tree: ast.AST) -> set[str]:
    """Names bound to ``io.BytesIO()``: saving an image into one stays in memory."""
    names = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Assign)
            and isinstance(node.value, ast.Call)
            and _call_name(node.value)[1] == "BytesIO"
        ):
            names |= {t.id for t in node.targets if isinstance(t, ast.Name)}
    return names


def _to_memory(call: ast.Call, in_memory: set[str]) -> bool:
    first = call.args[0] if call.args else None
    if isinstance(first, ast.Call) and _call_name(first)[1] == "BytesIO":
        return True
    return isinstance(first, ast.Name) and first.id in in_memory


def _open_mode(call: ast.Call) -> str:
    mode = call.args[1] if len(call.args) > 1 else None
    for k in call.keywords:
        if k.arg == "mode":
            mode = k.value
    return mode.value if isinstance(mode, ast.Constant) and isinstance(mode.value, str) else "r"


def audit_disk(root: Path = ROOT, dirs: Iterable[str] = SERVER_DIRS) -> list[Finding]:
    check = "C. Server disk"
    writes, volumes, stores, imports = [], [], [], []
    for path in _python_files(root, dirs):
        rel = path.relative_to(root).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"))
        in_memory = _bytesio_names(tree)
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                mod = node.module if isinstance(node, ast.ImportFrom) else None
                names = [a.name for a in node.names]
                if mod == "tempfile" or "tempfile" in names or "shutil" in names:
                    imports.append(f"{rel}:{node.lineno}")
            if not isinstance(node, ast.Call):
                continue
            owner, name = _call_name(node)
            where = f"{rel}:{node.lineno}"
            if (
                name == "open"
                and owner in {"", "io", "os", "Path"}
                and any(m in _open_mode(node) for m in "wax+")
            ):
                writes.append(f"{where} open({_open_mode(node)!r})")
            elif name in _WRITE_ATTRS and (name != "copy" or owner == "shutil"):
                if name != "move" or owner == "shutil":
                    writes.append(f"{where} {owner + '.' if owner else ''}{name}")
            elif name == "save" and owner in _SAVE_MODULES and not _to_memory(node, in_memory):
                writes.append(f"{where} {owner}.save")
            elif owner == "Volume" and name in {"from_name", "lookup", "persisted"}:
                vol = (
                    node.args[0].value
                    if node.args and isinstance(node.args[0], ast.Constant)
                    else "?"
                )
                if vol not in ALLOWED_VOLUMES:
                    volumes.append(f"{where} Volume {vol!r}")
            elif owner in {"Dict", "Queue", "NetworkFileSystem"} and name in {
                "from_name",
                "lookup",
                "persisted",
                "ephemeral",
            }:
                stores.append(f"{where} modal.{owner}")
    found = [
        Finding(
            check,
            "no file writes, temp files or image saves in server code",
            "FAIL",
            "; ".join(writes + imports),
        )
        if writes or imports
        else Finding(
            check,
            "no file writes, temp files or image saves in server code",
            "PASS",
            ", ".join(dirs),
        )
    ]
    found.append(
        Finding(check, "Modal Volumes hold model weights only", "FAIL", "; ".join(volumes))
        if volumes
        else Finding(
            check,
            "Modal Volumes hold model weights only",
            "PASS",
            "allowed: " + ", ".join(sorted(ALLOWED_VOLUMES)),
        )
    )
    found.append(
        Finding(check, "no Modal Dict, Queue or NetworkFileSystem", "FAIL", "; ".join(stores))
        if stores
        else Finding(check, "no Modal Dict, Queue or NetworkFileSystem", "PASS")
    )
    found.extend(audit_spool_guard(root))
    return found


# Upload routes whose multipart file parts Starlette would spool to disk: each must have a
# BodyLimit cap so an oversized body is refused before parsing (#79, #107).
UPLOAD_ROUTES = (
    ("POST", "/vision/frames"),
    ("POST", "/rooms/{room_id}/reference-frames"),
)


def _route_key(node: ast.expr) -> tuple[str, str] | None:
    """("POST", "/vision/frames") from a limits key such as ("POST", f"{API_PREFIX}/...")."""
    if not (isinstance(node, ast.Tuple) and len(node.elts) == 2):
        return None
    method, path = node.elts
    if not (isinstance(method, ast.Constant) and isinstance(method.value, str)):
        return None
    if isinstance(path, ast.Constant) and isinstance(path.value, str):
        text = path.value
    elif isinstance(path, ast.JoinedStr):
        # The literal parts after the prefix: f"{API_PREFIX}/rooms/{{room_id}}/x".
        text = "".join(
            v.value for v in path.values if isinstance(v, ast.Constant) and isinstance(v.value, str)
        )
    else:
        return None
    return method.value, text


def body_limit_installs(app_source: str) -> list[set[tuple[str, str]]]:
    """For each ``add_middleware(BodyLimit, limits={...})`` call, the routes it caps.

    An import or a mention of ``BodyLimit`` is not an installation; only the call is.
    """
    installs = []
    for node in ast.walk(ast.parse(app_source)):
        if not (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "add_middleware"
            and node.args
            and isinstance(node.args[0], ast.Name)
            and node.args[0].id == "BodyLimit"
        ):
            continue
        routes: set[tuple[str, str]] = set()
        for kw in node.keywords:
            if kw.arg == "limits" and isinstance(kw.value, ast.Dict):
                routes |= {k for k in map(_route_key, kw.value.keys) if k is not None}
        installs.append(routes)
    return installs


def audit_spool_guard(root: Path = ROOT) -> list[Finding]:
    """Starlette spools a multipart file part over 1 MB to a temp file before the route
    runs; the BodyLimit middleware (#79, #107) caps the body and each part first.

    These checks read the source only. The guard is verified by running the no-spool
    tests (``--run-tests``), which upload through the real app."""
    check = "C. Server disk"
    module = root / "backend/secondlook_api/body_limit.py"
    app = root / "backend/secondlook_api/app.py"
    source = app.read_text(encoding="utf-8") if app.exists() else ""
    installs = body_limit_installs(source) if module.exists() and source else []
    capped = set().union(*installs) if installs else set()
    missing = [f"{m} {p}" for m, p in UPLOAD_ROUTES if (m, p) not in capped]
    if installs:
        installed = Finding(
            check,
            "BodyLimit installed in create_app (static)",
            "PASS",
            "app.add_middleware(BodyLimit, ...) in app.py",
        )
    elif module.exists() and "BodyLimit" in source:
        installed = Finding(
            check,
            "BodyLimit installed in create_app (static)",
            "WARN",
            "BodyLimit is referenced in app.py but never installed",
        )
    else:
        installed = Finding(
            check,
            "BodyLimit installed in create_app (static)",
            "WARN",
            "not on this branch yet: lands with #79 / #107",
        )
    routes = Finding(
        check,
        "upload routes capped by BodyLimit (static)",
        "WARN" if missing else "PASS",
        ("no cap for " + ", ".join(missing))
        if missing
        else ", ".join(f"{m} {p}" for m, p in UPLOAD_ROUTES),
    )
    tests = (
        sorted(
            p.relative_to(root).as_posix()
            for p in (root / "tests" / "api").rglob("test_*.py")
            if "SpooledTemporaryFile" in p.read_text(encoding="utf-8")
        )
        if (root / "tests" / "api").is_dir()
        else []
    )
    return [
        installed,
        routes,
        Finding(
            check,
            "no-spool tests present",
            "PASS" if tests else "WARN",
            ", ".join(tests) if tests else "none yet (#79 / #107)",
        ),
    ]


SPOOL_VERIFIED = "BodyLimit guard verified: no-spool tests run"


def run_spool_tests(root: Path = ROOT) -> Finding:
    """The runtime check: the no-spool tests upload through the real app and fail if a
    part reaches a temp file. Only this gives the guard a PASS."""
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "tests/api", "-k", "spool"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    last = (proc.stdout.strip().splitlines() or ["no output"])[-1]
    return Finding("C. Server disk", SPOOL_VERIFIED, spool_status(proc.returncode, last), last)


def _count(summary: str, word: str) -> int:
    match = re.search(rf"(\d+) {word}", summary)
    return int(match.group(1)) if match else 0


def spool_status(returncode: int, summary: str) -> str:
    """Require real passing coverage for every selected no-spool test."""
    if returncode not in (0, 5):
        return "FAIL"
    incomplete = any(_count(summary, outcome) for outcome in ("skipped", "xfailed", "xpassed"))
    if returncode == 0 and _count(summary, "passed") > 0 and not incomplete:
        return "PASS"
    return "UNVERIFIED"


# ---------------------------------------------------------------------------- D. git


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-c", "core.ignorecase=false", *args],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )


def media_samples() -> list[str]:
    names = []
    for ext in MEDIA_EXTENSIONS:
        for variant in (ext, ext.upper(), ext.capitalize()):
            names += [f"photo.{variant}", f"app/assets/frames/x.{variant}"]
    return sorted(set(names))


def audit_git(root: Path = ROOT) -> list[Finding]:
    check = "D. Git"
    if _git(root, "rev-parse", "--is-inside-work-tree").returncode != 0:
        return [Finding(check, "git checks", "SKIP", "not a git work tree")]
    samples = media_samples()
    # Bytes, not text: in text mode Windows sends "\r\n" and git then matches nothing.
    proc = subprocess.run(
        ["git", "-c", "core.ignorecase=false", "check-ignore", "--no-index", "--stdin"],
        cwd=root,
        input=("\n".join(samples) + "\n").encode(),
        capture_output=True,
        check=False,
    )
    ignored = set(proc.stdout.decode().split())
    missing = sorted({s.rsplit(".", 1)[1] for s in samples if s not in ignored})
    tracked = [
        f
        for f in _git(root, "ls-files").stdout.splitlines()
        if "." in f and f.rsplit(".", 1)[1].lower() in MEDIA_EXTENSIONS
    ]
    return [
        Finding(
            check,
            ".gitignore ignores media in any letter case",
            "FAIL",
            "not ignored: ." + ", .".join(missing),
        )
        if missing
        else Finding(
            check,
            ".gitignore ignores media in any letter case",
            "PASS",
            f"{len(MEDIA_EXTENSIONS)} extensions x 3 cases",
        ),
        Finding(check, "no media file tracked", "FAIL", ", ".join(tracked))
        if tracked
        else Finding(check, "no media file tracked", "PASS"),
    ]


# ---------------------------------------------------------------------------- report


def run_offline(root: Path = ROOT) -> list[Finding]:
    return [
        *audit_migrations(root / "db" / "migrations"),
        *audit_logs(root),
        *audit_disk(root),
        *audit_git(root),
    ]


def to_markdown(findings: list[Finding]) -> str:
    lines = ["| Check | Item | Result | Detail |", "|---|---|---|---|"]
    for f in findings:
        detail = f.detail.replace("|", "\\|")
        lines.append(f"| {f.check} | {f.item} | **{f.status}** | {detail} |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--live", action="store_true", help="also query the database")
    parser.add_argument("--schema", default="test", help="schema for --live (test|public)")
    parser.add_argument("--run-tests", action="store_true", help="also run the no-spool tests")
    parser.add_argument("--markdown", type=Path, help="write the result table here")
    args = parser.parse_args(argv)

    findings = run_offline()
    if args.run_tests:
        findings.append(run_spool_tests())
    else:
        findings.append(
            Finding("C. Server disk", SPOOL_VERIFIED, "UNVERIFIED", "not run: pass --run-tests")
        )
    if args.live:
        findings.extend(run_live(args.schema))

    table = to_markdown(findings)
    print(table, end="")
    if args.markdown:
        args.markdown.write_text(table, encoding="utf-8")
    failed = [f for f in findings if f.status == "FAIL"]
    counts = {s: sum(f.status == s for f in findings) for s in ("PASS", "WARN", "FAIL", "SKIP", "UNVERIFIED")}
    print("summary: " + ", ".join(f"{k} {v}" for k, v in counts.items()))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
