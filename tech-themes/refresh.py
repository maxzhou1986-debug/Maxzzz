"""Refresh the nine theme dashboards. Run from the repository root."""
import concurrent.futures as pool
import datetime as dt
import json
import pathlib
import subprocess
import sys
import urllib.parse

ROOT = pathlib.Path(__file__).resolve().parent
BOARDS = [
    ("商业航天 / 太空经济", "商业航天", "BK0963", "sh600118 sh600879 sh601698", 88),
    ("AI 应用 / 智能体", "AI智能体", "BK0809", "sz002230 sz300418 sh688111", 85),
    ("固态电池", "固态电池", "BK0968", "sh688567 sz300750 sz300014", 80),
    ("智能驾驶", "智能驾驶", "BK0802", "sz002920 sz002405 sh603596", 77),
    ("人形机器人", "人形机器人", "BK1184", "sh601689 sz002050 sh688017", 73),
    ("金融科技", "互联网金融", "BK0637", "sz300033 sh600570 sz300059", 70),
    ("CPO / 光通信", "CPO概念", "BK1128", "sz300308 sz300502 sz300394", "—"),
    ("PCB / 印制电路板", "PCB", "BK0877", "sz002463 sz300476 sz002916", "—"),
    ("国产半导体", "半导体", "BK1036", "sh688981 sz002371 sh688012", "—"),
]
TZ = dt.timezone(dt.timedelta(hours=8))
def read(url):
    return json.loads(subprocess.check_output(["curl","-fsSL","--retry","2","--max-time","20",url]))
def page(code,n):
    query = urllib.parse.urlencode(dict(pn=n,pz=100,po=1,np=1,fltt=2,fid="f12",fs="b:"+code,fields="f12,f13,f14,f2,f3,f124"))
    return read("https://push2.eastmoney.com/api/qt/clist/get?"+query)["data"]
def breadth(board):
    name,label,code,_,_=board
    first=page(code,1)
    rows=first["diff"][:]
    for i in range(2,(first["total"]+99)//100+1):
        rows.extend(page(code,i)["diff"])
    if len({(r["f13"],r["f12"]) for r in rows})!=first["total"] or len(rows)!=first["total"]:
        raise ValueError("Incomplete membership "+code)
    stamp=max(r["f124"] for r in rows if isinstance(r.get("f124"),int))
    asof=dt.datetime.fromtimestamp(stamp,TZ)
    entries=[]
    for r in rows:
        fresh=isinstance(r.get("f124"),int) and dt.datetime.fromtimestamp(r["f124"],TZ).date()==asof.date()
        change=r["f3"] if fresh and isinstance(r["f3"],(int,float)) and isinstance(r["f2"],(int,float)) and r["f2"]>0 else None
        entries.append([r["f12"],r["f14"],change])
    vals=[x[2] for x in entries if x[2] is not None]
    return dict(name=name,label=label,code=code,asof=asof.strftime("%Y-%m-%d %H:%M"),up=sum(v>0 for v in vals),valid=len(vals),total=len(entries),members=entries)
def quote(c):
    secid=("1." if c.startswith("sh") else "0.")+c[2:]
    base="https://push2his.eastmoney.com/api/qt/stock/"
    minute=read(base+"trends2/get?secid="+secid+"&ndays=1&fields1=f1,f2,f3,f4,f5,f6,f7,f8,f9,f10,f11,f12,f13&fields2=f51,f52,f53,f54,f55,f56,f57,f58")["data"]
    daily=read(base+"kline/get?secid="+secid+"&klt=101&fqt=1&end=20500101&lmt=22&fields1=f1,f2,f3,f4,f5,f6&fields2=f51,f52,f53,f54,f55,f56")["data"]
    rows=[line.split(",") for line in minute["trends"]]
    day=rows[-1][0][:10].replace("-","")
    minutes=[[r[0][11:].replace(":",""),r[2]] for r in rows if r[0][:10]==rows[-1][0][:10]]
    return c,(day,minute["preClose"],minutes),[r.split(",") for r in daily["klines"]],float(rows[-1][2])
def save(name,data):
    path=ROOT/name
    tmp=path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data,ensure_ascii=False,separators=(",",":")),encoding="utf8")
    tmp.replace(path)
def main():
    with pool.ThreadPoolExecutor(5) as ex:
        if sys.argv[1:] == ["breadth"]:
            save("breadth.json",list(ex.map(breadth,BOARDS)))
            return
        codes=[c for b in BOARDS for c in b[3].split()]+["sh000300"]
        ticks={c:(m,d,p) for c,m,d,p in ex.map(quote,codes)}
    def change(c):return (ticks[c][2]/float(ticks[c][0][1])-1)*100
    date=ticks["sh000300"][0][0]
    if any(t[0][0]!=date for t in ticks.values()):raise ValueError("Quote dates differ")
    ranking=[]
    for name,label,code,stockstr,score in BOARDS:
        stocks=stockstr.split()
        ret=sum(map(change,stocks))/3
        five=sum((ticks[c][2]/float([b for b in ticks[c][1] if b[0].replace("-","")<date][-5][2])-1)*100 for c in stocks)/3
        ranking.append(dict(name=name,score=score,ret=ret,ex=ret-change("sh000300"),five=five))
    save("snapshot.json",dict(minutes={c:ticks[c][0] for c in codes[:-1]},daily={b[3].split()[0]:ticks[b[3].split()[0]][1] for b in BOARDS},ranking=sorted(ranking,key=lambda g:-g["ex"]),asof=date))
if __name__=="__main__":main()
