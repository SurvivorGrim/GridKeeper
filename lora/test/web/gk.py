import sys,os,time,json,sqlite3,tempfile,copy
# A made-up home, for tests, screenshots and trying the page without hardware (demo.py).
# usage: gk.py port scenario(demo|shot|ok|bad|back|solar|upd|small|login) [js to run after load]
port=int(sys.argv[1]); sc=sys.argv[2]; js=sys.argv[3] if len(sys.argv)>3 else ""
d=tempfile.mkdtemp(); os.environ["POWERHUB_DATA"]=d; sys.path.insert(0,os.path.join(os.path.dirname(os.path.abspath(__file__)),'../../pi'))
import dash
from http.server import ThreadingHTTPServer
N={1:"Elite 200 V2",2:"Smart Panel",3:"Elite 100 V2",4:"Apex 300",5:"Elite 10"}
json.dump({str(i):{"name":n,"key":"x"} for i,n in N.items()},open(d+'/nodes.json','w'))
json.dump({"feeds":{"1":6,"3":8,"4":11,"5":7},"powers":{"1":"Home office","3":"Fish tank","4":"Workshop","5":"Router"},"board":{"1":["ac"]},"solar":[{"name":"Solar switch A","to":[1,4]},{"name":"Solar switch B","to":[3,4]}]},open(d+'/layout.json','w'))
json.dump({'w':2700,'ts':time.time()-7200,'source':1} if sc=='solar' else {'w':1500,'ts':time.time()-7200,'source':0},open(d+'/dpu.json','w'))
db=sqlite3.connect(d+'/hub.db'); db.execute("create table latest(node,name,ts,rssi,snr,data)"); db.execute("create table history(node,ts,soc,pin,pout,din,dout)")
db.execute("create table commands(id integer primary key,ts,node,circuit,want,name,status,text,done,arg)")
t=time.time()
B={1:dict(soc=99,left=294,ai=310,ao=240,di=0,do=0,v=1290,ac=1,dc=1,ch=2,md=1,lo=95,hi=100,bt=-8,age=1),3:dict(soc=99,left=107,ai=60,ao=52,di=0,do=0,v=1285,ac=1,dc=0,ch=0,md=1,lo=95,hi=100,am=2,a3=9,bt=-47,age=0),4:dict(soc=98,left=16548,ai=240,ao=160,di=180,do=0,v=1198,ac=1,dc=0,ch=0,md=2,lo=80,hi=100,am=12,bt=-54,age=0),5:dict(soc=95,left=1396,ai=45,ao=12,di=0,do=0,v=1287,ac=1,dc=1,ch=0,bt=-41,age=1)}
nm=["Air Conditioner","Electric Oven","Circuit 3","Circuit 4","Refrigerator","Home Office","Router/Hall Lights","Fish Tank","Laundry","Bedrooms","Workshop","Garage & <b>Porch</b>" if sc not in("demo","shot","bad","back","small") else "Garage"]
ln=[3,4,1,2]+[0]*8; am=[40,50,40,50,20,15,15,15,20,15,20,15]; wt=[820,0,810,0,130,310,45,60,0,75,240,20]
P={"panel":1,"mode":0,"eps":1,"cmax":100,"cw":3600,"age":1,"heap":90,"bt":-63,"psta":0,"gsta":1,"gv":128,"soc":96,"reserve":50,"gw":2510,"uw":2510,"left":290,"mid":50,"prio":[[0,28,0],[1,1,0],[0,28,0],[1,1,0],[0,25,0],[0,26,0],[1,3,0],[0,30,0],[0,31,0],[1,4,0],[0,32,0],[0,27,0]],"src":[{"flags":15,"soc":96,"ctrl":1,"force":0,"out":0,"in":0,"pvl":0,"pvh":0}]+[{"flags":0,"soc":0,"ctrl":0,"out":0,"in":0,"pvl":0,"pvh":0}]*2,"c":[{"n":i+1,"on":1,"w":wt[i],"link":ln[i],"amps":am[i],"name":nm[i]} for i in range(12)]}
seen={i:t for i in N}
if sc=="bad":
    P=copy.deepcopy(P); P.update(psta=1,gv=0,gw=0,soc=41,uw=2600); P["src"][0].update(out=2600,pvh=2950)
    for k in (0,2,8,4): P["c"][k].update(on=0,w=0)
    P["c"][3].update(on=0,w=0); P["c"][11]["w"]=1500
    B[1].update(soc=14,v=0,di=380,left=61); seen[3]=t-400; B[5]={"up":99,"st":"searching"}
P['ver']=6; P['main']=100; P['gen']={'w':2000,'max':5000,'type':2,'set':0}; P['odd']=0; P['prio'][4]=[1,13,0]; P['cmax']=95
db.execute("insert into latest values(2,'',?,-73,3,?)",(seen[2],json.dumps(P)))
for i,b in B.items(): b.get('soc') and b.update(x=1+3*1+9*4)
for i,b in B.items(): db.execute("insert into latest values(?,'',?,?,3,?)",(i,seen[i],{1:-44,3:-85,4:-107,5:-70}[i],json.dumps(b)))
import math
def day(n,h):   # a believable day for the pictures: battery % and watts by hour
    sun=max(0,math.sin((h-7)/12*math.pi)) if 7<h<19 else 0
    use=450+700*math.exp(-(h-7.5)**2/2)+1500*math.exp(-(h-18.5)**2/5)+250*math.sin(h*2.3)**2+120*math.sin(h*17)
    return {1:88+9*math.sin((h-9)/24*2*math.pi),2:96-2*math.sin(h/4)**2,3:78+16*math.sin((h-10)/24*2*math.pi),4:62+30*math.sin((h-11)/24*2*math.pi),5:93+4*math.sin(h/3)}[n],use,sun
if sc in("shot","demo"):
    k=lambda n: time.strftime("%Y-%m-%d",time.localtime(t+n*86400)); put=lambda f,x: json.dump(x,open(d+'/'+f,'w'))
    put('place.json',{"name":"Exampleville","lat":0,"lon":0}); put('panels.json',{"groups":[{"name":"Roof","count":4,"watts":400,"since":""},{"name":"Shed","count":2,"watts":400,"since":""}]})
    put('weather.json',{"ts":t,"hours":40,"could":{},"days":[{"day":k(0),"pct":82,"sky":"","from":10,"to":15,"kwh":8.4,"watts":1510,"hours":[0]*8+[300,700,1100,1400,1510,1300,1000,700,390]+[0]*7},{"day":k(1),"pct":38,"sky":"rain","from":11,"to":14,"kwh":3.9,"watts":720}]})
    put('settings.json',{"prices":[[0,15]],"low":25,"main":100,"quiet":[]}); known=json.load(open(dash.WEB/'changes.json')); put('boards.json',{str(i):{"id":next(h for h,v in known["boards"].items() if v==known["board"])} for i in N})
    db.execute("create table day_wh(day integer,what integer,wh real,primary key(day,what))")
for i in range(1400 if sc in("shot","demo") else 0):
    h=(time.localtime(t-i*60).tm_hour+time.localtime(t-i*60).tm_min/60)
    for n in N:
        b,u,sun=day(n,h); pv=620*sun if n==4 else 380*sun if n==1 else 0; own={1:210,3:55,4:160,5:12}.get(n,0)
        db.execute("insert into history(node,ts,soc,pin,pout,din) values(?,?,?,?,?,?)",(n,int(t/60-i)*60,b,u if n==2 else pv+max(0,own-pv),u if n==2 else own,0 if n==2 else pv))
        if n==2:
            for c,x in enumerate([.26,0,.26,0,.07,.13,.03,.03,.08,.03,.1,.01],1): db.execute("insert into day_wh values(?,?,?) on conflict(day,what) do update set wh=wh+excluded.wh",(int((t-i*60)//300*300),c,u*x/60))
            db.execute("insert into day_wh values(?,0,60) on conflict(day,what) do update set wh=wh+60",(int((t-i*60)//300*300),))
if sc in("shot","demo"):
    db.execute("create table if not exists outages(id integer primary key,start,end,soc0,soc1)"); db.execute("insert into outages values(1,?,?,97,71)",(t-9*86400,t-9*86400+11400))
for i in range(0 if sc in("shot","demo") else 1400):
    for n in N:
        if not (500<i<620 and n==3): db.execute("insert into history(node,ts,soc,pin,pout) values(?,?,?,?,?)",(n,t-i*60,[0,100-(i%300)/6,96-(i/100),70+25*math.sin(i/150),98-n*3,40+i/40][n],0,2400+1200*math.sin(i/40)+(i*37%300)))
db.execute("insert into commands values(1,?,2,6,1,'Home Office','done','Confirmed by the panel',?,null)",(t-120,t-118))
db.execute("insert into commands values(2,?,2,9,0,'Laundry',?,\"Sent, but the panel didn't confirm it. Check the circuit.\",?,null)",(t-50,'unsure',t-40))
db.execute("create table if not exists outages(id integer primary key,start,end,soc0,soc1)"); db.execute("create table outage_log(outage,ts,node,data)")
if sc in("bad","back"):
    db.execute("insert into outages values(1,?,?,96,?)",(t-2400,t-200 if sc=="back" else None,41 if sc=="back" else None))
    for k in range(270):
        q=copy.deepcopy(P); ts=t-2700+k*10; off=ts>=t-2400 and not(sc=="back" and ts>t-200); f=min(1,max(0,(k-30)/240)); q.update(gv=0 if off else 122,psta=1 if off else 0,gw=0 if off else 2600,soc=round(96-55*f),uw=round(2400+600*math.sin(k/9)))
        for n in (0,8): q["c"][n].update(on=0 if k>60 else 1)
        db.execute("insert into outage_log values(1,?,2,?)",(ts,json.dumps(q)))
        for i in (1,3,4): db.execute("insert into outage_log values(1,?,?,?)",(ts+i,i,json.dumps({**B[i],"soc":round(99-(20+i*9)*f),"v":0 if off else 1220})))
db.execute('create table auto(node,enabled,text)'); db.execute("insert into auto values(1,1,'Waiting for more sun. Solar input 35 W, device usage 455 W (15 min average)')")
if sc=="shot": db.execute("delete from commands")
if sc=="still":   # the power is back, but a circuit that charges a battery stayed off
    P["c"][5].update(on=0,w=0); db.execute("update latest set data=? where node=2",(json.dumps(P),)); db.execute("delete from commands")
    db.execute("create table if not exists outages(id integer primary key,start,end,soc0,soc1)"); db.execute("insert into outages values(1,?,?,96,90)",(t-4000,t-1500))
if sc=="small":   # batteries only, no panel
    json.dump({str(i):{"name":N[i],"key":"x"} for i in (1,5)},open(d+'/nodes.json','w')); json.dump({"powers":{"1":"Home office","5":"Router"}},open(d+'/layout.json','w'))
    for q in ("latest","history"): db.execute(f"delete from {q} where node in (2,3,4)")
    db.execute("delete from commands")
db.commit()
if sc=='upd':
    open(d+'/update.json','w').write('{"node":1}'); json.dump({'node':1,'percent':38,'text':'sending','ok':None},open(d+'/update-status.json','w')); P['uw']=8200
    db.execute("update latest set data=? where node=2",(json.dumps(P),)); db.commit()
class H(dash.Handler):
    def user(self): return None if sc=="login" else "x"
    def do_POST(self):   # the demo runs without https, on this computer only
        h=self.headers
        if sc=="demo" and h.get("Origin")=="http://"+h.get("Host",""): h.replace_header("Origin","https://"+h["Host"])
        super().do_POST()
    def do_GET(self):
        if self.path=='/' and sc not in("login","demo"): b=(dash.WEB/'index.html').read_bytes().replace(b'</body>',b'<script src="/t.js"></script><img src="/slow" style="display:none"></body>'); return self.send(200,b,'text/html')
        if self.path=='/t.js': return self.send(200,("addEventListener('error',e=>document.title='ERR '+e.message);setTimeout(()=>{"+js+"},1500)").encode(),'text/javascript')
        if self.path=='/slow': time.sleep(5); return self.send(404,{})
        super().do_GET()
if sc=="demo":   # keeps the readings fresh and answers every request, so the page behaves as if there were real units
    import threading
    db.execute("delete from commands"); db.commit()
    def alive():
        c=sqlite3.connect(d+'/hub.db',timeout=5)
        while True:
            time.sleep(1); now=time.time(); c.execute("update latest set ts=?",(now,))
            for i,circuit,want in c.execute("select id,circuit,want from commands where status='new' and ts<?",(now-2,)).fetchall():
                if circuit>0:
                    for q in P["c"]:
                        if q["n"]==circuit or q["link"]==circuit: q.update(on=want,w=wt[q["n"]-1] if want else 0)
                    c.execute("update latest set data=? where node=2",(json.dumps(P),))
                if circuit==-16:
                    P["c"][want-1]["name"]=c.execute("select arg from commands where id=?",(i,)).fetchone()[0]; c.execute("update latest set data=? where node=2",(json.dumps(P),))
                c.execute("update commands set status='done',text='Demo: nothing real was changed',done=? where id=?",(now,i))
            c.commit()
    threading.Thread(target=alive,daemon=True).start(); print(f"Demo page: http://127.0.0.1:{port}   (Ctrl-C stops it)",flush=True)
ThreadingHTTPServer(('127.0.0.1',port),H).serve_forever()
