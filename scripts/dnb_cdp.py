import json,socket,base64,os,struct,urllib.request,sys
from urllib.parse import urlparse
class CDP:
    def __init__(s):
        pages=[t for t in json.load(urllib.request.urlopen('http://127.0.0.1:9338/json/list')) if t['type']=='page' and 'dnb.de' in t['url']]
        u=urlparse(pages[0]['webSocketDebuggerUrl'])
        s.s=socket.create_connection((u.hostname,u.port),timeout=60)
        k=base64.b64encode(os.urandom(16)).decode()
        s.s.sendall(f"GET {u.path} HTTP/1.1\r\nHost: {u.netloc}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: {k}\r\nSec-WebSocket-Version: 13\r\n\r\n".encode())
        b=b''
        while not b.endswith(b'\r\n\r\n'): b+=s.s.recv(1)
        s.i=0
    def rd(s,n):
        b=b''
        while len(b)<n:
            c=s.s.recv(n-len(b))
            if not c: raise EOFError
            b+=c
        return b
    def recv(s):
        data=b''
        while True:
            a,b=s.rd(2); n=b&127
            if n==126:n=struct.unpack('>H',s.rd(2))[0]
            elif n==127:n=struct.unpack('>Q',s.rd(8))[0]
            p=s.rd(n)
            if a&15 in(0,1,2):
                data+=p
                if a&128: return json.loads(data)
    def call(s,method,**params):
        s.i+=1
        p=json.dumps({'id':s.i,'method':method,'params':params}).encode()
        m=os.urandom(4); n=len(p)
        h=bytes([129])+(bytes([128|n]) if n<126 else bytes([254])+struct.pack('>H',n) if n<65536 else bytes([255])+struct.pack('>Q',n))
        s.s.sendall(h+m+bytes(c^m[i%4] for i,c in enumerate(p)))
        while True:
            r=s.recv()
            if r.get('id')==s.i: return r.get('result',r)
    def js(s,e):
        return s.call('Runtime.evaluate',expression=e,returnByValue=True,awaitPromise=True).get('result',{}).get('value')
sys.stdout.reconfigure(encoding='utf-8')
c=CDP()
DUMP=r"""(()=>{const l=e=>[...(e.labels||[])].map(x=>x.innerText.trim()).join(' / ');
return location.href+'\n'+document.body.innerText.slice(0,3500)+'\n--- FIELDS\n'+[...document.querySelectorAll('input,select,textarea,button,a.button')].filter(e=>e.type!='hidden').map(e=>[e.tagName,e.type||'',e.id,e.name||'',(e.value||'').slice(0,60),e.checked?'CHECKED':'',l(e)].join('|')).join('\n')})()"""
