import json,urllib.request,sys
Q='''query S($q:String!){popularTitles(country:DE,first:4,filter:{searchQuery:$q,objectTypes:[MOVIE]}){edges{node{content(country:DE,language:"de"){title originalReleaseYear runtime ageCertification scoring{imdbScore}} offers(country:DE,platform:WEB){monetizationType package{clearName}}}}}}'''
T=[(a.rsplit(":",1)[0],int(a.rsplit(":",1)[1])) for a in sys.argv[1:]]
for t,y in T:
    try:
        r=urllib.request.Request("https://apis.justwatch.com/graphql",json.dumps({"query":Q,"variables":{"q":t}}).encode(),{"Content-Type":"application/json","User-Agent":"Mozilla/5.0"})
        d=json.load(urllib.request.urlopen(r,timeout=20))
        if "errors" in d: print(d["errors"]);sys.exit()
        n=[e["node"] for e in d["data"]["popularTitles"]["edges"] if abs((e["node"]["content"]["originalReleaseYear"] or 0)-y)<=1]
        if not n: print(t,y,"NICHT GEFUNDEN");continue
        c=n[0]["content"];o=n[0]["offers"] or []
        g=lambda *k:sorted({x["package"]["clearName"] for x in o if x["monetizationType"] in k})
        print(f'{t} => {c["title"]} ({c["originalReleaseYear"]}) {c["runtime"]}min FSK{c["ageCertification"]} IMDb{(c["scoring"] or {}).get("imdbScore")} | ABO {g("FLATRATE","ADS","FREE","FLATRATE_AND_BUY")} | LEIH {g("RENT")[:3]}')
    except Exception as e: print(t,"FEHLER",e)
