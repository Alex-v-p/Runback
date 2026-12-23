"""Verify the bundled local share mock or copy it to a new directory."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess as sp

HERE = Path(__file__).resolve().parent
SRC = HERE / 'shares'
MANIFEST = json.loads((HERE / 'manifest.json').read_text(encoding='utf-8'))

def require(ok, message):
    if not ok:
        raise ValueError(message)

def local(root, rel):
    path = root / rel
    require(not Path(rel).is_absolute() and '..' not in Path(rel).parts and path.resolve().is_relative_to(root.resolve()), 'Nonlocal entry')
    return path

def probe(path, item):
    if item['kind'] in ('video', 'image'):
        meta = json.loads(sp.check_output(['ffprobe','-v','error','-show_format','-show_streams','-of','json',str(path)]))
        v = next(t for t in meta['streams'] if t['codec_type']=='video')
        require(all(v[k] == item[k] for k in ('width','height')), 'Unexpected dimensions')
        require(v['codec_name'] == item['codec'], 'Unexpected codec')
        if item['kind']=='video':
            require(abs(float(meta['format']['duration']) - item['duration_s']) < 0.3, 'Unexpected duration')
        sp.run(['ffmpeg','-nostdin','-v','error','-xerror','-i',str(path),'-f','null','-'],check=True)
    elif item['kind']=='document':
        text = sp.check_output(['pdftotext','-enc','UTF-8',str(path),'-']).decode('utf-8')
        pages = text.rstrip().split('\f')
        require(len(pages)==item['page_count'], 'Unexpected page count')
        require([i for i,p in enumerate(pages,1) if item['query'] in p]==item['hit_pages'], 'Unexpected PDF match')

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,help='Create a fresh local tree here. Never overwrites an existing directory.')
    parser.add_argument('--probe',action='store_true',help='Also decode media and check the searchable PDF with external tools.')
    opts = parser.parse_args()
    if opts.probe:
        for tool in ('ffmpeg','ffprobe','pdftotext'):
            require(shutil.which(tool), 'Missing '+tool)
    dirs,files=MANIFEST['directories'],MANIFEST['files']
    for item in files:
        p = local(SRC,item['path'])
        require(p.is_file() and p.stat().st_size==item['bytes'] and hashlib.sha256(p.read_bytes()).hexdigest()==item['sha256'], 'Missing or altered file '+item['path'])
    dest = SRC
    if opts.out:
        dest=opts.out
        require(not dest.resolve().is_relative_to(SRC.resolve()), 'Choose a destination outside the bundled tree')
        dest.mkdir(exist_ok=False,parents=True)
        for directory in dirs:
            local(dest,directory).mkdir(parents=True,exist_ok=True)
        for item in files:
            shutil.copyfile(local(SRC,item['path']),local(dest,item['path']))
    require(all(local(dest,d).is_dir() for d in dirs), 'Some unzip tools omit empty folders. Re-run with --out and a new local directory.')
    for item in files:
        target = local(dest,item['path'])
        require(hashlib.sha256(target.read_bytes()).hexdigest()==item['sha256'], 'Copy mismatch')
        if opts.probe:
            probe(target,item)
    print(f"PASS | {len(dirs)} directories including 2 roots | {len(files)} files | {sum(i['bytes'] for i in files):,} bytes")
    if opts.probe:
        print('PASS | 6 videos and 3 images decoded | PDF hit on page 2 only')
if __name__=='__main__':
    main()
