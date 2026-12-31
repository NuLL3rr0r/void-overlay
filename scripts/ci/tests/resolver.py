#!/usr/bin/env python3

"""Offline resolver tests. Run with python3 scripts/ci/tests/resolver.py on Void."""

import io
import os
from pathlib import Path
import plistlib
import subprocess
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]


def index(path, version):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(path, 'w') as archive:
        for name, value in [('index', {}), ('index-meta', {}),
                            ('stage', {'test': {'pkgver': f'test-{version}_1'}})]:
            data = plistlib.dumps(value)
            entry = tarfile.TarInfo(name + '.plist')
            entry.size = len(data)
            archive.addfile(entry, io.BytesIO(data))


def fixture(root, arch, reverse=False):
    (root / 'etc/xbps.d').mkdir(parents=True)
    (root / '.xbps_chroot_init').write_text(arch + '\n')
    suffix = '/musl' if arch.endswith('-musl') else ''
    urls = ['https://mirror.example/current' + suffix, 'https://mirror.example:8443/bootstrap']
    config = root / 'etc/xbps.d/repos.conf'
    config.write_text('staging=true\nrepository=/host/binpkgs\n' +
                      ''.join(f'repository={url}\n' for url in (urls[::-1] if reverse else urls)))
    db = root / 'var/db/xbps'
    main = db / ('https___mirror_example_current' + suffix.replace('/', '_')) / (arch + '-repodata')
    index(main, 1)
    index(db / 'https___mirror_example_8443_bootstrap' / (arch + '-repodata'), 2)
    return main


class Resolver(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)

    def digest(self, root, arch, invalid=False):
        result = subprocess.run(['bash', '-eu', '-c',
                                 'source scripts/ci/dependencies.sh; overlay_repo_digest "$1" "$2"',
                                 '_', root, arch], cwd=ROOT, capture_output=True, text=True)
        if invalid:
            self.assertNotEqual(result.returncode, 0)
            self.assertTrue(result.stderr)
        else:
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertRegex(result.stdout, r'^[0-9a-f]{64}$')
        return result.stdout

    def test_indexes(self):
        for arch in ['x86_64', 'x86_64-musl']:
            a, b = self.base / arch, self.base / (arch + '-copy')
            main = fixture(a, arch)
            fixture(b, arch, reverse=True)
            index(a / 'var/db/xbps/stale' / (arch + '-repodata'), 3)
            (main.parent / 'other-repodata').write_text('ignored')
            original = self.digest(a, arch)
            self.assertEqual(original, self.digest(b, arch))
            self.digest(a, arch + '-wrong', invalid=True)
            index(main, 4)
            self.assertNotEqual(original, self.digest(a, arch))
            if os.getuid():
                main.chmod(0)
                self.digest(a, arch, invalid=True)
                main.chmod(0o600)
            for bad in [b'corrupt', b'']:
                main.write_bytes(bad)
                self.digest(a, arch, invalid=True)
            main.unlink()
            self.digest(a, arch, invalid=True)
            main.mkdir()
            self.digest(a, arch, invalid=True)
            (a / 'etc/xbps.d/repos.conf').write_text('repository=/host/binpkgs\n')
            self.digest(a, arch, invalid=True)

    def test_partial_indexes(self):
        for arch in ['x86_64', 'x86_64-musl']:
            root = self.base / arch
            main = fixture(root, arch)
            for state in ['corrupt', 'missing']:
                if state == 'corrupt':
                    main.write_bytes(b'broken')
                else:
                    main.unlink()
                listing = subprocess.check_output(
                    ['xbps-query', '-r', root, '-C', 'etc/xbps.d', '-L'],
                    env=dict(os.environ, XBPS_ARCH=arch), text=True, stderr=subprocess.PIPE)
                self.assertIn('-1 https://mirror.example/current', listing)
                self.assertIn('1 https://mirror.example:8443/bootstrap', listing)
                self.digest(root, arch, invalid=True)

    def history(self, changes):
        # Import synthetic history into an isolated repo. Exercise actual
        # first-parent traversal, path comparisons and detached worktrees.
        repo = self.base / '.void-upstream'
        subprocess.run(['git', 'init', '-q', '-b', 'main', repo], check=True)
        stream = []
        for i, files in enumerate([BASE, *changes]):
            stream.append(f'commit refs/heads/main\ncommitter Fixture <test@example.org> {100000+i} +0000\ndata 1\nx\n')
            for path, data in files.items():
                mode = '100755' if path == 'xbps-src' else '120000' if path == 'srcpkgs/sub' else '100644'
                stream.append(f'M {mode} inline {path}\ndata {len(data)}\n{data}\n')
            stream.append('\n')
        subprocess.run(['git', 'fast-import', '--quiet'], cwd=repo,
                       input=''.join(stream), text=True, check=True)
        return subprocess.check_output(['git', 'rev-list', 'HEAD'], cwd=repo, text=True).splitlines()

    def resolve(self, arch='x86_64', override='', success=True):
        fixture(self.base / 'base', arch)
        (self.base / 'scripts/ci').mkdir(parents=True)
        (self.base / 'srcpkgs/test').mkdir(parents=True)
        for name in ['dependencies.sh', 'probe']:
            (self.base / 'scripts/ci' / name).symlink_to(ROOT / 'scripts/ci' / name)
        build = self.base / 'scripts/build'
        build.write_text(BUILD)
        build.chmod(0o755)
        result = subprocess.run([ROOT / 'scripts/ci/resolve'], cwd=self.base, text=True,
                                capture_output=True, env=dict(os.environ, ARCH=arch, PACKAGES='test',
                                                              VOID_OVERRIDE=override, DEPENDENCY_MODE='binary-only'))
        self.assertEqual(result.returncode, 0 if success else 1, result.stdout + result.stderr)
        self.assertEqual((self.base / 'bootstraps').read_text(), 'once\n')
        self.assertFalse((self.base / '.void-packages').exists())
        self.assertFalse(list((self.base / '.void-upstream').glob('resolver.*')))
        selected = self.base / '.void-upstream/selected-revision'
        self.assertEqual(selected.exists(), success)
        return result.stdout, selected.read_text().strip() if success else None

    def test_boundaries(self):
        # The blocker stays fixed. A different direct provider changes.
        revs = self.history([{'srcpkgs/parent/template': 'requires-sub'}, *noise(2)])
        output, selected = self.resolve()
        self.assertEqual(selected, revs[3])
        self.assertIn('Skipped 2 older revisions', output)
        self.assertIn('2 native probe(s)', output)

    def test_unproven_transitive_failure(self):
        # No direct requirement for sub. Never skip using a nested error.
        revs = self.history([{'srcpkgs/indirect/template': 'nested'}, *noise(1)])
        output, selected = self.resolve()
        self.assertEqual(selected, revs[2])
        self.assertIn('3 native probe(s)', output)

    def test_provider_change(self):
        revs = self.history([{'srcpkgs/parent/template': 'requires-sub',
                              'srcpkgs/provider/template': '1_1'},
                             {'srcpkgs/provider/template': '2_1'}, *noise(3)])
        output, selected = self.resolve()
        self.assertEqual(selected, revs[4])
        self.assertIn('2 native probe(s)', output)

    def test_static_ranges(self):
        revs = self.history([{'srcpkgs/base-chroot/template': 'bad'}, *noise(40),
                             {'srcpkgs/base-chroot/template': 'base', 'failure': 'other'},
                             {'xbps-src': 'unsupported'}, *noise(1)])
        output, selected = self.resolve('x86_64-musl')
        self.assertEqual(selected, revs[-1])
        self.assertIn('2 native probe(s), 2 static rejection(s)', output)
        self.assertIn('Skipped 40 older revisions', output)

    def test_override(self):
        revs = self.history([{'failure': 'other'}])
        output, _ = self.resolve(override=revs[0], success=False)
        self.assertIn('1 native probe(s)', output)

    def test_probe_limit(self):
        self.history([{'failure': 'other'}, *noise(32)])
        output, _ = self.resolve(success=False)
        self.assertIn('32 native probe(s)', output)

    def test_history_limit(self):
        self.history([{'srcpkgs/parent/template': 'requires-sub'}, *noise(2047)])
        output, _ = self.resolve(success=False)
        self.assertIn('Skipped 2047 older revisions', output)
        self.assertIn('1 native probe(s)', output)


def noise(count):
    return [{'srcpkgs/unrelated/template': str(i)} for i in range(count)]


BASE = {
    'etc/defaults.conf': '',
    'srcpkgs/base-chroot/template': 'base',
    'srcpkgs/sub': 'provider',
    'srcpkgs/provider/template': '2_1',
    'srcpkgs/parent/template': 'ok',
    'common/xbps-src/libexec/build.sh':
        'install_pkg_deps $PKGNAME $XBPS_TARGET_PKG pkg $XBPS_CROSS_BUILD $XBPS_CROSS_PREPARE',
    'common/xbps-src/shutils/build_dependencies.sh': """
local -a host_missing_deps missing_deps missing_rdeps
install_pkg_from_repos "" host "${host_binpkg_deps[@]}"
install_pkg_from_repos "$cross" target "${binpkg_deps[@]}"
setup_pkg_depends "" 1 1
""",
    'common/xbps-src/shutils/chroot.sh': """
-z "$XBPS_SKIP_SYNC"
echo "staging=true" >> $confdir/00-xbps-src.conf
""",
    'xbps-src': """#!/bin/bash
# n) XBPS_ARG_SKIP_SYNC=1; XBPS_OPTIONS+=" -n"
# L) export NOCOLORS=1; XBPS_OPTIONS+=" -L"
case $4 in
    binary-bootstrap)
        echo once >> ../bootstraps
        cp -a ../base "masterdir-$ARCH"
        ;;
    fetch|extract|patch|configure|build|check|install|pkg)
        chroot_sync_repodata
        update_base_chroot keep-all-force
        $XBPS_LIBEXECDIR/build.sh $XBPS_TARGET_PKG $XBPS_TARGET_PKG
        ;;
esac
"""
}
BUILD = """#!/bin/bash
set -eu
cd .void-packages
[[ ! -e masterdir-$ARCH/dirty ]]
touch masterdir-$ARCH/dirty
[[ ! -e failure ]] || exit 1
mkdir hostdir
echo parent > hostdir/overlay-strict-inputs
if [[ $(cat srcpkgs/parent/template) == requires-sub ]]; then
    echo sub >> hostdir/overlay-strict-inputs
    [[ $(cat srcpkgs/sub/template) != 1_1 ]] || exit 0
elif [[ ! -e srcpkgs/indirect/template ]]; then
    exit 0
fi
echo '=> ERROR: dep sub-2_1 not found: -1 passed: instructed not to build'
exit 1
"""

if __name__ == '__main__':
    unittest.main()
