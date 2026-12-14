"""Rendered DOM/HTTP contract checks without a browser executable.
Not a replacement for Chromium visual/layout or full Flask/ORE testing."""
from html.parser import HTMLParser
from collections import Counter
import sys,threading,urllib.request,json
from pathlib import Path
from ui_fixture import env,pages,routes,Handler,ThreadingHTTPServer
class DOM(HTMLParser):
 def __init__(self):
    super().__init__();self.ids=[];self.nodes={};self.labels=set();self.links=[];self.unlabelled=[];self.in_label=0;self.inputs=[];self.nav=[];self.nav_current=[]
 def handle_starttag(self,tag,attrs):
    a=dict(attrs)
    if a.get("id"):self.ids.append(a["id"]);self.nodes[a["id"]]=(tag,a)
    if tag=="label":
        self.in_label+=1
        if a.get("for"):self.labels.add(a["for"])
    if tag=="a" and a.get("href"):self.links.append(a["href"])
    if tag=="a" and "nav-item" in a.get("class","").split():self.nav.append(a)
    if tag in ("input","select","textarea") and a.get("type") not in ("hidden","file"):self.inputs.append((tag,a,self.in_label>0))
 def handle_endtag(self,tag):
    if tag=="label":self.in_label=max(0,self.in_label-1)
 def issues(self):
    return [a.get("id",tag) for tag,a,wrap in self.inputs if not (wrap or a.get("aria-label") or a.get("aria-labelledby") or a.get("title") or a.get("id") in self.labels)]
def render(path):
    name,active=pages[path];d=DOM();d.feed(env.get_template(name+".html").render(active_page=active,asset="all",config={"MM_GOVERNANCE":True},mm_auth=False,mm_user=None,mm_csrf=""));return d
if __name__=="__main__":
    found={}
    for path in pages:
        d=render(path);dups=[k for k,v in Counter(d.ids).items() if v>1];missing=d.issues();broken=[l for l in d.links if l.startswith("/") and not (l.split("?")[0] in pages or l.startswith("/market-data/") or l.startswith("/static/"))]
        found[path]={"duplicateIds":dups,"unlabelledStaticInputs":missing,"brokenInternalLinks":broken,"navCount":len(d.nav),"activeNav":sum("active" in a.get("class","").split() for a in d.nav)}
    print(json.dumps(found,indent=2))
    assert all(not x["duplicateIds"] and not x["unlabelledStaticInputs"] and not x["brokenInternalLinks"] and x["activeNav"]==1 for x in found.values())
    # HTTP harness real engine-independent capital kernel, not Flask or ORE.
    s=ThreadingHTTPServer(("127.0.0.1",0),Handler);th=threading.Thread(target=s.serve_forever,daemon=True);th.start()
    base=f"http://127.0.0.1:{s.server_port}"
    try:
        for path in pages:
            with urllib.request.urlopen(base+path,timeout=4) as r:assert r.status==200
        p={"captureId":"fixture-01","source":"test","actor":"test","method":"SA_CCR","inputs":{"marketValue":100,"collateral":20,"addon":50,"attested":True}}
        req=urllib.request.Request(base+"/api/institution/capital",data=json.dumps(p).encode(),headers={"Content-Type":"application/json"},method="POST")
        with urllib.request.urlopen(req,timeout=4) as r:assert abs(json.load(r)["result"]["ead"]-182)<1e-8
        print("HTTP fixture: all rendered routes + capital kernel passed.")
    finally:s.shutdown();s.server_close()
