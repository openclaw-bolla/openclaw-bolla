import numpy as np,subprocess
from scipy.io import wavfile
from scipy import signal as sg, ndimage as N
O='/mnt/d/OneDrive/Desktop/temp/'
sr,x=wavfile.read('w48.wav');x=x.astype(float);n=len(x);m=x.mean(1)
F=lambda y,o,fc,b:sg.sosfiltfilt(sg.butter(o,fc,b,fs=sr,output='sos'),y,axis=0)
def flux(lo,hi,y=m,sm=.005):
  v=np.abs(F(y,3,[lo,hi],'band'));w=int(sm*sr*2);v=N.uniform_filter1d(N.uniform_filter1d(N.uniform_filter1d(v,w),w),w);e=v[::48];le=20*np.log10(e+e.max()*.01);d=np.zeros(len(le));d[6:-6]=np.maximum(le[12:]-le[:-12],0);return d   # 1 ms
fc=flux(70,175);fk=flux(40,280)
def fit(d,a,b,slots,t0r,Tr):
  best=(-1,);dm=N.maximum_filter1d(d,9)
  for T in Tr:
    K=np.arange(int((b-a)/T)+1)
    for t0 in t0r:
      p=(t0+K[:,None]*T+np.array(slots)*T/16).ravel();p=p[(p<b)];s=np.mean(dm[(p*1000).astype(int)])
      if s>best[0]:best=(s,t0,T)
  return best
Tr=np.arange(1.735,1.750,.0005)
w1=fit(fc,48.8,64.3,(0,4,8,11.4),np.arange(48.8,49.05,.004),Tr)
w2=fit(fc,114.8,130.4,(0,4,8,11.4),np.arange(114.9,115.25,.004),Tr)
dr=fit(fk,66.2,76,(0,10.1),np.arange(66.25,66.5,.004),Tr)
print('Weh1',w1,'Weh2',w2,'Drop',dr)
def refine(d,p,w=.03):
  i=int(p*1000);k=int(w*1000);s=d[i-k:i+k+1]*(1-.3*np.abs(np.linspace(-1,1,2*k+1)));return (i-k+s.argmax())/1000 if s.max()>4 else p
src=F(x,4,260,'low')
add=np.zeros_like(x);pre=int(.006*sr);pl=[]
def slice_(ch,L,shift=1.0):
  s=refine(fk,dr[1]+ch*dr[2]);L2=int(L*sr*shift);i=int(s*sr)-pre;p=src[i:i+L2+pre].copy()
  if shift!=1: p=sg.resample_poly(p,98,110,axis=0)
  w=np.ones(len(p));w[:pre]=np.linspace(0,1,pre);k=int(.035*sr);w[-k:]=np.cos(np.linspace(0,np.pi/2,k))**2;return p*w[:,None]
for _,t0,T in(w1,w2):
  for b,c in enumerate((0,1,2,3,0,1,2,3,4)):
    st=[refine(fc,t0+b*T+q*T/16) for q in(0,4,8,11.4)]+[t0+(b+1)*T]
    for j in range(4):
      L=min(st[j+1]-st[j],.46)-.02;p=slice_(1 if c==4 else c,L,110/98 if c==4 else 1)
      i=int(st[j]*sr)-pre;add[i:i+len(p)]+=p*(1,.85,.95,.85)[j];pl.append(st[j])
y=x+add
# Bassdrums finden (alle Teile mit Bass)
lo=F(x.mean(1),3,110,'low');env=np.sqrt(N.uniform_filter1d(lo**2,int(.2*sr)))[::48];pk,_=sg.find_peaks(fk,height=9,distance=240)
ks=[p/1000 for p in pk if env[min(p+60,len(env)-1)]>.25*np.percentile(env,90)]
grid=[]
for A0,B0 in((28,35),(35,42),(66.2,76.8),(80,87),(87,94),(94,101),(101,107.5),(132.3,139.6),(152,159),(159,166),(168,175),(175,183),(187.5,195.5)):
  e=env[int(A0*1000):int(B0*1000)].mean()/np.percentile(env,90)
  sc,t0,T=fit(fk,A0,B0,(0,10.1),np.arange(A0,A0+1.74,.006),np.arange(1.738,1.747,.0015))
  g=[t0+k*T+q*T/16 for k in range(8) for q in(0,10.1)];g=[p for p in g if A0<=p<B0];g=[refine(fk,p,.035) for p in g]
  ok=[p for p in g if fk[int(p*1000)]>3.5 and env[min(int(p*1000)+60,len(env)-1)]>.2*np.percentile(env,90)]
  print(f'{A0}-{B0} Raster-Score {sc:.1f} Basspegel {e:.2f} Schlaege {len(ok)}/{len(g)}');
  if sc>5: grid+=ok
ks=[k for k in ks if not any(abs(k-q)<.15 for q in grid)]+grid
ks=sorted([k for k in ks if not any(abs(k-q)<.2 for q in pl)]+pl)
print('Bassdrums',len(ks),np.round([k for k in ks if 66<k<77],2))
tt=np.arange(int(.24*sr))/sr;ph=2*np.pi*np.cumsum(50+130*np.exp(-tt/.018))/sr
kick=np.sin(ph)*np.exp(-tt/.055)*np.minimum(1,tt/.0015);kick+=.12*F(np.random.default_rng(1).normal(0,1,len(tt)),2,[1500,5000],'band')*np.exp(-tt/.006);kick*=np.minimum(1,(len(tt)-np.arange(len(tt)))/(.03*sr))
A,Sx=10**(10/20),10**(4/20);att=np.full(n,Sx);KL=np.zeros(n);dl=int(.15*sr);sh=Sx+(A-Sx)*np.r_[np.ones(int(.075*sr)),np.cos(np.linspace(0,np.pi/2,dl-int(.075*sr)))**2];dc=None
lk=F(y.mean(1),2,120,'low');kl=F(kick,2,120,'low')
att0=None
for k in ks:
  i=int((k-.004)*sr)
  if i+len(kick)<n: 
    seg=lk[i:i+len(kick)];c0=[(np.dot(seg[:5000],np.roll(kl,r)[:5000])) for r in range(0,400,40)];r=int(np.argmax(np.abs(c0)));sgn=np.sign(c0[r]) or 1
    KL[i:i+len(kick)]+=sgn*np.r_[np.zeros(r*40),kick][:len(kick)]*(.8 if k in pl else 1);att[i:i+dl]=np.maximum(att[i:i+dl],sh)
def harm(v):
  p=np.sqrt(N.uniform_filter1d(v**2,int(.05*sr)))+1e-4;z=np.tanh(2.5*v/(p*1.4))*p+.5*np.abs(v);return F(z,2,[90,260],'band')
low=F(y,2,120,'low');G=10**(7/20)
att=N.uniform_filter1d(att,int(.006*sr));z=y-low+low*att[:,None]+(.45*harm(low.mean(1))*att)[:,None]+.42*KL[:,None]
z=F(z,1,28,'high')*10**(-4/20)
c=10**(-1/20);k=np.abs(z).max(1);q=np.minimum(1,c*.95/np.maximum(k,1e-9));w=int(.003*sr);q=N.uniform_filter1d(N.minimum_filter1d(q,2*w+1),w);z*=q[:,None]
print('TP',round(20*np.log10(np.abs(sg.resample_poly(z,4,1,axis=0)).max()),2),'Limiter',round(20*np.log10(q.min()),1),round(100*(q<.97).mean(),1),'%')
# Pruefungen
chk=flux(40,280,add.mean(1));er=[]
for p in pl:
  i=int(p*1000);er.append(chk[i-40:i+41].argmax()-fc[i-40:i+41].argmax())
print('Versatz neuer Bass gegen vorhandene Schlaege ms: median',np.median(er),'80%',np.percentile(np.abs(er),80))
def punch(s):
  v=F(s.mean(1),3,[40,180],'band');r=lambda a,b:np.sqrt(np.mean([np.mean(v[int((k+a)*sr):int((k+b)*sr)]**2) for k in ks if 66.2<k<76.5]));return round(20*np.log10(r(0,.07)/r(.17,.3)),1)
old=wavfile.read('E.wav')[1]/2**31
print('Punch (Schlag gegen Dauerton) dB: Original',punch(x),'E',punch(old),'neu',punch(z))
def save(v,p): wavfile.write(p,sr,(np.clip(v,-1,1)*8388607).astype(np.int32)*256)
save(z,'G.wav');cl=lambda v:v[int(44*sr):int(78*sr)];mr=lambda v:np.sqrt((F(cl(v),3,[300,4000],'band')**2).mean())
save(np.vstack([cl(x)*mr(z)/mr(x),np.zeros((int(.8*sr),2)),cl(z)]),'V.wav')
P=[subprocess.Popen(['ffmpeg','-v','error','-y','-i','G.wav','-c:a','pcm_s24le',O+'WWW Bass G (synchron + Wumms).wav']),subprocess.Popen(['ffmpeg','-v','error','-y','-i','V.wav','-b:a','256k',O+'WWW Bass-Vergleich 4 (Original, G).mp3'])];[p.wait() for p in P]
