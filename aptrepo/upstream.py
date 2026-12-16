import hashlib
import posixpath
import re
from collections.abc import Callable
from dataclasses import dataclass


class UpstreamError(Exception):
    pass


@dataclass(frozen=True)
class Checksum:
    sha256: str
    size: int


@dataclass(frozen=True)
class FetchedFile:
    name: str
    data: bytes


@dataclass(frozen=True)
class _IndexEntry:
    package: str
    version: str
    architecture: str
    filename: str
    checksum: Checksum


def fetch(
    release: str,
    base_url: str,
    suite: str,
    component: str,
    architecture: str,
    packages: list[str],
    version: str,
    get: Callable[[str], bytes],
) -> list[FetchedFile]:
    index_path = f"{component}/binary-{architecture}/Packages"
    index_checksum = _release_checksums(release, suite).get(index_path)
    if index_checksum is None:
        raise UpstreamError(f"the Release of {suite} has no SHA256 for {index_path}")

    index = get(f"{base_url}/dists/{suite}/{index_path}")
    _check(index, index_checksum, index_path)

    entries = _parse_index(index.decode())
    fetched = []
    for package in packages:
        entry = _find(entries, package, version, architecture)
        data = get(f"{base_url}/{entry.filename}")
        name = posixpath.basename(entry.filename)
        _check(data, entry.checksum, name)
        fetched.append(FetchedFile(name=name, data=data))
    return fetched


def _release_checksums(release: str, suite: str) -> dict[str, Checksum]:
    fields = _parse_paragraph(release)
    codename = fields.get("Codename", "")
    if codename != suite:
        raise UpstreamError(f"the Release is for {codename or 'no codename'}, not {suite}")

    checksums = {}
    for line in fields.get("SHA256", "").splitlines():
        parts = line.split()
        if not parts:
            continue
        if len(parts) != 3:
            raise UpstreamError(f"malformed SHA256 line in the Release: {line!r}")
        sha256, size, path = parts
        checksums[path] = Checksum(sha256=sha256, size=int(size))
    return checksums


def _parse_index(text: str) -> list[_IndexEntry]:
    entries = []
    for paragraph in re.split(r"\n{2,}", text):
        if not paragraph.strip():
            continue
        fields = _parse_paragraph(paragraph)
        missing = [
            f for f in ("Package", "Version", "Architecture", "Filename", "Size", "SHA256")
            if f not in fields
        ]
        if missing:
            raise UpstreamError(f"Packages entry without {', '.join(missing)}: {paragraph!r}")
        entries.append(_IndexEntry(
            package=fields["Package"],
            version=fields["Version"],
            architecture=fields["Architecture"],
            filename=fields["Filename"],
            checksum=Checksum(sha256=fields["SHA256"], size=int(fields["Size"])),
        ))
    return entries


def _parse_paragraph(text: str) -> dict[str, str]:
    fields = {}
    name = None
    for line in text.splitlines():
        if line[:1] in (" ", "\t"):
            if name is None:
                raise UpstreamError(f"continuation line without a field: {line!r}")
            fields[name] += "\n" + line.strip()
            continue
        if not line:
            continue
        name, sep, value = line.partition(":")
        if not sep:
            raise UpstreamError(f"malformed line: {line!r}")
        fields[name] = value.strip()
    return fields


def _find(entries: list[_IndexEntry], package: str, version: str, architecture: str) -> _IndexEntry:
    matches = [
        e for e in entries
        if e.package == package and e.version == version and e.architecture in (architecture, "all")
    ]
    if not matches:
        raise UpstreamError(f"{package} {version} for {architecture} is not in the upstream index")
    if len(matches) > 1:
        raise UpstreamError(f"{package} {version} is in the upstream index more than once")
    return matches[0]


def _check(data: bytes, expected: Checksum, name: str) -> None:
    actual = Checksum(sha256=hashlib.sha256(data).hexdigest(), size=len(data))
    if actual != expected:
        raise UpstreamError(
            f"{name} does not match its checksum: expected {expected.sha256} "
            f"({expected.size} bytes), got {actual.sha256} ({actual.size} bytes)"
        )
