import hashlib
import unittest

from aptrepo.upstream import UpstreamError, fetch

BASE = "https://deb.example.org/frr"


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def packages_stanza(package, version, arch, filename, data):
    return (
        f"Package: {package}\n"
        f"Version: {version}\n"
        f"Architecture: {arch}\n"
        f"Filename: {filename}\n"
        f"Size: {len(data)}\n"
        f"SHA256: {sha256(data)}\n"
    )


def release(codename, files):
    lines = [f"Origin: frr\nCodename: {codename}\nSHA256:\n"]
    for path, data in files.items():
        lines.append(f" {sha256(data)} {len(data)} {path}\n")
    return "".join(lines)


class Mirror:
    def __init__(self):
        self.files = {}
        self.requested = []

    def add(self, path, data):
        self.files[f"{BASE}/{path}"] = data

    def get(self, url):
        self.requested.append(url)
        if url not in self.files:
            raise AssertionError(f"unexpected download: {url}")
        return self.files[url]


class FetchTest(unittest.TestCase):
    def setUp(self):
        self.frr = b"frr deb"
        self.tools = b"frr-pythontools deb"
        self.packages = "\n".join([
            packages_stanza("frr", "10.6.2-0~deb13u1", "amd64",
                            "pool/frr-10.6/f/frr/frr_10.6.2-0~deb13u1_amd64.deb", self.frr),
            packages_stanza("frr-pythontools", "10.6.2-0~deb13u1", "all",
                            "pool/frr-10.6/f/frr/frr-pythontools_10.6.2-0~deb13u1_all.deb", self.tools),
            packages_stanza("frr-doc", "10.6.2-0~deb13u1", "all",
                            "pool/frr-10.6/f/frr/frr-doc_10.6.2-0~deb13u1_all.deb", b"doc"),
        ]).encode()
        self.mirror = Mirror()
        self.mirror.add("dists/trixie/frr-10.6/binary-amd64/Packages", self.packages)
        self.mirror.add("pool/frr-10.6/f/frr/frr_10.6.2-0~deb13u1_amd64.deb", self.frr)
        self.mirror.add("pool/frr-10.6/f/frr/frr-pythontools_10.6.2-0~deb13u1_all.deb", self.tools)
        self.release = release("trixie", {"frr-10.6/binary-amd64/Packages": self.packages})

    def run_fetch(self, release_text=None, packages=("frr", "frr-pythontools"), version="10.6.2-0~deb13u1"):
        return fetch(
            release=self.release if release_text is None else release_text,
            base_url=BASE,
            suite="trixie",
            component="frr-10.6",
            architecture="amd64",
            packages=list(packages),
            version=version,
            get=self.mirror.get,
        )

    def test_returns_the_verified_packages(self):
        files = self.run_fetch()

        self.assertEqual(
            [(f.name, f.data) for f in files],
            [
                ("frr_10.6.2-0~deb13u1_amd64.deb", self.frr),
                ("frr-pythontools_10.6.2-0~deb13u1_all.deb", self.tools),
            ],
        )

    def test_downloads_only_the_index_and_the_wanted_packages(self):
        self.run_fetch()

        self.assertEqual(self.mirror.requested, [
            f"{BASE}/dists/trixie/frr-10.6/binary-amd64/Packages",
            f"{BASE}/pool/frr-10.6/f/frr/frr_10.6.2-0~deb13u1_amd64.deb",
            f"{BASE}/pool/frr-10.6/f/frr/frr-pythontools_10.6.2-0~deb13u1_all.deb",
        ])

    def test_rejects_a_release_of_another_suite(self):
        other = release("bookworm", {"frr-10.6/binary-amd64/Packages": self.packages})

        with self.assertRaisesRegex(UpstreamError, "bookworm"):
            self.run_fetch(release_text=other)

    def test_rejects_an_index_missing_from_the_release(self):
        empty = release("trixie", {})

        with self.assertRaisesRegex(UpstreamError, "frr-10.6/binary-amd64/Packages"):
            self.run_fetch(release_text=empty)

    def test_rejects_an_index_that_does_not_match_the_release(self):
        self.mirror.add("dists/trixie/frr-10.6/binary-amd64/Packages", self.packages + b"\n")

        with self.assertRaisesRegex(UpstreamError, "Packages"):
            self.run_fetch()

    def test_rejects_a_package_that_does_not_match_the_index(self):
        self.mirror.add("pool/frr-10.6/f/frr/frr_10.6.2-0~deb13u1_amd64.deb", b"changed")

        with self.assertRaisesRegex(UpstreamError, "frr_10.6.2-0~deb13u1_amd64.deb"):
            self.run_fetch()

    def test_rejects_a_version_that_is_gone(self):
        with self.assertRaisesRegex(UpstreamError, "frr 10.6.1-0~deb13u1"):
            self.run_fetch(version="10.6.1-0~deb13u1")

    def test_rejects_a_package_of_another_architecture(self):
        arm = packages_stanza("frr", "10.6.2-0~deb13u1", "arm64",
                              "pool/frr-10.6/f/frr/frr_10.6.2-0~deb13u1_arm64.deb", b"arm").encode()
        self.mirror.add("dists/trixie/frr-10.6/binary-amd64/Packages", arm)
        arm_release = release("trixie", {"frr-10.6/binary-amd64/Packages": arm})

        with self.assertRaisesRegex(UpstreamError, "frr 10.6.2-0~deb13u1"):
            self.run_fetch(release_text=arm_release, packages=["frr"])

    def test_rejects_a_package_listed_twice(self):
        twice = self.packages + b"\n" + packages_stanza(
            "frr", "10.6.2-0~deb13u1", "amd64",
            "pool/frr-10.6/f/frr/other.deb", b"other").encode()
        self.mirror.add("dists/trixie/frr-10.6/binary-amd64/Packages", twice)
        twice_release = release("trixie", {"frr-10.6/binary-amd64/Packages": twice})

        with self.assertRaisesRegex(UpstreamError, "more than once"):
            self.run_fetch(release_text=twice_release)


if __name__ == "__main__":
    unittest.main()
