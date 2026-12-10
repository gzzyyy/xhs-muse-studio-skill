"""Read local or public GitHub asset packs without running their contents."""

from contextlib import contextmanager
from pathlib import Path, PurePosixPath
import re
import stat
import tarfile
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zipfile import BadZipFile, ZipFile, is_zipfile

from library_ingest import MAX_IMAGE, import_assets
from workspace import IMAGE_EXTS, within

ROLES = {
    "character": {"character", "characters", "人物", "人物图"},
    "wardrobe": {"wardrobe", "outfit", "outfits", "服装", "服装图"},
    "background": {"background", "backgrounds", "real_backgrounds", "场景", "背景"},
    "pose": {"pose", "poses", "pose_library", "pose_thumbs", "动作", "姿势"},
}
MAX_ARCHIVE = 512 * 1024 * 1024
MAX_FILES = 5000
CHUNK_SIZE = 1024 * 1024
ARCHIVE_HOSTS = {"api.github.com", "codeload.github.com"}


def relative_path(value):
    normalized = value.replace("\\", "/")
    path = PurePosixPath(normalized)
    if (not path.parts or path.is_absolute() or any(
        part in {"..", "."} or part.endswith((".", " ")) or re.search(r'[<>:"|?*\x00-\x1f]', part)
        or re.fullmatch(r"(?:con|nul|prn|aux|com[1-9¹²³]|lpt[1-9¹²³])(?:\..*)?", part, re.I)
        for part in path.parts
    )):
        raise ValueError("素材包含有无效的相对路径。")
    return path.as_posix()


def github_archive(source, ref):
    parts = urlsplit(source)
    match = re.fullmatch(r"/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/?", parts.path)
    if (parts.scheme != "https" or parts.netloc != "github.com" or parts.query or parts.fragment or not match
            or any(value in {".", ".."} for value in match.groups())):
        raise ValueError("请提供 GitHub 仓库首页 HTTPS 链接。分支或提交用 --ref 指定。")
    owner, repo = match.groups()
    suffix = "/" + quote(ref, safe="") if ref else ""
    return f"https://api.github.com/repos/{owner}/{repo.removesuffix('.git')}/zipball{suffix}"


class ArchiveRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if target.scheme != "https" or target.netloc not in ARCHIVE_HOSTS:
            raise ValueError("GitHub 压缩包跳转到了不支持的地址。")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def stream_file(stream, output, limit):
    output.parent.mkdir(parents=True, exist_ok=True)
    total = 0
    with output.open("wb") as target:
        while chunk := stream.read(CHUNK_SIZE):
            total += len(chunk)
            if total > limit:
                raise ValueError("素材包或图片超过支持的大小。")
            target.write(chunk)
    return total


def extract_images(path, target):
    image_count = total = 0
    extracted = set()

    def save(name, size, open_member):
        nonlocal image_count, total
        relative = relative_path(name)
        if Path(relative).suffix.lower() not in IMAGE_EXTS:
            return
        if relative.casefold() in extracted:
            raise ValueError("素材包内有重名图片。")
        extracted.add(relative.casefold())
        image_count += 1
        if image_count > MAX_FILES or size > MAX_IMAGE or total + size > MAX_ARCHIVE:
            raise ValueError("素材包的图片数量或解压大小超过上限。")
        with open_member() as stream:
            total += stream_file(stream, within(target, relative), min(MAX_IMAGE, MAX_ARCHIVE - total))

    try:
        if is_zipfile(path):
            with ZipFile(path) as archive:
                for member in archive.infolist():
                    if not member.is_dir() and not stat.S_ISLNK(member.external_attr >> 16):
                        save(member.filename, member.file_size, lambda: archive.open(member))
        else:
            with tarfile.open(path, "r|*") as archive:
                scanned_bytes = 0
                for member in archive:
                    scanned_bytes += member.size
                    if scanned_bytes > MAX_ARCHIVE:
                        raise ValueError("TAR 解压大小超过 512 MiB。")
                    if member.isfile():
                        save(member.name, member.size, lambda: archive.extractfile(member))
    except (BadZipFile, tarfile.TarError, EOFError, RuntimeError) as error:
        raise ValueError("无法读取素材压缩包。请使用普通 ZIP、TAR 或 TAR.GZ 文件。") from error


def asset_role(path):
    for part in reversed(path.parts[:-1]):
        for role, names in ROLES.items():
            if part.casefold() in names:
                return role
    return None


@contextmanager
def pack_directory(args):
    remote = args.source.startswith(("http://", "https://"))
    source = None if remote else Path(args.source).expanduser().resolve()
    if source is not None and source.is_dir():
        yield source
        return
    if source is not None and not source.is_file():
        raise FileNotFoundError(f"找不到素材包 {source}。")
    with TemporaryDirectory(prefix="xhs-assets-") as temporary:
        target = Path(temporary) / "assets"
        target.mkdir()
        if remote:
            url = github_archive(args.source, args.ref)
            source = target.parent / "github.zip"
            request = Request(url, headers={"User-Agent": "xhs-muse-studio"})
            with build_opener(ArchiveRedirect()).open(request, timeout=30) as response:
                stream_file(response, source, MAX_ARCHIVE)
        if source.stat().st_size > MAX_ARCHIVE:
            raise ValueError("压缩包超过 512 MiB。")
        extract_images(source, target)
        children = list(target.iterdir())
        if len(children) == 1 and children[0].is_dir() and (remote or not asset_role(children[0].relative_to(target) / "placeholder")):
            target = children[0]
        yield target


def import_pack(args):
    if args.ref and not args.source.startswith("https://github.com/"):
        raise ValueError("--ref 用于 GitHub 仓库链接。")
    groups = {role: [] for role in ROLES}
    unmatched = 0
    source = {"repository": args.source, **({"ref": args.ref} if args.ref else {})} if args.source.startswith("https://") else {
        "pack": Path(args.source).name,
    }
    with pack_directory(args) as root:
        directory = within(root, relative_path(args.subdir)) if args.subdir else root
        if not directory.is_dir():
            raise FileNotFoundError("素材包中找不到所选子目录。")
        for file in sorted(directory.rglob("*")):
            if file.suffix.lower() not in IMAGE_EXTS or not file.is_file() or not file.resolve().is_relative_to(directory):
                continue
            role = args.kind or asset_role(Path(root.name) / file.relative_to(root))
            if role:
                groups[role].append(file)
            else:
                unmatched += 1
        if not any(groups.values()):
            reason = "找到图片，请用 --kind 指定要导入的素材库。" if unmatched else "素材包没有支持的图片。"
            return {"ok": False, "reason": reason, "unmatched": unmatched}
        imports = {}
        errors = []
        for role, files in groups.items():
            if not files:
                continue
            options = SimpleNamespace(kind=role, title="", category=args.category, source_type="photo", lighting="overcast",
                                      max_framing="full", anchors="none", lighting_reference=None)
            result = import_assets(options, files=files, pack_root=root, pack_source=source)
            errors.extend(result.get("errors", []))
            imports[role] = result
    return {"ok": any(result.get("ok") for result in imports.values()), "imports": imports,
            "unmatched": unmatched, "errors": errors}
