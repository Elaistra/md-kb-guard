"""Lexical paths for link identity, physical checks for filesystem operations."""
import fnmatch
import os
import stat
import tempfile
from functools import lru_cache
from pathlib import Path


def norm_case(text: str) -> str:
    return text.casefold() if os.name == "nt" else text


def absolute(path, base=None):
    return Path(os.path.abspath((base or Path.cwd()) / path))


def path_key(path):
    return norm_case(absolute(path).as_posix())


def within(path, root):
    value, prefix = path_key(path), path_key(root)
    return value == prefix or value.startswith(prefix.rstrip("/") + "/")


@lru_cache(maxsize=None)
def glob_match(parts, patterns):
    """Both arguments are tuples of path components."""
    if not patterns:
        return not parts
    if patterns[0] == "**":
        return glob_match(parts, patterns[1:]) or (
            bool(parts) and glob_match(parts[1:], patterns)
        )
    return (bool(parts)
            and fnmatch.fnmatchcase(norm_case(parts[0]), norm_case(patterns[0]))
            and glob_match(parts[1:], patterns[1:]))


def is_junction(path):
    return getattr(path, "is_junction", lambda: False)()


_WIN_LINK_REPARSE_TAGS = {0xA000000C, 0xA0000003}


def is_link_or_reparse(path):
    if os.path.islink(path) or is_junction(path):
        return True
    try:
        info = os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return False
    attrs = getattr(info, "st_file_attributes", 0) or 0
    flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    if not (attrs & flag):
        return False
    tag = getattr(info, "st_reparse_tag", 0)
    if isinstance(tag, int) and tag != 0:
        return tag in _WIN_LINK_REPARSE_TAGS
    return True


def _is_os_root_symlink(path):
    if os.name == "nt":
        return False
    return len(path.parts) == 2 and path.parts[0] == "/" and path.parts[1] in ("tmp", "var", "etc")


def unsafe_path(path, root=None):
    if is_link_or_reparse(path):
        return True
    stop = path_key(root) if root is not None and within(path, root) else None
    for parent in path.parents:
        if stop is not None and path_key(parent) == stop:
            break
        if _is_os_root_symlink(parent):
            continue
        if is_link_or_reparse(parent):
            return True
    return False


def nearest_existing_parent(path):
    for parent in path.parents:
        if os.path.lexists(parent):
            return parent
    raise ValueError(f"No existing parent for {path}")


def check_device(source, destination):
    if not os.path.lexists(source) or unsafe_path(source) or unsafe_path(destination):
        raise ValueError("Missing source or unsafe link in move path")
    parent = nearest_existing_parent(destination)
    if not parent.is_dir() or os.lstat(source).st_dev != os.lstat(parent).st_dev:
        raise ValueError("Move requires a directory on the same filesystem")


def regular(path, *, single=False):
    if unsafe_path(path):
        raise ValueError(f"Refusing link or reparse point: {path}")
    info = os.lstat(path)
    if not stat.S_ISREG(info.st_mode) or (single and info.st_nlink != 1):
        raise ValueError(f"Unsafe file type or link count: {path}")
    return info


def read_markdown(path):
    regular(path)
    return path.read_bytes().decode("utf-8-sig")


def snapshot(path):
    """Return bytes or None for a missing file. Never follow a linked output."""
    if unsafe_path(path):
        raise ValueError(f"Unsafe output path: {path}")
    if not os.path.lexists(path):
        return None
    regular(path, single=True)
    return path.read_bytes()


def atomic_write(path, data, expected):
    """Replace only the version we inspected. Create new files without clobbering."""
    if snapshot(path) != expected:
        raise OSError(f"File changed before write: {path}")
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".guard-", delete=False) as stream:
        temp = Path(stream.name)
        try:
            stream.write(data)
            stream.close()
            if expected is not None:
                os.chmod(temp, stat.S_IMODE(os.lstat(path).st_mode))
            elif os.name != "nt":
                mask = os.umask(0)
                os.umask(mask)
                os.chmod(temp, 0o666 & ~mask)
            if snapshot(path) != expected:
                raise OSError(f"Concurrent change: {path}")
            if expected is None:
                try:
                    os.link(temp, path)
                except OSError:
                    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
                    try:
                        os.write(fd, data)
                    finally:
                        os.close(fd)
            else:
                os.replace(temp, path)
        finally:
            stream.close()
            temp.unlink(missing_ok=True)
