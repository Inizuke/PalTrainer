"""Compares the published release with your own build, file by file: compare.py RELEASE.zip BUILD.zip"""
import sys
import zipfile


def content(path):
    with zipfile.ZipFile(path) as z:
        return {name: z.read(name) for name in z.namelist() if not name.endswith("/")}


release, build = map(content, sys.argv[1:3])
different = sorted(name for name in release.keys() | build.keys() if release.get(name) != build.get(name))
print(f"{len(release)} files in the release, {len(build)} in the build, {len(different)} different")
print(*different, sep="\n")
sys.exit(bool(different))
