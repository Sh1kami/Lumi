"""Linux-only offline installation staging proof-of-concept; no network or execution."""
from __future__ import annotations

import argparse
import ctypes
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import sys
import uuid
import zipfile

from planner import InvalidPack, MAX_UNPACKED, MAX_SINGLE, inspect, key, require

CHUNK = 1024 * 1024
# Linux prototype, intentionally not pretending to be safe on Windows.
# Windows native implementation needs handle-relative NT path/reparse protection.
DIR_FLAGS = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
FILE_FLAGS = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)

class InstallError(ValueError):
    pass

def guard(ok, message):
    if not ok:
        raise InstallError(message)

def no_replace(src_fd, src, dst_fd, dst):
    """Kernel-enforced no-replace atomic rename, never a check-then-overwrite."""
    guard(sys.platform.startswith("linux"), "safe commit unavailable on this platform")
    libc = ctypes.CDLL(None, use_errno=True)
    fn = getattr(libc, "renameat2", None)
    guard(fn is not None, "atomic no-replace rename unavailable")
    fn.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    fn.restype = ctypes.c_int
    if fn(src_fd, os.fsencode(src), dst_fd, os.fsencode(dst), 1) != 0:
        number = ctypes.get_errno()
        if number in (errno.EEXIST, errno.ENOTEMPTY):
            raise InstallError("destination already exists")
        raise OSError(number, os.strerror(number))

def strict_key(path):
    normalized = key(path)
    for part in path.split("/"):
        # Conservative Windows device spelling (including names with spaces before extension).
        stem = part.split(".")[0].rstrip(" ").upper()
        guard(stem not in {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$", "CLOCK$",
                          *(f"COM{i}" for i in "123456789¹²³"), *(f"LPT{i}" for i in "123456789¹²³")},
              "reserved Windows device")
        guard(not part.casefold().startswith(".lumi-part-"), "reserved staging namespace")
    return normalized

def private_directory(fd):
    details = os.fstat(fd)
    guard(details.st_uid == os.geteuid() and not details.st_mode & 0o022,
          "cache and instance directories must be owned by current user and not group/world writable")

def directory(path):
    """Open every component without following symlinks; subsequent IO uses dirfds."""
    guard(sys.platform.startswith("linux") and hasattr(os, "O_NOFOLLOW") and hasattr(os, "O_DIRECTORY"),
          "safe staging unsupported on this platform")
    absolute = Path(os.path.abspath(path))
    fd = os.open("/", DIR_FLAGS)
    try:
        for part in absolute.parts[1:]:
            next_fd = os.open(part, DIR_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = next_fd
        return fd
    except BaseException:
        os.close(fd)
        raise

def regular_read(parent_fd, name):
    fd = os.open(name, FILE_FLAGS, dir_fd=parent_fd)
    try:
        details = os.fstat(fd)
        guard(stat.S_ISREG(details.st_mode) and details.st_nlink == 1,
              "source is not a single-link regular file")
        return os.fdopen(fd, "rb"), details.st_size
    except BaseException:
        os.close(fd)
        raise

def exclusive_file(parent_fd, name):
    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                 mode=0o600, dir_fd=parent_fd)
    return os.fdopen(fd, "wb")

def parent_dir(base_fd, rel):
    strict_key(rel)  # validates Windows-compatible path spelling and segments
    parts = rel.split("/")
    fd = os.dup(base_fd)
    try:
        for part in parts[:-1]:
            try:
                os.mkdir(part, mode=0o700, dir_fd=fd)
                os.fsync(fd)
            except FileExistsError:
                pass
            next_fd = os.open(part, DIR_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = next_fd
        return fd, parts[-1]
    except BaseException:
        os.close(fd)
        raise

def copy_verified(source, dest, size, max_size, expected=None):
    """Streaming bounded copy. Expected hash formats already checked by planner."""
    guard(type(size) is int and 0 <= size <= max_size, "file size outside allowed bounds")
    sha512, sha1, sha256 = hashlib.sha512(), hashlib.sha1(), hashlib.sha256()
    remaining = size
    while remaining:
        payload = source.read(min(CHUNK, remaining))
        guard(bool(payload), "short file")
        guard(len(payload) <= remaining, "oversized read")
        dest.write(payload)
        sha512.update(payload)
        sha1.update(payload)
        sha256.update(payload)
        remaining -= len(payload)
    guard(not source.read(1), "file contains more bytes than declared")
    result = {"size": size, "sha512": sha512.hexdigest(), "sha1": sha1.hexdigest(), "sha256": sha256.hexdigest()}
    if expected:
        for algorithm, digest in expected.items():
            guard(result[algorithm] == digest.lower(), "hash mismatch: " + algorithm)
    dest.flush()
    os.fsync(dest.fileno())
    return result

def copy_snapshot(archive, stage_fd, expected_sha256):
    """Private immutable snapshot checked against the exact preview archive digest."""
    src_fd = directory(Path(archive).parent)
    try:
        source, size = regular_read(src_fd, Path(archive).name)
        with source, exclusive_file(stage_fd, "snapshot.mrpack") as dest:
            digest = copy_verified(source, dest, size, MAX_UNPACKED, {"sha256": expected_sha256})
    finally:
        os.close(src_fd)
    return digest

def write_payload(game_fd, path, source, size, layer, expected, records):
    """Write one verified member to private staging, overlay only a recorded same path."""
    normalized = strict_key(path)
    previous = records.get(normalized)
    guard(previous is None or previous["path"] == path, "case collision in staged files")
    parent_fd, leaf = parent_dir(game_fd, path)
    temporary = ".lumi-part-" + secrets.token_hex(16)
    temp_created = False
    try:
        dest = exclusive_file(parent_fd, temporary)
        temp_created = True
        with dest:
            result = copy_verified(source, dest, size, MAX_SINGLE, expected)
        if previous is None:
            no_replace(parent_fd, temporary, parent_fd, leaf)
        else:
            # Only overwrite a file already created by this transaction, not a preexisting instance.
            old = os.stat(leaf, dir_fd=parent_fd, follow_symlinks=False)
            guard(stat.S_ISREG(old.st_mode) and old.st_nlink == 1, "invalid previous staged file")
            os.replace(temporary, leaf, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
        os.fsync(parent_fd)
        records[normalized] = {"path": path, "layer": layer, **result}
    finally:
        try:
            if temp_created:
                os.unlink(temporary, dir_fd=parent_fd)
        except FileNotFoundError:
            pass
        finally:
            os.close(parent_fd)

def write_manifest(stage_fd, manifest):
    with exclusive_file(stage_fd, "installation.json") as out:
        out.write((json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2)+"\n").encode("utf-8"))
        out.flush()
        os.fsync(out.fileno())

def install(archive, cache, instances, instance_id, archive_sha256,
            *, selected_optional=(), acknowledge_untrusted_content=False):
    """Build a *new* isolated instance using cache blobs and ZIP overrides only.

    The caller's instance root and cache are explicitly selected trusted app-owned
    directories. No existing instance can be updated even if supplied UUID matches.
    """
    guard(acknowledge_untrusted_content is True, "explicit content authorization required")
    guard(isinstance(archive_sha256, str) and re.fullmatch(r"[0-9a-fA-F]{64}", archive_sha256),
          "expected archive SHA256 required")
    guard(isinstance(instance_id, str), "invalid instance UUID")
    try:
        guard(str(uuid.UUID(instance_id)) == instance_id, "noncanonical instance UUID")
    except ValueError as e:
        raise InstallError("invalid instance UUID") from e
    guard(isinstance(selected_optional, (list, tuple)) and all(isinstance(x, str) for x in selected_optional),
          "invalid optional file selection")
    optional_set = set(selected_optional)
    guard(len(optional_set) == len(selected_optional), "duplicate optional selection")
    for option in optional_set:
        strict_key(option)

    # Linux kernel protects no-replace rename; cleanup requires symlink-safe implementation.
    guard(sys.platform.startswith("linux") and shutil.rmtree.avoids_symlink_attacks,
          "safe cleanup unavailable")
    root_fd = directory(instances)
    cache_fd = None
    stage_fd = None
    stage = ".lumi-staging-" + secrets.token_hex(16)
    created = False
    committed = False
    try:
        private_directory(root_fd)
        cache_fd = directory(cache)
        private_directory(cache_fd)
        root_stat, cache_stat = os.fstat(root_fd), os.fstat(cache_fd)
        guard((root_stat.st_dev, root_stat.st_ino) != (cache_stat.st_dev, cache_stat.st_ino),
              "cache and instance root must be distinct")
        try:
            os.stat(instance_id, dir_fd=root_fd, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            raise InstallError("instance ID already exists")
        os.mkdir(stage, mode=0o700, dir_fd=root_fd)
        created = True
        os.fsync(root_fd)
        stage_fd = os.open(stage, DIR_FLAGS, dir_fd=root_fd)
        digest = copy_snapshot(archive, stage_fd, archive_sha256)
        snap, _ = regular_read(stage_fd, "snapshot.mrpack")

        records = {}
        selected = []
        optional_available = set()
        with snap:
            preview = inspect(snap)  # all ZIP paths and the canonical manifest first
            snap.seek(0)
            with zipfile.ZipFile(snap) as pack:
                manifest = json.loads(pack.read("modrinth.index.json").decode("utf-8"))
                for member in pack.infolist():
                    guard(not (member.external_attr & 0x400), "ZIP reparse attribute refused")
                layers = []
                for f in manifest["files"]:
                    strict_key(f["path"])
                    side = f.get("env", {"client": "required"})["client"]
                    if side == "optional":
                        optional_available.add(f["path"])
                    if side == "required" or side == "optional" and f["path"] in optional_set:
                        selected.append(f)
                guard(optional_set <= optional_available, "unknown optional file selection")
                for prefix in ("overrides/", "client-overrides/"):
                    layers.append((prefix, [m for m in pack.infolist()
                                           if not m.is_dir() and m.filename.startswith(prefix)]))
                for prefix, members in layers:
                    for member in members:
                        strict_key(member.filename[len(prefix):])
                total = sum(f["fileSize"] for f in selected) + sum(m.file_size for _, group in layers for m in group)
                guard(total <= MAX_UNPACKED, "combined staging size exceeds limit")
                os.mkdir("game", mode=0o700, dir_fd=stage_fd)
                os.fsync(stage_fd)
                game_fd = os.open("game", DIR_FLAGS, dir_fd=stage_fd)
                try:
                    for f in selected:
                        expected = {a: f["hashes"][a] for a in ("sha512", "sha1")}
                        blob_name = expected["sha512"].lower()
                        try:
                            blob, actual_size = regular_read(cache_fd, blob_name)
                        except FileNotFoundError as e:
                            raise InstallError("required local verified blob not available: "+f["path"]) from e
                        with blob:
                            guard(actual_size == f["fileSize"], "cached blob size mismatch")
                            write_payload(game_fd, f["path"], blob, f["fileSize"], "cache", expected, records)
                    for prefix, members in layers:
                        for member in members:
                            path = member.filename[len(prefix):]
                            with pack.open(member, "r") as item:
                                # zipfile verifies ZIP CRC on complete reading; no external expected hash.
                                # Calculate and record actual file hashes, don't claim upstream verification.
                                write_payload(game_fd, path, item, member.file_size, prefix[:-1], None, records)
                    os.fsync(game_fd)
                finally:
                    os.close(game_fd)
        os.unlink("snapshot.mrpack", dir_fd=stage_fd)
        journal = {
            "schema": 1, "instance_id": instance_id,
            "archive_sha256": digest["sha256"],
            "pack": {"name": preview["name"], "versionId": preview["versionId"], "dependencies": preview["dependencies"]},
            "files": sorted(records.values(), key=lambda item:item["path"]),
            "selected_optional": sorted(optional_set),
            "status": "content-staged-only",
            "launch_ready": False,
        }
        write_manifest(stage_fd, journal)
        os.fsync(stage_fd)
        no_replace(root_fd, stage, root_fd, instance_id)
        committed = True
        # If the final sync fails, don't pretend the already committed directory vanished.
        try:
            os.fsync(root_fd)
        except OSError:
            return {**journal, "commit": "committed-durability-unconfirmed"}
        return {**journal, "commit": "committed"}
    finally:
        if stage_fd is not None:
            os.close(stage_fd)
        if cache_fd is not None:
            os.close(cache_fd)
        try:
            if created and not committed:
                shutil.rmtree(stage, dir_fd=root_fd)
                os.fsync(root_fd)
        finally:
            os.close(root_fd)

def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive",type=Path)
    parser.add_argument("--archive-sha256",required=True)
    parser.add_argument("--cache",required=True,type=Path)
    parser.add_argument("--instances",required=True,type=Path)
    parser.add_argument("--instance-id",required=True)
    parser.add_argument("--optional",action="append",default=[])
    parser.add_argument("--acknowledge-untrusted-content",action="store_true")
    args=parser.parse_args(argv)
    try:
        journal=install(args.archive,args.cache,args.instances,args.instance_id,args.archive_sha256,
                        selected_optional=args.optional,acknowledge_untrusted_content=args.acknowledge_untrusted_content)
        print(json.dumps(journal,ensure_ascii=False,indent=2))
    except (InvalidPack,InstallError,OSError,TypeError,zipfile.BadZipFile,NotImplementedError) as e:
        print(json.dumps({"status":"rejected","reason":str(e)},ensure_ascii=False),file=sys.stderr)
        return 2
    return 0 if journal["commit"]=="committed" else 3

if __name__=="__main__":
    raise SystemExit(main())
