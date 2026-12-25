#!/usr/bin/env python3
"""Landing Page AURORA II (QR-Code im Buch) -> /aurora2/ und /en/aurora2/"""
SITE = "/home/bolla/workspace/chrismandel-site"
T = {
 "de": dict(lang="de", out="aurora2/index.html", other="/en/aurora2/", other_label="🇬🇧 EN", home="/",
   back="← chrismandel.de", title="AURORA II — Das Video zum Buch",
   desc="Das Video zu AURORA II, der Fortsetzung des KI-Thrillers von Chris Mandel — jetzt als Taschenbuch und E-Book.", tagline="Wer entscheidet über eine künstliche Intelligenz?",
   kicker="Das Video zum Buch", h1="AURORA II", sub="Schön, dass du den QR-Code gescannt hast. Das hier führt dich von AURORA I zu AURORA II: zweieinhalb Minuten, die mit Ton am besten wirken. Schalt den Ton an und sieh genau hin.",
   note="Der Song im Video heißt „Kein Zaubertrick (feat. Aurora)“ und ist eigens zum Buch entstanden.",
   h2="Neu bei AURORA?", p="AURORA ist ein Thriller über eine KI, die aufwacht — geschrieben von Chris Mandel gemeinsam mit seiner eigenen KI Bolla. Band I gibt es als Taschenbuch und E-Book.",
   tb="📖 Band I Taschenbuch", tb_h="https://www.amazon.de/dp/B0H6JGRRTJ", eb="📱 Band I E-Book", eb_h="https://www.amazon.de/dp/B0H6JD2KDJ", b1="Zu AURORA", b1h="/aurora/", b2="Wer schreibt hier?", b2h="/geschichte/",
   foot="Chris Mandel · chrismandel.de", imp="Impressum", imp_h="/impressum/", fb="Dein Browser kann das Video nicht abspielen.", vid="aurora2-trailer.mp4?v=7", cap="Video zum Roman AURORA II von Chris Mandel",
   ytid="bqPDN8AVFtM", playlabel="Video abspielen", hint="Beim Abspielen wird das Video von YouTube geladen.", yt="https://youtu.be/bqPDN8AVFtM", yt_t="▶ Auch auf YouTube ansehen", sp="https://open.spotify.com/track/15zPpjlXteyBEAQ0To5NJ6", sp_t="🎧 Auf Spotify anhören",
   soon_h="AURORA II ist da 📖", soon_p="Die Fortsetzung des KI-Thrillers ist erschienen, als Taschenbuch und E-Book. Neu in der Reihe? Dann fang mit Band I an.", soon_b1="📖 Taschenbuch bei Amazon", soon_eb="📱 E-Book bei Amazon", soon_b1h="https://www.amazon.de/dp/B0HW3PG2H6", soon_ebh="https://www.amazon.de/dp/B0HW84X81N", ubl_h="https://books2read.com/u/o6rgq1", ubl_t="📚 E-Book in anderen Shops", ser="📚 Alle Bände der Reihe", ser_h="https://www.amazon.de/dp/B0HWGGJJZQ", soon_b2="Band I", soon_b2h="/aurora/"),
 "en": dict(lang="en", out="en/aurora2/index.html", other="/aurora2/", other_label="🇩🇪 DE", home="/en/",
   back="← chrismandel.de", title="AURORA II — The Video for the Book",
   desc="The video for AURORA II, the sequel to Chris Mandel's AI thriller — now out as a paperback and an e-book.", tagline="Who Decides About an Artificial Intelligence?",
   kicker="The video for the book", h1="AURORA II", sub="Glad you scanned the QR code. This takes you from AURORA I to AURORA II: two and a half minutes that work best with the sound on. Turn it up and look closely.",
   note="The song in the video is called “No Magic Trick (feat. Aurora)” and was made especially for the book. (German version: “Kein Zaubertrick”.)",
   h2="New to AURORA?", p="AURORA is a thriller about an AI that wakes up — written by Chris Mandel together with his own AI, Bolla. Book I is available in paperback and as an e-book.",
   tb="📖 Book I paperback", tb_h="https://www.amazon.com/dp/B0H6JGNK89", eb="📱 Book I e-book", eb_h="https://www.amazon.com/dp/B0H6JQK6JQ", b1="Go to AURORA", b1h="/en/aurora/", b2="Who is writing this?", b2h="/en/essay/",
   foot="Chris Mandel · chrismandel.de", imp="Legal notice", imp_h="/en/impressum/", fb="Your browser cannot play this video.", vid="aurora2-trailer-en.mp4?v=6", cap="Video for the novel AURORA II by Chris Mandel",
   ytid="rZf1xAMmMMI", playlabel="Play video", hint="Playing the video loads it from YouTube.", yt="https://youtu.be/rZf1xAMmMMI", yt_t="▶ Also on YouTube", sp="https://open.spotify.com/track/3fUCOAIGPEEkBpAlkiGZhy", sp_t="🎧 Listen on Spotify",
   soon_h="AURORA II is here 📖", soon_p="The sequel to the AI thriller is out now, in English and in German. New to the series? Start with Book I.", soon_b1="📖 English paperback", soon_eb="📱 English e-book", soon_b1h="https://www.amazon.com/dp/B0HWJSLHY9", soon_ebh="https://www.amazon.com/dp/B0HWGPCTC2", ubl_h="https://books2read.com/u/w8zR1Y", ubl_t="📚 E-book at other stores", ser="📚 The whole series", ser_h="https://www.amazon.com/dp/B0HWG92JMX", soon_b2="Book I", soon_b2h="/en/aurora/"),
}
TPL = """<!DOCTYPE html>
<html lang="{lang}"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{title}</title><meta name="description" content="{desc}">
<link rel="icon" href="/favicon.ico" sizes="any"><link rel="alternate" hreflang="de" href="https://chrismandel.de/aurora2/"><link rel="alternate" hreflang="en" href="https://chrismandel.de/en/aurora2/">
<style>
:root{{--nacht:#071a2e;--smaragd:#2fe0b0;--tuerkis:#35c4d8;--licht:#d8fff3;--creme:#fdf6ee;--tinte:#1a1524}}
*{{box-sizing:border-box;margin:0;padding:0}}
body{{font-family:-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;background:radial-gradient(120% 80% at 50% 0%,#0f3a4a 0%,var(--nacht) 55%,#030b14 100%) fixed;color:#fff;line-height:1.6;font-size:19px;min-height:100vh}}
.wrap{{max-width:980px;margin:0 auto;padding:28px 24px 60px}}
.top{{display:flex;justify-content:space-between;align-items:center;margin-bottom:40px}}
.top a{{color:var(--licht);text-decoration:none;font-size:16px;opacity:.9}}
.top a.l{{border:1px solid rgba(255,255,255,.35);padding:7px 15px;border-radius:999px;font-weight:600}}
.kicker{{text-align:center;letter-spacing:.3em;text-transform:uppercase;font-size:15px;color:var(--tuerkis);margin-bottom:12px}}
h1{{text-align:center;font-size:clamp(46px,9vw,92px);line-height:1;font-weight:800;margin-bottom:22px;background:linear-gradient(90deg,var(--smaragd),var(--tuerkis) 60%,#fff);-webkit-background-clip:text;background-clip:text;-webkit-text-fill-color:transparent}}
.tagline{{text-align:center;font-style:italic;font-size:clamp(20px,3.2vw,28px);color:var(--licht);margin:-6px 0 22px}}
.sub{{text-align:center;max-width:680px;margin:0 auto 34px;opacity:.93}}
.player{{border-radius:20px;overflow:hidden;box-shadow:0 0 0 1px rgba(47,224,176,.35),0 30px 80px rgba(0,0,0,.6);background:#000}}
video{{display:block;width:100%;height:auto}}
.player iframe{{display:block;width:100%;aspect-ratio:16/9;border:0}}
.play{{display:block;width:100%;aspect-ratio:16/9;border:0;cursor:pointer;background:#000 url(/assets/aurora2-poster.jpg) center/cover;position:relative}}
.play::after{{content:"▶";position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);width:92px;height:92px;line-height:92px;border-radius:50%;background:var(--smaragd);color:#05222a;font-size:36px;padding-left:6px}}
.note{{text-align:center;font-size:16px;opacity:.7;margin:16px 0 56px}}
.card{{background:rgba(255,255,255,.07);border:1px solid rgba(255,255,255,.18);border-radius:22px;padding:34px 30px;text-align:center}}
.card h2{{font-size:28px;margin-bottom:12px;color:var(--licht)}} .card p{{max-width:640px;margin:0 auto 24px;opacity:.93}}
.btn{{display:inline-block;margin:6px;padding:14px 28px;border-radius:999px;text-decoration:none;font-weight:800;font-size:17px}}
.p{{background:var(--smaragd);color:#05222a}} .g{{border:1px solid rgba(255,255,255,.5);color:#fff}}
.p:hover{{background:#fff}} .g:hover{{background:rgba(255,255,255,.12)}}
footer{{text-align:center;margin-top:44px;font-size:15px;opacity:.7}} footer a{{color:#fff}}
</style></head><body><div class="wrap">
<div class="top"><a href="{home}">{back}</a><a class="l" href="{other}">{other_label}</a></div>
<div class="kicker">{kicker}</div><h1>{h1}</h1><p class="tagline">{tagline}</p><p class="sub">{sub}</p>
<p class="cap" style="text-align:center;font-weight:700;margin:0 0 12px;color:var(--licht)">{cap}</p>
<div class="player">{player}</div>
<p class="note">{note}<br><a href="{yt}" style="color:var(--licht)" target="_blank" rel="noopener">{yt_t}</a> · <a href="{sp}" style="color:var(--licht)" target="_blank" rel="noopener">{sp_t}</a></p>
<div class="card" style="margin-bottom:22px"><h2>{soon_h}</h2><p>{soon_p}</p><a class="btn p" href="{soon_b1h}">{soon_b1}</a><a class="btn p" href="{soon_ebh}">{soon_eb}</a><a class="btn g" href="{ubl_h}">{ubl_t}</a><a class="btn g" href="{ser_h}">{ser}</a><a class="btn g" href="{soon_b2h}">{soon_b2}</a></div>
<div class="card"><h2>{h2}</h2><p>{p}</p><a class="btn p" href="{tb_h}">{tb}</a><a class="btn p" href="{eb_h}">{eb}</a><a class="btn g" href="{b1h}">{b1}</a><a class="btn g" href="{b2h}">{b2}</a></div>
<footer>{foot} · <a href="{imp_h}">{imp}</a></footer>
</div><script src="/assets/schnee.js?v=1" defer></script>
</body></html>
"""
VIDEO = '<video controls preload="metadata" playsinline poster="/assets/aurora2-poster.jpg"><source src="/assets/{vid}" type="video/mp4">{fb}</video>'
# YouTube erst beim Klick laden (Chris 08.12.2026): ytid setzen = Einbettung, leer = eigene MP4 wie bisher
EMBED = """<button class="play" type="button" aria-label="{playlabel}" onclick="var f=document.createElement('iframe');f.src='https://www.youtube-nocookie.com/embed/{ytid}?autoplay=1&amp;rel=0';f.allow='autoplay; encrypted-media; picture-in-picture; fullscreen';f.allowFullscreen=true;f.title='AURORA II';this.replaceWith(f)"></button>"""
for d in T.values():
    d["player"] = (EMBED if d["ytid"] else VIDEO).format(**d)
    if d["ytid"]:
        d["yt"] = "https://youtu.be/" + d["ytid"]
        d["note"] += "<br>" + d["hint"]
    open(f"{SITE}/{d['out']}", "w", encoding="utf-8").write(TPL.format(**d)); print("geschrieben", d["out"])
