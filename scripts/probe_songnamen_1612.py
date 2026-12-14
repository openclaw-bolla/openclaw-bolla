import sys
sys.path.insert(0, "/home/bolla/workspace/scripts")
import itslearning_send_private_song as sp
from playwright.sync_api import sync_playwright
Q = ["Schultze, Malija", "Schultze", "Meyer, Lene", "Meyer", "Sombrowski, Leo", "Sombrowski"]
with sync_playwright() as p:
    browser, its = sp.login(p)
    try:
        its.mouse.click(1417, 27); its.wait_for_timeout(1000)
        sp.click_first(its, ["text=Neue Nachricht"]); its.wait_for_timeout(1000)
        box = its.get_by_placeholder("Personen, Kurse oder Projekte suchen")
        for q in Q:
            box.click(); box.fill(""); box.fill(q); its.wait_for_timeout(9000)
            c = its.get_by_text(q.split(",")[0], exact=False)
            hits = [(c.nth(i).text_content() or "").strip() for i in range(c.count()) if c.nth(i).is_visible()]
            print(q, "->", hits)
    finally:
        browser.close()
