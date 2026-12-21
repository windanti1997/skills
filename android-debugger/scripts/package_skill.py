#!/usr/bin/env python3
"""Validate the complete Skill and build a manifest-only, verified ZIP archive."""
import argparse
import hashlib
import json
import logging
import os
from pathlib import Path, PurePosixPath
import posixpath
import re
import stat
import sys
import tempfile
from urllib.parse import unquote, urlsplit
import zipfile

sys.dont_write_bytecode = True
LOG = logging.getLogger('android-debugger-package')
MANIFEST = 'package-manifest.json'
NOISE_DIRS = {'.git', '.idea', '.vscode', '__pycache__', '.cache', '.pytest_cache',
              '.mypy_cache', '.ruff_cache', '.venv', 'venv', '.gradle', 'build', 'dist'}
NOISE_NAMES = {'.DS_Store', 'Thumbs.db', 'Desktop.ini', 'server.json', 'forward.json'}
NOISE_SUFFIXES = {'.pyc', '.pyo', '.class', '.tmp', '.temp', '.swp', '.swo', '.bak', '.log', '.zip'}


def is_noise(name):
    """Classify irrelevant OS, IDE, runtime and build artifacts at any directory depth."""
    path = PurePosixPath(name)
    return (bool(set(path.parts) & NOISE_DIRS) or path.name in NOISE_NAMES
            or path.name.startswith('._') or path.name.endswith('~')
            or path.suffix.lower() in NOISE_SUFFIXES)


def safe_path(name):
    """Require canonical relative POSIX file names without traversal or absolute paths."""
    if not isinstance(name, str) or not name or '\\' in name:
        raise ValueError('Invalid manifest path: ' + repr(name))
    path = PurePosixPath(name)
    if path.is_absolute() or any(part in {'.', '..'} for part in name.split('/')) or str(path) != name:
        raise ValueError('Noncanonical manifest path: ' + name)
    return path


def headings(text):
    """Extract Markdown headings outside fenced code and their GitHub-style anchor IDs."""
    result, counts, fenced = [], {}, False
    for line in text.splitlines():
        if line.lstrip().startswith(('```', '~~~')):
            fenced = not fenced
            continue
        match = re.match(r'^(#{1,6})\s+(.+?)\s*#*$', line)
        if not match or fenced:
            continue
        title = match.group(2).strip()
        clean = re.sub(r'[`*_]', '', title).lower()
        anchor = ''.join(c for c in clean if c.isalnum() or c in '-_ ')
        anchor = anchor.replace(' ', '-')
        number = counts.get(anchor, 0)
        counts[anchor] = number + 1
        result.append((len(match.group(1)), title, anchor + ('-' + str(number) if number else '')))
    return result


def check_documents(blobs):
    """Check every document link, long-reference TOC and resource reachability from SKILL.md."""
    documents = {name: data.decode('utf-8') for name, data in blobs.items() if name.endswith('.md')}
    anchors = {name: {item[2] for item in headings(text)} for name, text in documents.items()}
    graph, errors = {}, []
    for name, text in documents.items():
        graph[name] = set()
        for sample in re.findall(r'```json\s*\n(.*?)\n```', text, re.S):
            try:
                json.loads(sample)
            except ValueError as error:
                errors.append(name + ': invalid JSON output example: ' + str(error))
        for target in re.findall(r'\[[^\]]*\]\(([^)]+)\)', text):
            parsed = urlsplit(target)
            if parsed.scheme or parsed.netloc:
                continue
            path = unquote(parsed.path)
            resolved = posixpath.normpath(posixpath.join(posixpath.dirname(name), path)) if path else name
            if resolved not in blobs:
                errors.append(name + ': missing or unpackaged reference ' + target)
                continue
            graph[name].add(resolved)
            if parsed.fragment and unquote(parsed.fragment) not in anchors.get(resolved, set()):
                errors.append(name + ': missing heading anchor ' + target)
        if name.startswith('references/') and len(text.splitlines()) > 100:
            toc = re.search(r'^## (?:目录|Table of Contents|Contents)\s*$\n(.*?)(?=^## |\Z)', text, re.M | re.S)
            if not toc:
                errors.append(name + ': long reference missing recognized TOC')
            else:
                linked = set(re.findall(r'\]\(#([^)]+)\)', toc.group(1)))
                expected = {anchor for level, title, anchor in headings(text)
                            if level == 2 and title not in {'目录', 'Table of Contents', 'Contents'}}
                if not expected <= linked:
                    errors.append(name + ': TOC misses sections ' + ', '.join(sorted(expected - linked)))
    reachable, pending = set(), ['SKILL.md']
    while pending:
        name = pending.pop()
        if name in reachable:
            continue
        reachable.add(name)
        pending.extend(graph.get(name, set()) - reachable)
    for name in sorted(set(blobs) - reachable):
        errors.append('Resource has no reachable documentation reference: ' + name)
    skill = documents.get('SKILL.md', '')
    examples = re.search(r'^## 典型输入与期望输出\s*$\n(.*?)(?=^## |\Z)', skill, re.M | re.S)
    if not examples or not re.search(r'```(?:bash|sh)\n', examples.group(1)) or not re.search(r'```(?:json|text)\n', examples.group(1)):
        errors.append('SKILL.md: missing typical input and expected output examples')
    if errors:
        raise ValueError('\n'.join(errors))
    return {'documents': len(documents), 'referencedFiles': len(reachable), 'linksAndToc': 'passed'}


def audit(source):
    """Load only registered regular files; exclude noise and reject all unknown source files."""
    source = Path(source).resolve()
    path = source / MANIFEST
    if path.is_symlink():
        raise ValueError('Manifest must not be a symlink')
    manifest = json.loads(path.read_text())
    files = manifest.get('files')
    if manifest.get('schema_version') != 1 or not isinstance(files, list) or not files:
        raise ValueError('Invalid package manifest')
    for name in files:
        safe_path(name)
    if len(set(files)) != len(files) or 'SKILL.md' not in files or MANIFEST not in files:
        raise ValueError('Duplicate files or required package entries missing')
    excluded, unknown = [], []
    for directory, dirs, names in os.walk(source, followlinks=False):
        for name in list(dirs):
            entry = Path(directory) / name
            relative = entry.relative_to(source).as_posix()
            if is_noise(relative):
                excluded.append(relative + '/')
                dirs.remove(name)
            elif entry.is_symlink():
                unknown.append(relative + '/ (symlink)')
                dirs.remove(name)
        for name in names:
            entry = Path(directory) / name
            relative = entry.relative_to(source).as_posix()
            if is_noise(relative):
                excluded.append(relative)
            elif relative not in files:
                unknown.append(relative)
    if unknown:
        raise ValueError('Unregistered package source files: ' + ', '.join(sorted(unknown)))
    blobs = {}
    for name in sorted(files):
        entry = source / name
        if is_noise(name):
            raise ValueError('Manifest includes forbidden artifact: ' + name)
        if entry.is_symlink() or not entry.is_file() or not entry.resolve().is_relative_to(source):
            raise ValueError('Missing, symlinked or escaped package file: ' + name)
        blobs[name] = entry.read_bytes()
    metadata = check_documents(blobs)
    return blobs, {'status': 'passed', 'files': len(blobs), 'excluded': sorted(excluded), **metadata}


def build(source, output):
    """Build atomically and verify archive paths and bytes before publishing the ZIP."""
    source, output = Path(source).resolve(), Path(output).absolute()
    if output.resolve().is_relative_to(source):
        raise ValueError('Write the delivery archive outside the Skill source directory')
    if output.exists() or output.is_symlink():
        raise ValueError('Output already exists; choose a new destination')
    blobs, result = audit(source)
    output.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.android-debugger-package-', suffix='.zip', dir=output.parent)
    os.close(fd)
    try:
        with zipfile.ZipFile(temporary, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            for name, data in blobs.items():
                item = zipfile.ZipInfo('android-debugger/' + name, date_time=(2020, 1, 1, 0, 0, 0))
                item.compress_type = zipfile.ZIP_DEFLATED
                item.external_attr = (stat.S_IFREG | 0o644) << 16
                archive.writestr(item, data)
        with zipfile.ZipFile(temporary) as archive:
            expected = {'android-debugger/' + name for name in blobs}
            if set(archive.namelist()) != expected or archive.testzip() is not None:
                raise ValueError('Archive file inventory or CRC verification failed')
            for name, data in blobs.items():
                if archive.read('android-debugger/' + name) != data:
                    raise ValueError('Archive readback mismatch: ' + name)
        # Hard-link publication refuses to replace a destination created by another process.
        os.link(temporary, output)
        result.update({'archive': str(output), 'sha256': hashlib.sha256(output.read_bytes()).hexdigest(),
                       'archiveReadback': 'passed'})
        LOG.info('Package verified: %s files, output=%s', len(blobs), output)
        return result
    finally:
        Path(temporary).unlink(missing_ok=True)


def main():
    """Expose offline check/build commands; never discover or operate an IDE or device."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['check', 'build'])
    parser.add_argument('--source', type=Path, default=Path(__file__).resolve().parent.parent)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    if args.action == 'build' and args.output is None:
        parser.error('build requires --output outside the Skill directory')
    logging.basicConfig(level=logging.INFO, format='[package] %(message)s')
    result = build(args.source, args.output) if args.action == 'build' else audit(args.source)[1]
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        LOG.error('Package rejected: %s', error)
        print(json.dumps({'status': 'failed', 'error': str(error)}, ensure_ascii=False))
        sys.exit(1)
