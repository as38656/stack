"""Command line interface for the flat APT repository helpers.

  python3 -m aptrepo asset-name PATH...
  python3 -m aptrepo update --current FILE --incoming FILE --keep N
                            --packages FILE --upload FILE --remove FILE
  python3 -m aptrepo fetch --release FILE --base-url URL --suite SUITE
                           --component NAME --architecture ARCH --version VERSION
                           --dest DIR PACKAGE...
"""

import argparse
import sys
import urllib.request
from pathlib import Path

from aptrepo.index import asset_name, format_packages, update
from aptrepo.upstream import fetch


def main(argv: list[str]) -> None:
    parser = argparse.ArgumentParser(prog="aptrepo")
    commands = parser.add_subparsers(dest="command", required=True)

    names = commands.add_parser("asset-name", help="print the release asset name of each file")
    names.add_argument("paths", nargs="+")

    upd = commands.add_parser("update", help="merge new packages into the Packages index")
    upd.add_argument("--current", type=Path, required=True, help="Packages index now published")
    upd.add_argument("--incoming", type=Path, required=True, help="Packages index of new files")
    upd.add_argument("--keep", type=int, required=True, help="versions kept per package and arch")
    upd.add_argument("--packages", type=Path, required=True, help="output: new Packages index")
    upd.add_argument("--upload", type=Path, required=True, help="output: assets to upload")
    upd.add_argument("--remove", type=Path, required=True, help="output: assets to delete")

    get = commands.add_parser("fetch", help="download upstream packages and check their checksums")
    get.add_argument("--release", type=Path, required=True, help="upstream Release, signature checked")
    get.add_argument("--base-url", required=True, help="upstream repository URL")
    get.add_argument("--suite", required=True)
    get.add_argument("--component", required=True)
    get.add_argument("--architecture", required=True)
    get.add_argument("--version", required=True, help="version of every package")
    get.add_argument("--dest", type=Path, required=True, help="output: directory of the packages")
    get.add_argument("packages", nargs="+")

    args = parser.parse_args(argv)
    if args.command == "asset-name":
        for path in args.paths:
            print(asset_name(path))
    elif args.command == "update":
        result = update(args.current.read_text(), args.incoming.read_text(), args.keep)
        args.packages.write_text(format_packages(result.entries))
        args.upload.write_text("".join(f"{name}\n" for name in result.upload))
        args.remove.write_text("".join(f"{name}\n" for name in result.remove))
    elif args.command == "fetch":
        files = fetch(
            release=args.release.read_text(),
            base_url=args.base_url,
            suite=args.suite,
            component=args.component,
            architecture=args.architecture,
            packages=args.packages,
            version=args.version,
            get=_download,
        )
        for file in files:
            (args.dest / file.name).write_bytes(file.data)
            print(file.name)


def _download(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=300) as response:
        return response.read()


if __name__ == "__main__":
    main(sys.argv[1:])
