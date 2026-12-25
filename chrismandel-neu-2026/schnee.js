/* Schneefall auf chrismandel.de: jedes Jahr 1. Dezember bis 6. Januar, danach von selbst aus.
   Test außerhalb der Zeit: ?schnee=1 an die Adresse hängen. */
(function(){
  var d=new Date(), m=d.getMonth()+1, t=d.getDate(), test=/[?&]schnee=1/.test(location.search);
  if(!test && !(m===12 || (m===1 && t<=6))) return;
  if(!test && matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  var en=(document.documentElement.lang||'de').slice(0,2)==='en', KEY='schnee-aus', aus=false;
  try{aus=localStorage.getItem(KEY)==='1'}catch(e){}

  var c=document.createElement('canvas'), x=c.getContext('2d');
  c.setAttribute('aria-hidden','true');
  c.style.cssText='position:fixed;inset:0;width:100%;height:100%;pointer-events:none;z-index:40';
  document.body.appendChild(c);

  // Flocke einmal vorzeichnen: weißer Kern, zarter blauer Rand (sonst auf hellem Grund unsichtbar)
  var f=document.createElement('canvas'); f.width=f.height=32;
  var g=f.getContext('2d'), r=g.createRadialGradient(16,16,0,16,16,16);
  r.addColorStop(0,'rgba(255,255,255,1)'); r.addColorStop(.5,'rgba(255,255,255,.95)');
  r.addColorStop(.68,'rgba(150,178,218,.6)'); r.addColorStop(1,'rgba(150,178,218,0)');
  g.fillStyle=r; g.fillRect(0,0,32,32);

  var W,H,P=[],raf=0,last=0;
  function neu(oben){var z=Math.random(); return {x:Math.random()*W,y:oben?-20:Math.random()*H,
    s:7+z*11, v:22+z*38, a:.45+z*.4, p:Math.random()*6.28, w:10+Math.random()*18}}
  function mass(){
    var q=Math.min(devicePixelRatio||1,2); W=innerWidth; H=innerHeight;
    c.width=W*q; c.height=H*q; x.setTransform(q,0,0,q,0,0);
    var n=Math.round(Math.max(22,Math.min(70,W*H/20000)));
    while(P.length<n) P.push(neu(false)); P.length=n;
  }
  function bild(now){
    var dt=Math.min((now-last)/1000,.05); last=now; x.clearRect(0,0,W,H);
    for(var i=0;i<P.length;i++){var o=P[i]; o.y+=o.v*dt; o.p+=dt*.7;
      if(o.y>H+20) o=P[i]=neu(true);
      if(o.x>W+30) o.x=0;
      x.globalAlpha=o.a; x.drawImage(f,o.x+Math.sin(o.p)*o.w-o.s/2,o.y-o.s/2,o.s,o.s);}
    raf=requestAnimationFrame(bild);
  }
  function start(){if(!raf&&!aus&&!document.hidden){last=performance.now(); raf=requestAnimationFrame(bild)}}
  function stopp(){cancelAnimationFrame(raf); raf=0}

  var b=document.createElement('button'); b.type='button';
  b.style.cssText='position:fixed;left:14px;bottom:14px;z-index:41;font:600 15px system-ui,sans-serif;padding:9px 14px;border-radius:999px;border:1px solid rgba(255,255,255,.4);background:rgba(13,27,61,.82);color:#fff;cursor:pointer';
  function text(){b.textContent='❄️ '+(aus?(en?'Snow on':'Schnee an'):(en?'Snow off':'Schnee aus'))}
  b.onclick=function(){aus=!aus; try{localStorage.setItem(KEY,aus?'1':'0')}catch(e){}
    text(); if(aus){stopp(); x.clearRect(0,0,W,H)} else start()};
  document.body.appendChild(b); text();
  addEventListener('resize',mass);
  document.addEventListener('visibilitychange',function(){document.hidden?stopp():start()});
  mass(); start();
})();
