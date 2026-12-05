"""Create the compact manual/screenshots + evidence archive alongside the verified release."""
from pathlib import Path
import zipfile,sys,json
ROOT=Path(__file__).resolve().parents[1]

def main():
 out=Path(sys.argv[1]).resolve();out.mkdir(exist_ok=True,parents=True)
 files={p for p in (ROOT/'docs').rglob('*') if p.is_file()}
 files.update(p for p in (ROOT/'evidence/浏览器验收/完整').rglob('*') if p.is_file())
 files.update(ROOT/n for n in ('README.md','core/CONTRACT.md','datahub/CONTRACT.md','web/viewer-contract.md','web/ui-contract.md','evidence/backend-regression.json','evidence/新目录运行记录.json','evidence/工程表QC.json','evidence/成果工作台复核.json','datasets/datahub-v1/measurements.json','core/tests/evidence/smoke_summary.json'))
 dest=out/'NODSIM_V1.0_图文与验收资料.zip'
 with zipfile.ZipFile(dest,'w',zipfile.ZIP_DEFLATED,compresslevel=5) as z:
  for p in sorted(files):z.write(p,p.relative_to(ROOT).as_posix())
 with zipfile.ZipFile(dest) as z:assert z.testzip() is None
 print(dest.name,len(files),dest.stat().st_size)
if __name__=='__main__':main()
