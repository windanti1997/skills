#!/usr/bin/env python3
"""Controlled macOS Studio/plugin setup: stage, approve a digest, apply, rollback.

Approval binds a reviewed plan; it cannot prove that a human gave permission.
The calling agent must obtain that permission before apply or rollback.
"""
import argparse
import contextlib
import fcntl
import hashlib
import json
import logging
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import signal
import stat
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET
import zipfile

import debugger

LOG = logging.getLogger('studio-setup')
CACHE = Path.home() / '.cache/android-debugger-setup'
PLUGIN_ID = 'com.github.hechtcarmel.jetbrainsdebuggermcpplugin'
PLUGIN_ROOT = 'jetbrains-debugger-mcp-plugin'
PLUGIN_VERSION = '5.5.2'
PLUGIN_URL = 'https://plugins.jetbrains.com/files/29233/1226531/jetbrains-debugger-mcp-plugin-5.5.2.zip'
PLUGIN_SHA = '008b07397a54ea6018c4a78a7f8892a2b682f801ea924e74516853f58c4d90f8'
TEAM = 'EQHXZ8M8AV'


def run(args, timeout=60):
    result = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError(f'{args[0]} failed: {result.stderr.strip()}')
    return result.stdout + result.stderr


def sha(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def fingerprint(path):
    """Hash affected plugin/config content; use bundle identity for large IDEs."""
    path = Path(path)
    if path.is_symlink():
        raise RuntimeError(f'Symlink target rejected: {path}')
    if not path.exists():
        return None
    if path.is_file():
        return sha(path)
    digest = hashlib.sha256()
    if path.suffix == '.app':
        paths = [path / 'Contents/Resources/product-info.json',
                 path / 'Contents/jbr/Contents/Home/release', path / 'Contents/MacOS/studio']
        digest.update(str(path.stat().st_ino).encode())
    else:
        paths = sorted(path.rglob('*'))
    for item in paths:
        digest.update(str(item.relative_to(path)).encode())
        if item.is_symlink():
            digest.update(os.readlink(item).encode())
        elif item.is_file():
            digest.update(sha(item).encode())
    return digest.hexdigest()


def write_json(path, value):
    path = Path(path)
    temporary = path.with_suffix('.writing')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')
    temporary.chmod(0o600)
    os.replace(temporary, path)


def digest_plan(plan):
    return hashlib.sha256(json.dumps(plan, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


@contextlib.contextmanager
def locked():
    CACHE.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (CACHE / 'setup.lock').open('a') as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError('Another setup transaction is running') from exc
        yield


def checked_download(url, expected, target, limit):
    """Download only allowlisted HTTPS hosts and enforce size and SHA-256."""
    hosts = {'plugins.jetbrains.com', 'downloads.marketplace.jetbrains.com', 'edgedl.me.gvt1.com', 'dl.google.com'}

    def check(value):
        parsed = urllib.parse.urlparse(value)
        if parsed.scheme != 'https' or parsed.hostname not in hosts or parsed.port not in (None, 443):
            raise RuntimeError('Download host is not allowlisted')

    class Redirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, request, fp, code, msg, headers, newurl):
            check(newurl)
            return super().redirect_request(request, fp, code, msg, headers, newurl)

    check(url)
    target = Path(target)
    if target.exists() and sha(target) == expected:
        return
    temporary = target.with_suffix('.partial')
    LOG.info('Downloading %s', url)
    try:
        with urllib.request.build_opener(Redirect).open(url, timeout=30) as response, temporary.open('wb') as out:
            size, started, reported = 0, time.monotonic(), 0
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > limit or time.monotonic() - started > 1800:
                    raise RuntimeError('Download exceeded size/time limit')
                out.write(chunk)
                if size - reported >= 64 * 1024**2:
                    LOG.info('Downloaded %d MiB', size // 1024**2)
                    reported = size
        if sha(temporary) != expected:
            raise RuntimeError('SHA-256 mismatch')
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def extract_plugin(archive, destination):
    """Reject traversal, symlinks and oversized archives before extracting."""
    with zipfile.ZipFile(archive) as bundle:
        entries = bundle.infolist()
        if len(entries) > 2000 or sum(e.file_size for e in entries) > 200 * 1024 * 1024:
            raise RuntimeError('Plugin archive exceeds limits')
        for entry in entries:
            parts = PurePosixPath(entry.filename)
            mode = entry.external_attr >> 16
            if (parts.is_absolute() or '..' in parts.parts or '\\' in entry.filename
                    or not parts.parts or parts.parts[0] != PLUGIN_ROOT
                    or stat.S_ISLNK(mode)):
                raise RuntimeError('Unsafe plugin ZIP entry')
        bundle.extractall(destination)
    root = Path(destination) / PLUGIN_ROOT
    verify_plugin(root)
    return root


def verify_plugin(root):
    jar = Path(root) / f'lib/{PLUGIN_ROOT}-{PLUGIN_VERSION}.jar'
    with zipfile.ZipFile(jar) as bundle:
        metadata = ET.fromstring(bundle.read('META-INF/plugin.xml'))
        version = metadata.find('idea-version')
        if (metadata.findtext('id') != PLUGIN_ID or metadata.findtext('version') != PLUGIN_VERSION
                or version is None or version.get('since-build') != '252'):
            raise RuntimeError('Plugin identity/version/platform mismatch')


def app_info(app):
    info = json.loads((Path(app) / 'Contents/Resources/product-info.json').read_text())
    build = str(info.get('buildNumber', ''))
    match = re.fullmatch(r'(?:AI-)?(\d{3})(?:\.\d+)*', build)
    runtime = re.search(r'JAVA_VERSION="(\d+)',
                        (Path(app) / 'Contents/jbr/Contents/Home/release').read_text())
    if not match or not runtime:
        raise RuntimeError('Cannot confirm Studio build/runtime')
    data_name = info.get('dataDirectoryName', '')
    if not re.fullmatch(r'AndroidStudio[A-Za-z0-9.\-]+', data_name):
        raise RuntimeError('Unexpected Studio data directory')
    return {'build': build, 'platform': int(match[1]), 'runtime': int(runtime[1]), 'dataName': data_name}


def verify_app(app):
    run(['/usr/bin/codesign', '--verify', '--deep', '--strict', str(app)], timeout=180)
    signature = run(['/usr/bin/codesign', '-dv', '--verbose=4', str(app)])
    if f'TeamIdentifier={TEAM}' not in signature.splitlines():
        raise RuntimeError('Studio is not signed by the expected Google team')
    info = app_info(app)
    if info['platform'] < 252 or info['runtime'] < 21:
        raise RuntimeError('Downloaded Studio does not meet plugin requirements')
    return info


def studio_artifact(directory):
    brew = shutil.which('brew')
    if not brew:
        raise RuntimeError('Homebrew is required for official cask metadata; no guessed installer URL')
    env = dict(os.environ, HOMEBREW_NO_AUTO_UPDATE='1')
    result = subprocess.run([brew, 'info', '--cask', '--json=v2', 'homebrew/cask/android-studio'],
                            capture_output=True, text=True, timeout=60, env=env)
    if result.returncode:
        raise RuntimeError(result.stderr.strip())
    cask = json.loads(result.stdout)['casks'][0]
    url, checksum = cask['url'], cask['sha256']
    if (cask['tap'] != 'homebrew/cask' or cask['token'] != 'android-studio'
            or not re.fullmatch(r'[a-f0-9]{64}', checksum)
            or not re.fullmatch(r'https://(?:edgedl\.me\.gvt1\.com|dl\.google\.com)/android/studio/install/[^?#]+\.dmg', url)):
        raise RuntimeError('Unexpected official cask metadata')
    write_json(directory / 'cask.json', cask)
    archive = directory / 'studio.dmg'
    checked_download(url, checksum, archive, 4 * 1024**3)
    mount = directory / 'mount'
    mount.mkdir()
    attached = False
    try:
        run(['/usr/bin/hdiutil', 'attach', '-readonly', '-nobrowse', '-mountpoint', str(mount), str(archive)], 180)
        attached = True
        apps = list(mount.glob('*.app'))
        if len(apps) != 1:
            raise RuntimeError('Installer must contain exactly one app')
        staged = directory / 'Android Studio.app'
        run(['/usr/bin/ditto', str(apps[0]), str(staged)], 600)
        info = verify_app(staged)
    finally:
        if attached:
            run(['/usr/bin/hdiutil', 'detach', str(mount)], 60)
    return staged, {'url': url, 'sha256': checksum, 'version': cask['version'], 'info': info}


def current_app():
    installed = debugger.studio_installation()
    if not installed['present']:
        raise RuntimeError('No Studio detected: use standalone JDI; this script does not install a new IDE')
    app = Path(installed['path']).expanduser().resolve()
    if app.suffix != '.app':
        raise RuntimeError('Expected a macOS Studio app bundle')
    return app


def plugin_config(app):
    info = app_info(app)
    config = Path.home() / 'Library/Application Support/Google' / info['dataName']
    explicit = os.environ.get('ANDROID_DEBUGGER_STUDIO_PLUGIN_DIR')
    root = Path(explicit).expanduser() if explicit else config / 'plugins'
    return root.resolve(), config / 'disabled_plugins.txt'


def checked_project(value):
    """Accept only an explicit existing IDE project; never create or guess one."""
    project = Path(value).expanduser().resolve()
    if not project.is_dir() or not (project / '.idea').is_dir():
        raise RuntimeError('Project must be an existing directory with .idea metadata')
    return project


def launch_studio(app, project=None):
    """Open the detected IDE and, when specified, its existing project."""
    args = ['/usr/bin/open', '-a', str(app)]
    if project:
        args.append(str(checked_project(project)))
    run(args)


def make_plan(action, close=False, restart=False, project=None):
    """Prepare and validate artifacts without altering the installed IDE."""
    app = current_app()
    identity = app_info(app)
    directory = CACHE / uuid.uuid4().hex
    directory.mkdir(parents=True, mode=0o700)
    plan = {'schema': 1, 'action': action, 'app': str(app), 'appSnapshot': fingerprint(app),
            'currentInfo': identity,
            'currentPluginVersion': debugger.studio_installation().get('plugin', {}).get('version'),
            'backupStrategy': 'Retain original under target parent/.android-debugger-setup-backups/<transaction ID>; restore and verify on failure',
            'closeStudio': close, 'restartStudio': restart, 'createdAt': time.time(),
            'expiresAt': time.time() + 86400, 'noop': False}
    if project:
        if action != 'studio-start' and not restart:
            raise RuntimeError('--project-path requires studio-start or --restart-studio')
        plan['project'] = str(checked_project(project))
    if action == 'studio-upgrade':
        plan['target'] = str(app)
        if identity['platform'] >= 252 and identity['runtime'] >= 21:
            plan['noop'] = True
            plan['reason'] = 'Current Studio already meets Build 252 / Java 21 requirements'
        else:
            staged, artifact = studio_artifact(directory)
            if tuple(map(int, re.findall(r'\d+', artifact['info']['build']))) < tuple(map(int, re.findall(r'\d+', identity['build']))):
                raise RuntimeError('Studio downgrade rejected')
            plan.update(staged=str(staged), artifact=artifact)
    elif action in ('plugin-install', 'plugin-enable'):
        if identity['platform'] < 252 or identity['runtime'] < 21:
            raise RuntimeError('Upgrade Studio first, then prepare a separate plugin plan')
        root, disabled = plugin_config(app)
        if action == 'plugin-install':
            installed = debugger.studio_installation().get('plugin', {})
            target = Path(installed['path']).parent.parent if installed.get('installed') else root / PLUGIN_ROOT
            if target.parent.resolve() != root:
                raise RuntimeError('Detected plugin is outside the configured plugin directory')
            plan['target'] = str(target)
            if installed.get('installed') and installed.get('version') == PLUGIN_VERSION:
                plan.update(noop=True, reason='Pinned plugin version is already installed; enable separately if disabled')
            elif installed.get('installed') and tuple(map(int, re.findall(r'\d+', installed.get('version', '')))) > (5, 5, 2):
                raise RuntimeError('Newer plugin detected; refusing downgrade')
            else:
                archive = directory / 'plugin.zip'
                checked_download(PLUGIN_URL, PLUGIN_SHA, archive, 30 * 1024**2)
                staged = extract_plugin(archive, directory / 'extracted')
                plan.update(staged=str(staged), artifact={'url': PLUGIN_URL, 'sha256': PLUGIN_SHA})
        else:
            if not debugger.studio_installation().get('plugin', {}).get('installed'):
                raise RuntimeError('Plugin is not installed')
            plan['target'] = str(disabled)
            lines = disabled.read_text().splitlines() if disabled.exists() else []
            if PLUGIN_ID not in lines:
                plan.update(noop=True, reason='Plugin is not disabled')
            else:
                staged = directory / 'disabled_plugins.txt'
                staged.write_text('\n'.join(line for line in lines if line != PLUGIN_ID) + '\n')
                plan['staged'] = str(staged)
    else:
        plan['target'] = str(app)
    plan['targetSnapshot'] = fingerprint(plan['target'])
    if 'staged' in plan:
        plan['stagedSnapshot'] = fingerprint(plan['staged'])
    path = directory / 'plan.json'
    write_json(path, plan)
    return {'plan': str(path), 'approvalDigest': digest_plan(plan), 'details': plan}


def studio_pids(app):
    executable = str(Path(app) / 'Contents/MacOS/studio')
    return [int(match[1]) for line in run(['/bin/ps', '-axo', 'pid=,comm=']).splitlines()
            if (match := re.fullmatch(r'\s*(\d+)\s+' + re.escape(executable), line))]


def stop_studio(app, permitted):
    pids = studio_pids(app)
    if pids and not permitted:
        raise RuntimeError('Studio is running; prepare a plan with --close-studio after user permission')
    for pid in pids:
        LOG.info('Requesting Studio termination pid=%d', pid)
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    deadline = time.monotonic() + 30
    while studio_pids(app):
        if time.monotonic() > deadline:
            raise RuntimeError('Studio did not close; no files changed; no forced kill attempted')
        time.sleep(0.25)


def validate_plan(path, approval):
    path = Path(path).resolve()
    if path.parent.parent != CACHE.resolve() or path.name != 'plan.json':
        raise RuntimeError('Plan must be inside the setup cache')
    plan = json.loads(path.read_text())
    if digest_plan(plan) != approval:
        raise RuntimeError('Approval digest missing or mismatched')
    if plan.get('schema') != 1 or plan.get('action') not in ('studio-upgrade', 'plugin-install', 'plugin-enable', 'studio-start'):
        raise RuntimeError('Invalid plan schema/action')
    if time.time() > plan['expiresAt']:
        raise RuntimeError('Plan expired; prepare again')
    if plan.get('project'):
        if plan['action'] != 'studio-start' and not plan['restartStudio']:
            raise RuntimeError('Project is only valid for an approved launch operation')
        checked_project(plan['project'])
    app = current_app()
    if str(app) != plan['app'] or fingerprint(app) != plan['appSnapshot']:
        raise RuntimeError('Studio changed since preparation')
    target = Path(plan['target'])
    root, disabled = plugin_config(app)
    if (plan['action'] in ('studio-upgrade', 'studio-start') and target != app
            or plan['action'] == 'plugin-install' and target.parent != root
            or plan['action'] == 'plugin-enable' and target != disabled):
        raise RuntimeError('Plan target is outside the detected installation')
    if fingerprint(target) != plan['targetSnapshot']:
        raise RuntimeError('Target changed since preparation')
    if 'staged' in plan:
        staged = Path(plan['staged']).resolve()
        if path.parent not in staged.parents or fingerprint(staged) != plan['stagedSnapshot']:
            raise RuntimeError('Staged content changed or escaped plan directory')
        if plan['action'] == 'plugin-install':
            if plan['artifact'] != {'url': PLUGIN_URL, 'sha256': PLUGIN_SHA} or sha(path.parent / 'plugin.zip') != PLUGIN_SHA:
                raise RuntimeError('Plugin provenance/hash mismatch')
            verify_plugin(staged)
        elif plan['action'] == 'studio-upgrade':
            if sha(path.parent / 'studio.dmg') != plan['artifact']['sha256']:
                raise RuntimeError('Studio installer hash mismatch')
            verify_app(staged)
        elif plan['action'] == 'plugin-enable':
            expected = '\n'.join(line for line in target.read_text().splitlines() if line != PLUGIN_ID) + '\n'
            if staged.read_text() != expected:
                raise RuntimeError('Enable plan modifies unrelated plugin settings')
    return plan


def copy_content(source, destination):
    if Path(source).is_dir():
        run(['/usr/bin/ditto', str(source), str(destination)], 600)
    else:
        shutil.copy2(source, destination)


def remove(path):
    path = Path(path)
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def restore(transaction):
    target, backup = Path(transaction['target']), Path(transaction['backup'])
    if backup.exists():
        if fingerprint(backup) != transaction['originalSnapshot']:
            raise RuntimeError('Backup changed; original content cannot be verified')
        remove(target)
        os.replace(backup, target)
    elif transaction['originalSnapshot'] is None:
        remove(target)
    elif fingerprint(target) != transaction['originalSnapshot']:
        raise RuntimeError('Original backup missing; refusing to claim rollback')
    if fingerprint(target) != transaction['originalSnapshot']:
        raise RuntimeError('Rollback content verification failed')


def apply_plan(path, approval):
    """Apply one approved operation; preserve a journal and restore on failure."""
    with locked():
        plan = validate_plan(path, approval)
        journal = Path(path).parent / 'transaction.json'
        if journal.exists():
            raise RuntimeError('This plan was already applied; use rollback or prepare again')
        if plan['noop']:
            return {'status': 'noop', 'reason': plan['reason']}
        app = Path(plan['app'])
        if plan['action'] == 'studio-start':
            launch_studio(app, plan.get('project'))
            return {'status': 'start_requested', 'next': 'Run debugger.py doctor; launch is not proof of MCP availability'}
        stop_studio(app, plan['closeStudio'])
        # Revalidate after closing to detect IDE/plugin changes during shutdown.
        validate_plan(path, approval)
        target = Path(plan['target'])
        target.parent.mkdir(parents=True, exist_ok=True)
        suffix = uuid.uuid4().hex
        temporary = target.with_name(target.name + '.setup-new-' + suffix)
        # Keep backups below a separate directory so IDE/doctor cannot load them as plugins.
        backup = target.parent / '.android-debugger-setup-backups' / suffix / target.name
        backup.parent.mkdir(parents=True, mode=0o700)
        transaction = {'planDigest': approval, 'app': str(app), 'target': str(target),
                       'backup': str(backup), 'temporary': str(temporary),
                       'originalSnapshot': plan['targetSnapshot'], 'state': 'prepared'}
        write_json(journal, transaction)
        try:
            LOG.info('Staging replacement for %s', target)
            copy_content(plan['staged'], temporary)
            if fingerprint(temporary) != plan['stagedSnapshot'] and plan['action'] != 'studio-upgrade':
                raise RuntimeError('Copied content verification failed')
            if plan['action'] == 'studio-upgrade':
                verify_app(temporary)
            if target.exists():
                os.replace(target, backup)
            transaction['state'] = 'backed_up'
            write_json(journal, transaction)
            os.replace(temporary, target)
            if plan['action'] == 'plugin-install':
                verify_plugin(target)
            elif plan['action'] == 'studio-upgrade':
                verify_app(target)
            transaction.update(state='applied', installedSnapshot=fingerprint(target))
            write_json(journal, transaction)
            LOG.info('Installed and verified %s; backup retained', target)
        except Exception:
            LOG.exception('Setup failed; restoring original content')
            restore(transaction)
            transaction['state'] = 'rolled_back'
            write_json(journal, transaction)
            raise
        finally:
            remove(temporary)
        if plan['restartStudio']:
            try:
                launch_studio(app, plan.get('project'))
            except Exception as exc:
                return {'status': 'installed_restart_failed', 'transaction': str(journal), 'error': str(exc)}
        return {'status': 'installed', 'transaction': str(journal), 'next': 'Run debugger.py doctor to verify MCP readiness'}


def rollback(path, approval, close=False):
    """Restore this transaction only, rejecting subsequent target modifications."""
    with locked():
        path = Path(path).resolve()
        if path.parent.parent != CACHE.resolve() or path.name != 'transaction.json':
            raise RuntimeError('Transaction must be inside the setup cache')
        transaction = json.loads(path.read_text())
        plan_path = path.parent / 'plan.json'
        plan = json.loads(plan_path.read_text())
        if digest_plan(plan) != approval or transaction['planDigest'] != approval:
            raise RuntimeError('Rollback approval digest mismatch')
        target = Path(plan['target'])
        temporary = target.with_name(target.name + '.setup-new-' + Path(transaction['backup']).parent.name)
        if (transaction['target'] != str(target) or transaction['app'] != plan['app']
                or Path(transaction['backup']).parent.parent != target.parent / '.android-debugger-setup-backups'
                or not re.fullmatch(r'[a-f0-9]{32}', Path(transaction['backup']).parent.name)
                or Path(transaction['backup']).name != target.name
                or transaction['temporary'] != str(temporary)):
            raise RuntimeError('Invalid transaction paths')
        if transaction['state'] == 'rolled_back':
            return {'status': 'already_rolled_back'}
        if transaction['state'] == 'applied' and fingerprint(target) != transaction['installedSnapshot']:
            raise RuntimeError('Installed target changed; refusing to overwrite later changes')
        if transaction['state'] not in ('applied', 'prepared', 'backed_up'):
            raise RuntimeError('Unknown transaction state')
        if transaction['state'] != 'applied' and target.exists() and fingerprint(target) != transaction['originalSnapshot']:
            raise RuntimeError('Interrupted transaction has an unverified target; inspect before recovery')
        stop_studio(transaction['app'], close)
        restore(transaction)
        remove(temporary)
        transaction['state'] = 'rolled_back'
        write_json(path, transaction)
        LOG.info('Rollback verified: %s', target)
        return {'status': 'rolled_back', 'target': str(target)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    prepare = commands.add_parser('plan', help='Download/validate and print a reviewable plan; do not change IDE')
    prepare.add_argument('action', choices=['studio-upgrade', 'plugin-install', 'plugin-enable', 'studio-start'])
    prepare.add_argument('--close-studio', action='store_true', help='Include permission to close Studio via SIGTERM')
    prepare.add_argument('--restart-studio', action='store_true', help='Include permission to launch Studio after installation')
    prepare.add_argument('--project-path', help='Existing project with .idea metadata to open during approved launch')
    apply = commands.add_parser('apply', help='Apply only the user-approved plan digest')
    apply.add_argument('--plan', required=True)
    apply.add_argument('--approve', required=True)
    undo = commands.add_parser('rollback', help='Restore retained backup for this transaction')
    undo.add_argument('--transaction', required=True)
    undo.add_argument('--approve', required=True)
    undo.add_argument('--close-studio', action='store_true')
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format='%(levelname)s %(message)s')
    try:
        if sys.platform != 'darwin':
            raise RuntimeError('Automatic setup supports macOS only; use standalone JDI on this platform')
        if args.command == 'plan':
            with locked():
                result = make_plan(args.action, args.close_studio, args.restart_studio, args.project_path)
        elif args.command == 'apply':
            result = apply_plan(args.plan, args.approve)
        else:
            result = rollback(args.transaction, args.approve, args.close_studio)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except Exception as exc:
        LOG.error('%s', exc)
        print(json.dumps({'status': 'error', 'error': str(exc)}, ensure_ascii=False))
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
