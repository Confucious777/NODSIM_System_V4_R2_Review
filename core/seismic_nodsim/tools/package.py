"""Package the self-contained transfer source and validated reference evidence."""
from hashlib import sha256
from pathlib import Path
import zipfile

ROOT=Path(__file__).resolve().parents[1]
INCLUDE=('src','examples','schemas','configs','tests','docs','templates','reference_results','tools')
ROOT_FILES=('AGENTS.md','HANDOVER.md','THEORY.md','API_REFERENCE.md','DATA_SCHEMA.md','DEVELOPMENT_HISTORY.md','KNOWN_ISSUES.md','PERFORMANCE.md','README.md','pyproject.toml','requirements.txt')


def assemble(out):
    paths=[ROOT/name for name in ROOT_FILES]
    for name in INCLUDE:
        paths.extend(p for p in (ROOT/name).rglob('*') if p.is_file() and not any(part=='__pycache__' or part.endswith('.egg-info') for part in p.parts))
    # Validation logs may contain temporary filesystem paths and initial failures.
    paths=[p for p in paths if p.suffix not in ('.pyc','.pyo','.nbc','.nbi','.log')]
    staged=out.with_suffix('.partial.zip')
    entries=[]
    with zipfile.ZipFile(staged,'w',zipfile.ZIP_DEFLATED,compresslevel=5) as z:
        for p in sorted(paths):
            name=p.relative_to(ROOT).as_posix()
            contents=p.read_bytes()
            z.writestr(name,contents)
            entries.append((name,sha256(contents).hexdigest()))
        manifest=''.join(f'{h}  {n}\n' for n,h in entries)
        z.writestr('MANIFEST.sha256',manifest)
    with zipfile.ZipFile(staged) as z:
        assert z.testzip() is None
        assert all(sha256(z.read(n)).hexdigest()==h for n,h in entries)
    staged.replace(out)
    (ROOT/'MANIFEST.sha256').write_text(manifest,encoding='utf8')
    print(out,out.stat().st_size,len(entries)+1,sha256(out.read_bytes()).hexdigest())

if __name__=='__main__':
    assemble(ROOT.parent/'Seismic_NODSIM_V2.0_Algorithm_Handover.zip')
