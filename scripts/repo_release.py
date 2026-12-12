"""Generate the ordinary DLC manifest and check the GitHub source archive."""

import argparse
import io
import json
import subprocess
import zipfile

from build_release import _ENVELOPE, ROOT, inventory


def repo_files():
    files = inventory(ROOT)
    _ENVELOPE.validate_files(files, "dlc")
    info = _ENVELOPE.metadata(files)
    descriptor = json.loads(files["ygl-plugin.json"])
    document = _ENVELOPE.manifest(files, info, descriptor)
    return {**files, "release.json": _ENVELOPE.encode(document)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--check", action="store_true", help="check working tree metadata"
    )
    mode.add_argument(
        "--check-archive", action="store_true", help="also compare git archive HEAD"
    )
    args = parser.parse_args()
    files = repo_files()
    path = ROOT / "release.json"
    if not (args.check or args.check_archive):
        path.write_bytes(files["release.json"])
        return
    if not path.is_file() or path.read_bytes() != files["release.json"]:
        raise SystemExit(
            "Run python scripts/repo_release.py to synchronize release.json"
        )
    if args.check_archive:
        data = subprocess.check_output(
            ["git", "archive", "--format=zip", "HEAD"], cwd=ROOT
        )
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            exported = {
                i.filename: archive.read(i)
                for i in archive.infolist()
                if not i.is_dir()
            }
        different = sorted(
            name
            for name in files.keys() | exported.keys()
            if files.get(name) != exported.get(name)
        )
        if different:
            raise SystemExit(
                "Export differs from the installable DLC: " + ", ".join(different)
            )


if __name__ == "__main__":
    main()
