"""Exclude known vulnerable versions from a library without shipping a lock."""
import json
import pathlib
import re
import subprocess
import sys


def checked_audit(options):
    composer = ['composer', '--no-interaction', '--no-plugins']
    # Detection only. Never install the resolution that allows insecure packages.
    subprocess.run(composer + ['update', '--no-install', '--no-scripts', '--no-audit',
                               '--no-blocking', '--prefer-stable', *options], check=True)
    result = subprocess.run(composer + ['audit', '--locked', '--format=json', '--abandoned=report'],
                            stdout=subprocess.PIPE, check=False)
    report = json.loads(result.stdout)
    findings = report['advisories'] or {}
    if result.returncode != int(bool(findings)) or not isinstance(findings, dict) or report.get('malware'):
        raise SystemExit('Incomplete or unsafe Composer audit. Review manually.')
    return findings


def exclusions(manifest, reports):
    conflicts = dict(manifest.get('conflict', {}))
    for report in reports:
        for name, findings in report.items():
            if not re.fullmatch(r'[a-z0-9_.-]+/[a-z0-9_.-]+', name) or not findings:
                raise ValueError('Unexpected advisory package')
            for advisory in findings:
                versions = advisory['affectedVersions'].strip()
                if not versions or versions == '*' or advisory['packageName'] != name:
                    raise ValueError('Review unrestricted or mismatched advisory')
                old = conflicts.get(name, '')
                # Append a union. Never replace constraints already set by the maintainer.
                if versions not in old.split(' || '):
                    conflicts[name] = f'{old} || {versions}' if old else versions
    return dict(sorted(conflicts.items()))


if __name__ == '__main__':
    path = pathlib.Path('composer.json')
    original = path.read_text()
    manifest = json.loads(original)
    if manifest['type'] != 'symfony-bundle' or pathlib.Path('composer.lock').exists():
        raise SystemExit('This job is for bundles without a committed lock file.')
    # Include both ends of supported ranges. Testing just the newest versions misses
    # vulnerable releases that consumers can still install.
    reports = [checked_audit([]), checked_audit(['--prefer-lowest'])]
    if any(reports):
        if '--check' in sys.argv:
            for mode, report in zip(('stable', 'lowest'), reports):
                for name, findings in report.items():
                    print(mode, name, [item['advisoryId'] for item in findings])
            raise SystemExit('Vulnerable dependencies allowed by composer.json')
        manifest['conflict'] = exclusions(manifest, reports)
        indent = re.search(r'\n([ \t]+)"', original).group(1)
        path.write_text(json.dumps(manifest, indent=indent, ensure_ascii=False) + '\n')
        subprocess.run(['composer', 'validate', '--no-check-lock', '--no-plugins'], check=True)
        print('Updated exclusions for', ', '.join(sorted(set().union(*reports))))
