"""Compare exports by original file content. Path-derived IDs differ between machines."""
import json
import sqlite3
import sys
from pathlib import Path
from collections import Counter

def read(path):
    c=sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro",uri=True)
    c.row_factory=sqlite3.Row
    assert c.execute("pragma integrity_check").fetchone()[0]=="ok"
    assert c.execute("pragma journal_mode").fetchone()[0]=="delete"
    meta={k:v for k,v in c.execute("select key,value from meta") if k not in ("created_at","updated_at")}
    rows={}
    for row in c.execute("select * from songs"):
        item=dict(row)
        sid=item.pop("song_id")
        item.pop("scanned_at")
        assert not item["src_path"]
        for table in ("fingerprints","covers","waveforms"):
            cur=c.execute("select * from "+table+" where song_id=?",(sid,))
            item[table]=sorted(tuple(r[k] for k in r.keys() if k!="song_id") for r in cur)
        assert item["fp_count"]==len(item["fingerprints"])
        assert item["file_md5"] and item["file_md5"] not in rows
        rows[item["file_md5"]]=item
    c.close()
    return meta,rows

def compare(a,b):
    ma,x=read(a)
    mb,y=read(b)
    assert ma==mb and x.keys()==y.keys() and x
    print("Tracks",len(x),"fingerprints",sum(s["fp_count"] for s in x.values()),ma)
    diff=Counter()
    for md5,r in x.items():
        s=y[md5]
        for key in r:
            if r[key]==s[key]:continue
            diff[key]+=1
            if key in ("sections","sections_raw","grid"):
                u,v=json.loads(r[key]),json.loads(s[key])
                if key=="grid":
                    print(r["file_name"],key,[k for k in u if u[k]!=v.get(k)])
                elif len(u)!=len(v):print(r["file_name"],key,len(u),len(v))
                else:
                    fields={k for i,j in zip(u,v) for k in i if i[k]!=j.get(k)}
                    print(r["file_name"],key,{k:max((abs(i[k]-j[k]) for i,j in zip(u,v) if k in i and k in j),default=None) if k in ("energy","model_conf") else "diff" for k in fields})
    print("Different fields",dict(diff))
    return bool(diff)

if __name__=="__main__":
    sys.exit(compare(*sys.argv[1:]))
