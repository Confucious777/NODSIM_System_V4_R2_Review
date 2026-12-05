"""Create a tiny regular depth SEG-Y acceptance block, entirely independent of Yingmai."""

import argparse
import struct
from pathlib import Path


def make(folder):
    folder.mkdir(parents=True,exist_ok=True)
    for role, stripes in {'cavity':{0,1},'fracture':{2,3},'vug':{4,5},'fault':set()}.items():
        base=bytearray(3600)
        base[:3200]=b' '*3200
        for offset,value in ((3216,4000),(3220,6),(3224,5),(3254,1),(3500,256),(3502,1)):
            struct.pack_into('>H',base,offset,value)
        with (folder/(role+'.sgy')).open('wb') as out:
            out.write(base)
            for i in reversed(range(5)):
                for j in range(6):
                    trace=bytearray(240)
                    for offset,value in ((70,1),(88,1),(108,100),(114,6),(116,4000)):
                        struct.pack_into('>h',trace,offset,value)
                    for offset,value in ((180,1000+25*i),(184,2000+25*j),(188,50+i),(192,501+j)):
                        struct.pack_into('>i',trace,offset,value)
                    out.write(trace)
                    out.write(struct.pack('>6f',*([1. if j in stripes else 0.]*6)))
    (folder/'trajectory.csv').write_text('well,md,x,y,z\nAlpha,0,1050,2025,100\nAlpha,20,1050,2025,120\nBeta,0,1050,2100,100\nBeta,20,1050,2100,120\n',encoding='utf8')
    (folder/'completion.csv').write_text('well,md_in,md_out\nAlpha,2,18\nBeta,2,18\n',encoding='utf8')


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('folder',type=Path)
    make(cli.parse_args().folder)
