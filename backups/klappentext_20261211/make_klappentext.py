from PIL import Image, ImageDraw, ImageFont, ImageFilter
import json, sys, subprocess
FONT='/home/bolla/workspace/fonts/orbitron/Orbitron-var.ttf'
MINT=(215,250,240); ORG=(255,150,60); W,H=1920,1080
def font(sz,var='Medium'):
    f=ImageFont.truetype(FONT,sz); f.set_variation_by_name(var); return f
T={'de':[(15,21),(40,46),(70,78),(107,111.5),(112,116.5),(117,122.5),(123,128.5),(129,134.5),(135,140.5)],
   'en':[(15,21),(40,46),(70,78),(108.5,113.5),(114,119),(119.5,125),(125.5,131),(131.5,137),(137.5,143.5)]}
TXT={'de':[["Marlie hat Nachtschicht."],["AURORA ist aufgewacht."],["Sie hat gelernt zu sprechen."],["Jetzt lernt sie,","zu widersprechen."],
 ["Nachts arbeitet sie","ihre Malliste ab."],["Nummer sieben: ein Rätsel,","an dem die Physik scheitert."],["Nummer acht: ein Pferd.","Von der Seite."],
 ["Eine Anhörung soll klären:","Wird AURORA eingefroren?"],["Wer erzieht","eine künstliche Intelligenz?"]],
 'en':[["Marlie works the night shift."],["AURORA has awakened."],["She has learned to speak."],["Now she is learning","to talk back."],
 ["At night, she works","through her drawing list."],["Number seven: a puzzle","that has stumped physics."],["Number eight: a horse.","Seen from the side."],
 ["A hearing will decide:","Will AURORA be frozen?"],["Who raises","an artificial intelligence?"]]}
END={'de':("Wer erzieht eine künstliche Intelligenz?","Ein Roman von Chris Mandel","chrismandel.de/aurora2"),
     'en':("Who raises an artificial intelligence?","A novel by Chris Mandel","chrismandel.de/en/aurora2")}
def center(d,t,fo,y,col):
    w=d.textlength(t,font=fo); assert w<W-120,(t,w); d.text(((W-w)/2,y),t,font=fo,fill=col)
for L in ('de','en'):
    seq=[('t_I.png',1.5,6.8)]
    for i,((a,b),lines) in enumerate(zip(T[L],TXT[L])):
        col=ORG if a<97 else MINT; h=len(lines)*108+150; y0=(H-h)//2+40
        band=Image.new('RGBA',(W,H),(0,0,0,0)); ImageDraw.Draw(band).rectangle([0,y0,W,y0+h],fill=(2,8,14,150))
        im=band.filter(ImageFilter.GaussianBlur(40)); d=ImageDraw.Draw(im)
        for j,t in enumerate(lines): center(d,t,font(66),y0+65+j*108,col+(255,))
        n=f'{L}{i}.png'; im.save(n); seq.append((n,a,b))
    seq.append(('t_II.png',99.8,106) if L=='de' else ('t_II.png',100.8,107.8))
    json.dump(seq,open(f'meta_{L}.json','w'))
    e=Image.new('RGB',(W,H),(0,0,0)); d=ImageDraw.Draw(e); s,a,u=END[L]
    center(d,"AURORA",font(190,'Bold'),210,MINT); center(d,"II",font(120,'Bold'),440,MINT)
    center(d,s,font(50),660,MINT); center(d,a,font(40),800,MINT); center(d,u,font(36,'Regular'),880,(150,200,190))
    e.save(f'end_{L}.png')
