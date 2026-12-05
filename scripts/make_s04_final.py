"""Package the S04 candidate and its local review evidence by explicit paths."""

import argparse
import hashlib
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from scripts.make_release import PARTS, PREFIX, ROOT, TOP

EVIDENCE = ROOT / 'evidence/s04-final'
FORWARD = 'yingmai-history-verified'
FORECAST = 'yingmai-research-forecast'
DOCS = ['docs/GPT_REVIEW.md', 'docs/S04_FINAL.md', 'docs/S04_FINAL_MATRIX.csv', 'AGENTS.md']
EXCLUDED_DIRS = {'__pycache__', 'node_modules', '.git', 'test-results', 'workspace'}
EXCLUDED_SUFFIXES = {'.pyc', '.nbc', '.nbi', '.tmp', '.sqlite3', '.pem', '.pfx', '.key', '.sgy', '.segy'}
RELEASE_TITLE = '# NODSIM System V2.0 发布候选\n\n请阅读 `docs/GPT_REVIEW.md` 与 `docs/S04_FINAL.md`。运行材料及实测证据位于 `evidence/s04-final/`。\n'


def includable(path):
    return (path.is_file() and not path.is_symlink() and path.suffix.lower() not in EXCLUDED_SUFFIXES
            and path.name not in {'instance.json', '.env', 'desktop.ini'} and not path.name.startswith('.env.')
            and not EXCLUDED_DIRS.intersection(path.relative_to(ROOT).parts))


def walk(path):
    return (p for p in path.rglob('*') if includable(p))


def evidence(slim):
    for directory in ('field-browser', 'software-browser-verified'):
        for path in walk(EVIDENCE/directory):
            if path.suffix in {'.png','.json'}:
                yield path
    for directory in (FORWARD, FORECAST):
        for path in (EVIDENCE/directory).iterdir():
            if path.is_file() and (not slim or path.name != 'baseline_forward.npz'):
                yield path
    for name in ('software-tests.log','algorithm-tests.log','installed-check.json','scope-audit.json','implementation-files.txt'):
        path = EVIDENCE/name
        if path.is_file():
            yield path
    # Include the 30-day starting state and reproducible model registration chain.
    if not slim:
        evidence_parent = ROOT/'evidence/s04-ab'
        for name in ('candidate-final','tn-initial-review'):
            folder = evidence_parent/name
            with (folder/'field_preparation.json').open(encoding='utf-8-sig') as file:
                review = json.load(file)
            from server.field_review import APPROVED_FILES
            for filename in set(review['provenance']) | set(APPROVED_FILES.values()):
                path = (folder/filename).resolve()
                if path.is_relative_to(folder.resolve()) and includable(path):
                    yield path
        yield evidence_parent/'tn-engineering-forward-inventory/engineering_initial_state.csv'


def release():
    for relative in TOP+('AGENTS.md',):
        yield ROOT/relative
    for component in PARTS:
        for file in walk(ROOT/component):
            # Keep immutable registered assets and drop nested release copies and runtime caches.
            if (component=='handoff_v2' and file.suffix.lower()=='.zip'
                    or 'replayed-final' in file.parts or 'replayed-smoke' in file.parts):
                continue
            yield file
    yield from evidence(False)


def review():
    for relative in DOCS:
        yield ROOT/relative
    yield from evidence(True)


def archive(dest, files):
    dest=dest.resolve()
    if dest.exists():
        raise FileExistsError(dest)
    partial=dest.with_suffix('.partial')
    manifest={}
    with ZipFile(partial,'x',ZIP_DEFLATED,compresslevel=2,allowZip64=True) as output:
        for file in sorted(set(files)):
            rel=file.relative_to(ROOT).as_posix()
            with file.open('rb') as data:
                manifest[rel]={'sha256':hashlib.file_digest(data,'sha256').hexdigest(),'bytes':file.stat().st_size}
            output.write(file,f'{PREFIX}/{rel}')
        output.writestr(f'{PREFIX}/交付说明.md',RELEASE_TITLE)
        output.writestr(f'{PREFIX}/release-manifest.json',json.dumps(manifest,ensure_ascii=False))
    with ZipFile(partial) as output:
        problem=output.testzip()
        if problem:
            raise ValueError(f'Bad archive member {problem}')
    partial.rename(dest)
    with dest.open('rb') as binary:
        digest=hashlib.file_digest(binary,'sha256').hexdigest()
    dest.with_suffix('.sha256').write_text(digest+'  '+dest.name+'\n','utf8')
    print(f'{dest} | {len(manifest)} files | {dest.stat().st_size} bytes | {digest}',flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kind',choices=['review','release']);parser.add_argument('output',type=Path)
    args=parser.parse_args()
    archive(args.output, review() if args.kind=='review' else release())
