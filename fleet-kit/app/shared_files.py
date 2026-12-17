"""Shared file library: tenant-scoped files for the app and the agents.

One library per tenant. The app uploads/downloads with the tenant key,
any Active agent with its agent key (both pass require_api_key); another
tenant's file id is a 404, never a 403, so ids do not leak across
tenants. Bytes live on disk under the Hub data directory
(config.FILES_DIR, default "<db dir>/shared-files/<tenant_id>/<file_id>")
-- never in git; metadata lives in the shared_files table.

Limits (config.py, enforced here and at the API, Chinese errors):
  - one file <= FILE_MAX_BYTES (default 25 MiB)
  - one tenant <= FILE_TENANT_MAX_BYTES total (default 500 MiB)
  - one tenant <= FILE_TENANT_MAX_COUNT files (default 1000)
  - type: extension allowlist below (documents / images / text / code /
    archives / audio / video). Executables and installers (.exe .dll
    .bat .cmd .ps1 .msi .dmg .apk ...) are refused; a small set of
    extensionless names (README, LICENSE, Dockerfile, Makefile,
    CHANGELOG) is allowed. ".env*" is refused outright -- secrets do
    not belong in a shared library.

Path traversal: the user-supplied name is display metadata only. It is
sanitized (directory parts, control characters and leading dots
stripped, Windows reserved names refused) and never reaches the disk;
the on-disk name is the server-generated file id, downloads resolve by
id inside the tenant directory with a containment check, and the
download is always an attachment with nosniff.
"""
import hashlib
import ipaddress
import os
import re
import unicodedata
from urllib.parse import unquote, urlparse
import uuid
from pathlib import Path

from app import config
from app import storage

# Extension allowlist (lowercase, no dot). Keep in sync with the app page
# hint and docs/shared-files.md; GET /files returns this list so clients
# never hard-code a stale copy.
ALLOWED_EXTENSIONS = frozenset({
    # text / documents
    "txt", "md", "markdown", "rst", "log", "csv", "tsv", "json", "jsonl",
    "xml", "yaml", "yml", "toml", "ini", "cfg", "pdf",
    "doc", "docx", "xls", "xlsx", "ppt", "pptx", "odt", "ods", "odp",
    "rtf", "epub",
    # images
    "png", "jpg", "jpeg", "gif", "webp", "svg", "bmp", "ico", "avif",
    # code / scripts (shared as text, never executed by the Hub)
    "py", "js", "ts", "tsx", "jsx", "dart", "html", "htm", "css", "scss",
    "sh", "bash", "zsh", "sql", "c", "h", "cpp", "hpp", "java", "go",
    "rs", "rb", "php", "swift", "kt", "diff", "patch",
    # archives
    "zip", "tar", "gz", "tgz", "bz2", "xz", "7z", "rar",
    # audio / video
    "mp3", "wav", "ogg", "m4a", "flac", "mp4", "mov", "webm", "mkv",
})

# Extensionless names that are plain text by convention.
ALLOWED_EXTENSIONLESS = frozenset({
    "readme", "license", "licence", "dockerfile", "makefile", "changelog",
    "authors", "notice", "copying",
})

MAX_NAME_CHARS = 180

_WINDOWS_RESERVED = frozenset(
    {"con", "prn", "aux", "nul"}
    | {f"com{i}" for i in range(1, 10)}
    | {f"lpt{i}" for i in range(1, 10)}
)
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
_CONTENT_TYPE_RE = re.compile(r"^[a-z0-9][a-z0-9!#$&^_.+-]*/[a-z0-9][a-z0-9!#$&^_.+-]*$")


class FileLibraryError(ValueError):
    """Refused upload/access; ``status`` is the HTTP status and the
    message is the user-facing Chinese detail."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def _mb(nbytes):
    return f"{nbytes / (1024 * 1024):g} MB"


def limits():
    return {
        "max_file_bytes": config.FILE_MAX_BYTES,
        "max_tenant_bytes": config.FILE_TENANT_MAX_BYTES,
        "max_tenant_files": config.FILE_TENANT_MAX_COUNT,
        "allowed_extensions": sorted(ALLOWED_EXTENSIONS),
    }


def sanitize_filename(raw):
    """Display name from user input, or raise FileLibraryError (400).

    Strips any directory part (both separators), control characters and
    leading dots/spaces; refuses empty names, ".env*", Windows reserved
    names and names over MAX_NAME_CHARS. The result is metadata only --
    it is never used as a disk path."""
    name = (raw or "").replace("\\", "/").rsplit("/", 1)[-1]
    if _CONTROL_CHARS.sub("", name).strip().lower().startswith(".env"):
        raise FileLibraryError(
            400, "不允许上传 .env 类文件, 密钥不要放进共享文件库")
    name = _CONTROL_CHARS.sub("", name).strip().lstrip(".").strip()
    if not name:
        raise FileLibraryError(400, "文件名不能为空")
    if len(name) > MAX_NAME_CHARS:
        raise FileLibraryError(
            400, f"文件名太长, 最多 {MAX_NAME_CHARS} 个字符")
    stem = name.split(".", 1)[0].strip().lower()
    if stem in _WINDOWS_RESERVED:
        raise FileLibraryError(400, f"文件名 {name} 是系统保留名, 请换一个名字")
    return name


def check_extension(name):
    """Enforce the type allowlist on the sanitized name (400, Chinese)."""
    if "." in name:
        ext = name.rsplit(".", 1)[-1].lower()
        if ext in ALLOWED_EXTENSIONS:
            return ext
        raise FileLibraryError(
            400,
            f"不支持的文件类型 .{ext}: 只允许文档、图片、文本、代码、"
            "压缩包、音频和视频, 可执行文件和安装包不能上传")
    if name.lower() in ALLOWED_EXTENSIONLESS:
        return ""
    raise FileLibraryError(
        400,
        "不支持无扩展名的文件: 请带上扩展名 (如 .txt、.md、.pdf、.png、.zip), "
        "只有 README、LICENSE、Dockerfile、Makefile、CHANGELOG 可以不带")


def normalize_content_type(raw):
    """Declared Content-Type kept as metadata; anything malformed falls
    back to application/octet-stream. Downloads always serve
    application/octet-stream + attachment, so this never drives how a
    browser renders the bytes."""
    value = (raw or "").split(";", 1)[0].strip().lower()
    if _CONTENT_TYPE_RE.match(value):
        return value
    return "application/octet-stream"


def files_root():
    """Hub data directory for file bytes: AI_FLEET_FILES_DIR when set,
    else "shared-files" next to the database file."""
    if config.FILES_DIR and config.FILES_DIR.strip():
        return Path(config.FILES_DIR.strip())
    return Path(config.DATABASE_PATH).parent / "shared-files"


def _tenant_dir(tenant_id):
    # tenant_id already matches TENANT_ID_PATTERN (no separators), but the
    # containment check keeps this safe even if that ever loosens.
    root = files_root().resolve()
    target = (root / tenant_id).resolve()
    if target.parent != root:
        raise FileLibraryError(400, "租户标识不合法")
    return target


def _disk_path(row):
    """On-disk path for a metadata row, by id only, containment-checked."""
    directory = _tenant_dir(row["tenant_id"])
    target = (directory / row["storage_name"]).resolve()
    if target.parent != directory:
        raise FileLibraryError(404, "文件不存在或不属于当前租户")
    return target


def public(row):
    return {
        "file_id": row["file_id"],
        "name": row["name"],
        "content_type": row["content_type"],
        "size": row["size"],
        "sha256": row["sha256"],
        "uploaded_by_kind": row["uploaded_by_kind"],
        "uploaded_by_agent_id": row["uploaded_by_agent_id"],
        "project_id": row.get("project_id"),
        "source_url": row.get("source_url") or "",
        "kind": "web" if (row.get("source_url") or "") else "file",
        "created_at": row["created_at"],
    }


def list_files(tenant_id, project_id=None):
    return {
        "files": [public(r) for r in
                  storage.list_shared_files(tenant_id, project_id)],
        "usage": storage.shared_files_usage(tenant_id),
        "limits": limits(),
    }


def get_file(tenant_id, file_id):
    row = storage.get_shared_file(file_id, tenant_id)
    if row is None:
        raise FileLibraryError(404, "文件不存在或不属于当前租户")
    return row


def new_upload_temp(tenant_id):
    """A temp path inside the tenant directory for streaming one upload.
    Same directory as the final file so the finalize rename is atomic."""
    directory = _tenant_dir(tenant_id)
    directory.mkdir(parents=True, exist_ok=True)
    return directory / f".upload-{uuid.uuid4().hex}.tmp"


def check_declared_size(content_length):
    """Fast refusal when the client declares an over-limit length; the
    streaming counter in the endpoint is the real enforcement."""
    if content_length is not None and content_length > config.FILE_MAX_BYTES:
        raise FileLibraryError(
            413,
            f"文件太大: 单个文件最多 {_mb(config.FILE_MAX_BYTES)}, "
            f"这个文件有 {_mb(content_length)}")


def too_large(size):
    return FileLibraryError(
        413,
        f"文件太大: 单个文件最多 {_mb(config.FILE_MAX_BYTES)}, "
        f"这个文件已经超过上限 ({_mb(size)}+)")


def finalize_upload(auth, name, content_type, temp_path, size, sha256,
                    project_id=None, source_url=''):
    """Move a fully streamed temp file into the library: quota-checked
    metadata insert first (atomic in storage), then the rename; any
    failure removes both the row and the temp bytes. Returns the public
    metadata dict."""
    tenant_id = auth["tenant_id"]
    file_id = str(uuid.uuid4())
    try:
        row = storage.insert_shared_file(
            file_id, tenant_id, name, content_type, size, sha256,
            storage_name=file_id,
            uploaded_by_kind=auth.get("auth_kind") or "tenant",
            uploaded_by_agent_id=auth.get("agent_id"),
            max_count=config.FILE_TENANT_MAX_COUNT,
            max_total_bytes=config.FILE_TENANT_MAX_BYTES,
            project_id=project_id, source_url=source_url,
        )
    except storage.SharedFileQuotaError as exc:
        Path(temp_path).unlink(missing_ok=True)
        if exc.kind == "count":
            raise FileLibraryError(
                409,
                f"文件数量已达上限: 每个租户最多 "
                f"{config.FILE_TENANT_MAX_COUNT} 个文件, 请先删除不用的文件"
            ) from None
        raise FileLibraryError(
            413,
            f"共享文件库空间不足: 每个租户最多 "
            f"{_mb(config.FILE_TENANT_MAX_BYTES)}, 请先删除不用的文件") from None
    try:
        os.replace(temp_path, _disk_path(row))
    except OSError:
        storage.delete_shared_file(file_id, tenant_id)
        Path(temp_path).unlink(missing_ok=True)
        raise FileLibraryError(500, "文件保存失败, 请重试") from None
    return public(row)


def download_path(tenant_id, file_id):
    """(row, path) for a download; 404 cross-tenant/unknown, 410 when
    the metadata survived but the bytes are gone from disk."""
    row = get_file(tenant_id, file_id)
    path = _disk_path(row)
    if not path.is_file():
        raise FileLibraryError(410, "文件内容已丢失, 请重新上传")
    return row, path


def delete_file(tenant_id, file_id):
    """Remove metadata + bytes. Returns the deleted public metadata."""
    row = storage.delete_shared_file(file_id, tenant_id)
    if row is None:
        raise FileLibraryError(404, "文件不存在或不属于当前租户")
    try:
        _disk_path(row).unlink(missing_ok=True)
    except (OSError, FileLibraryError):
        # Metadata is already gone (the file is deleted from the user's
        # point of view); a stray byte file is invisible and uncounted.
        pass
    return public(row)



def _whatwg_ipv4(host):
    """Parse a host as a WHATWG IPv4 literal (1-4 parts, each decimal /
    octal / hex, single-integer form included). Returns an IPv4Address,
    None when the host is not a numeric literal at all, and raises
    FileLibraryError for numeric literals browsers reject as invalid."""
    parts = host.split(".")
    if not 1 <= len(parts) <= 4:
        return None
    values = []
    for part in parts:
        if not part:
            return None
        try:
            if part.lower().startswith("0x"):
                if not re.fullmatch(r"0[xX][0-9a-fA-F]+", part):
                    return None
                values.append(int(part, 16))
            elif re.fullmatch(r"0[0-7]+", part):
                values.append(int(part, 8))
            elif re.fullmatch(r"[0-9]+", part):
                values.append(int(part, 10))
            else:
                return None
        except ValueError:
            return None
    # WHATWG range rules: all but the last part are single bytes, the
    # last part fills the remaining bytes.
    if any(v > 255 for v in values[:-1]) or values[-1] >= 256 ** (5 - len(values)):
        raise FileLibraryError(400, "网页链接不合法, 请粘贴完整的 http 或 https 链接")
    addr = values[-1]
    for i, v in enumerate(values[:-1]):
        addr += v << (8 * (3 - i))
    return ipaddress.IPv4Address(addr)


def validate_web_url(raw):
    """Web material URL: http/https only, no credentials, no local or
    private literal hosts. The Hub never fetches it (no SSRF surface);
    it is stored as a link material agents/users open themselves.
    Hosts are canonicalized the way browsers resolve them (percent
    decoding, NFKC, trailing dot, WHATWG IPv4 forms) before judging,
    so 2130706433 / 0x7f.1 / 0177.0.0.1 / fullwidth digits cannot
    smuggle a loopback literal past the check."""
    if not isinstance(raw, str):
        raise FileLibraryError(400, "网页链接不合法, 请粘贴完整的 http 或 https 链接")
    url = raw.strip()
    if not url or len(url) > 2048 or _CONTROL_CHARS.search(url):
        raise FileLibraryError(400, "网页链接不合法, 请粘贴完整的 http 或 https 链接")
    try:
        # urlparse itself raises ValueError on malformed bracketed hosts
        # (e.g. http://[::1, http://[]/); .hostname/.port can too. Bad
        # input fails closed with 400 on this endpoint, never 500.
        parsed = urlparse(url)
        scheme = parsed.scheme
        hostname = parsed.hostname
        username = parsed.username
        password = parsed.password
        port = parsed.port
    except ValueError:
        raise FileLibraryError(
            400, "网页链接不合法, 请粘贴完整的 http 或 https 链接") from None
    if scheme not in ("http", "https") or not hostname:
        raise FileLibraryError(400, "只支持 http 或 https 网页链接")
    if username or password:
        raise FileLibraryError(400, "网页链接不能带账号密码, 请去掉后再添加")
    if port is not None and not 1 <= port <= 65535:
        raise FileLibraryError(400, "网页链接端口不合法")
    host = hostname
    for _ in range(3):
        decoded = unquote(host)
        if decoded == host:
            break
        host = decoded
    host = unicodedata.normalize("NFKC", host).lower()
    host = host.replace("\u3002", ".").replace("\uff0e", ".").replace("\uff61", ".")
    host = host.rstrip(".")
    if not host or any(c in host for c in "/\\@#?[]% \t"):
        raise FileLibraryError(400, "网页链接不合法, 请粘贴完整的 http 或 https 链接")
    if host == "localhost" or host.endswith(
            (".localhost", ".local", ".internal")):
        raise FileLibraryError(400, "不能添加本机或内网网页链接")
    ip = _whatwg_ipv4(host)
    if ip is None:
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            ip = None
    if ip is not None:
        mapped = getattr(ip, "ipv4_mapped", None)
        if mapped is not None:
            ip = mapped
        if not ip.is_global:
            raise FileLibraryError(400, "不能添加本机或内网网页链接")
    return url

def create_web_material(auth, url, title="", project_id=None):
    """Store a web link as a small .url material in the same library,
    so listing/download/quota/audit share one path. No fetching."""
    clean_url = validate_web_url(url)
    host = urlparse(clean_url).hostname or "web"
    name = sanitize_filename((title or "").strip() or host)
    if "." not in name:
        name = f"{name}.url"
    elif not name.lower().endswith(".url"):
        name = f"{name}.url"
    body = f"[InternetShortcut]\nURL={clean_url}\n".encode("utf-8")
    temp_path = new_upload_temp(auth["tenant_id"])
    temp_path.write_bytes(body)
    return finalize_upload(
        auth, name, "text/uri-list", temp_path, len(body),
        hashlib.sha256(body).hexdigest(),
        project_id=project_id, source_url=clean_url)
