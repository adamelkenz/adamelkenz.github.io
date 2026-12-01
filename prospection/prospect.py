#!/usr/bin/env python3
"""Prospection gratuite : OpenStreetMap -> audit du site -> scoring -> messages -> envoi email (SMTP).
Aucune dépendance : bibliothèque standard Python 3.9+ uniquement.

Commandes :
  import-csv fichier.csv [--metier garage] [--ville Avignon]   (export Google Maps / Outscraper...)
  verify                               (re-vérifie les emails : syntaxe, MX)
  collect  --ville "Avignon" --metier garage [--max 100]
  audit    [--max 50]                  (analyse les sites, trouve emails, calcule le score/service)
  export   [--min-score 40]            (CSV + SMS à copier-coller : sortie/)
  send     [--limit 20] [--go]         (email via SMTP ; simulation sans --go)
  optout   adresse@exemple.fr | 06...    (blacklist email ou téléphone)
  run      [--go] [--force]            (cycle quotidien complet, pour cron)
  inbox                                (lit les réponses)
  stats
"""
import argparse, csv, json, re, smtplib, sqlite3, ssl, sys, time, urllib.parse, urllib.request
from datetime import datetime
from email.message import EmailMessage
from html.parser import HTMLParser
from pathlib import Path
import verify

HERE = Path(__file__).parent
DB = HERE / "prospects.db"
CFG = HERE / "config.json"
UA = "Mozilla/5.0 (compatible; prospection-bot/0.1)"

# métier -> tags OpenStreetMap
METIERS = {
    "garage": ['"shop"="car_repair"'],
    "restaurant": ['"amenity"="restaurant"'],
    "coiffeur": ['"shop"="hairdresser"'],
    "dentiste": ['"amenity"="dentist"', '"healthcare"="dentist"'],
    "boulangerie": ['"shop"="bakery"'],
    "artisan": ['"craft"~"plumber|electrician|carpenter|roofer|painter|locksmith|hvac"'],
    "immobilier": ['"office"="estate_agent"'],
    "veterinaire": ['"amenity"="veterinary"'],
    "institut": ['"shop"="beauty"'],
    "fleuriste": ['"shop"="florist"'],
}
CHATBOTS = ["crisp.chat", "tidio", "intercom", "drift.com", "tawk.to", "zendesk", "livechat", "hubspot", "chatbot", "botpress", "smartsupp", "freshchat"]
MAIL_RE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
BAD_MAIL = ("sentry", "wixpress", "example", "domain.", "@2x", ".png", ".jpg", ".webp", "votre@", "email@")


def db():
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    c.execute("""CREATE TABLE IF NOT EXISTS p(
        id INTEGER PRIMARY KEY, osm TEXT UNIQUE, nom TEXT, metier TEXT, ville TEXT,
        tel TEXT, email TEXT, site TEXT, statut TEXT DEFAULT 'nouveau',
        https INT, mobile INT, chatbot INT, annee INT, score_site INT, score_chatbot INT, score_vocal INT,
        service TEXT, contacte_le TEXT)""")
    c.execute("CREATE TABLE IF NOT EXISTS optout(email TEXT PRIMARY KEY)")
    for col in ("relance INT DEFAULT 0", "dernier_envoi TEXT", "sms_le TEXT", "reponse TEXT", "msgid TEXT"):
        try:
            c.execute("ALTER TABLE p ADD COLUMN " + col)
        except sqlite3.OperationalError:
            pass
    return c


def get(url, data=None, timeout=15):
    req = urllib.request.Request(url, data=data, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode(r.headers.get_content_charset() or "utf-8", "replace")


# ---------- 1. SOURCING (OpenStreetMap / Overpass, gratuit) ----------
def collect(a):
    if a.metier not in METIERS:
        sys.exit(f"Métier inconnu. Choix : {', '.join(METIERS)}")
    sel = "".join(f"nwr[{t}](area.z);" for t in METIERS[a.metier])
    q = f'[out:json][timeout:60];area["name"="{a.ville}"]["boundary"="administrative"]->.z;({sel});out center tags {a.max};'
    data = json.loads(get("https://overpass-api.de/api/interpreter", urllib.parse.urlencode({"data": q}).encode(), 90))
    c, n = db(), 0
    for e in data.get("elements", []):
        t = e.get("tags", {})
        if not t.get("name"):
            continue
        site = t.get("website") or t.get("contact:website") or t.get("url") or ""
        tel = t.get("phone") or t.get("contact:phone") or t.get("contact:mobile") or ""
        mail = (t.get("email") or t.get("contact:email") or "").lower()
        cur = c.execute("INSERT OR IGNORE INTO p(osm,nom,metier,ville,tel,email,site) VALUES(?,?,?,?,?,?,?)",
                        (f'{e["type"]}/{e["id"]}', t["name"], a.metier, a.ville, tel, mail, site))
        n += cur.rowcount
    c.commit()
    print(f"{n} nouveaux prospects ({len(data.get('elements', []))} trouvés) -> {DB.name}")


# ---------- 1bis. IMPORT CSV (export Google Maps via omkarcloud, Outscraper, etc.) ----------
ALIAS = {
    "nom": ("name", "nom", "title", "business name", "business_name", "company"),
    "tel": ("phone", "telephone", "téléphone", "phone_number", "phone number", "tel", "phone_international"),
    "site": ("website", "site", "site web", "web", "domain", "site_web"),
    "email": ("email", "emails", "email_1", "email 1", "e-mail", "mail"),
    "ville": ("city", "ville", "town"),
    "statut": ("business_status", "status"),
    "kgmid": ("kgmid",),
    "adresse": ("address", "adresse", "full_address", "full address"),
    "categorie": ("main_category", "category", "categorie", "catégorie", "type"),
    "detailed_address": ("detailed_address",),
}


def ville_depuis(adresse):
    """Extrait la ville d'une adresse texte ou d'un dictionnaire (export omkarcloud : DETAILED_ADDRESS)."""
    adresse = (adresse or "").strip()
    if adresse.startswith("{"):
        try:
            import ast
            d = json.loads(adresse) if adresse.startswith('{"') else ast.literal_eval(adresse)
            for k in ("city", "ville", "municipality", "locality", "town"):
                if d.get(k):
                    return str(d[k])
        except Exception:
            return ""
    return adresse.split(",")[-1].strip() if adresse else ""


def champ(row, cle):
    for k, v in row.items():
        if k and k.strip().lower() in ALIAS[cle] and v and str(v).strip():
            return str(v).strip()
    return ""


def import_csv(a):
    import hashlib
    c, n, vus = db(), 0, 0
    with open(a.fichier, newline="", encoding="utf-8-sig") as f:
        dialecte = csv.Sniffer().sniff(f.read(4096), delimiters=",;\t"); f.seek(0)
        for row in csv.DictReader(f, dialect=dialecte):
            nom = champ(row, "nom")
            if not nom:
                continue
            vus += 1
            site = champ(row, "site")
            if "google." in site or "goo.gl" in site:
                site = ""
            mail = (re.split(r"[;, ]+", champ(row, "email")) or [""])[0].lower()
            tel = champ(row, "tel")
            if re.search(r"closed|ferm", champ(row, "statut"), re.I):
                continue  # établissement fermé
            ville = champ(row, "ville") or ville_depuis(champ(row, "detailed_address") or champ(row, "adresse")) or a.ville
            ville = re.sub(r"^\d{5}\s*", "", ville)
            cle = "kgmid:" + champ(row, "kgmid") if champ(row, "kgmid") else \
                "csv:" + hashlib.sha1(f"{nom}|{tel}|{ville}".lower().encode()).hexdigest()[:16]
            n += c.execute("INSERT OR IGNORE INTO p(osm,nom,metier,ville,tel,email,site) VALUES(?,?,?,?,?,?,?)",
                           (cle, nom, a.metier or champ(row, "categorie").lower() or "autre", ville, tel, mail, site)).rowcount
    c.commit()
    print(f"{n} nouveaux prospects importés ({vus} lignes lues) -> lance ensuite : python3 prospect.py audit")


def verifier_emails(a):
    c = db()
    for r in c.execute("SELECT id, nom, email FROM p WHERE email!='' AND statut IN ('nouveau','audité')").fetchall():
        ok, raison = verify.verifier(r["email"])
        if not ok:
            print(f"{r['nom'][:30]:30} {r['email']} -> {raison}")
            c.execute("UPDATE p SET email='' WHERE id=?", (r["id"],))
    c.commit()


# ---------- 2/3. ENRICHISSEMENT + SCORING ----------
class Scan(HTMLParser):
    def __init__(self):
        super().__init__()
        self.viewport = False
        self.links = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "meta" and a.get("name", "").lower() == "viewport":
            self.viewport = True
        if tag == "a" and a.get("href"):
            self.links.append(a["href"])


def fetch_site(url):
    if not url.startswith("http"):
        url = "http://" + url
    try:
        return get(url, timeout=12), url
    except Exception:
        return None, url


def find_emails(html, base):
    found = set(m.lower() for m in MAIL_RE.findall(html) if not any(b in m.lower() for b in BAD_MAIL))
    if not found:  # tente la page contact
        s = Scan(); s.feed(html)
        for l in s.links:
            if re.search(r"contact|mentions|legal", l, re.I):
                try:
                    h2 = get(urllib.parse.urljoin(base, l), timeout=10)
                    found |= set(m.lower() for m in MAIL_RE.findall(h2) if not any(b in m.lower() for b in BAD_MAIL))
                    break
                except Exception:
                    pass
    return sorted(found)


def audit(a):
    c = db()
    rows = c.execute("SELECT * FROM p WHERE statut='nouveau' LIMIT ?", (a.max,)).fetchall()
    for r in rows:
        mail, https, mobile, bot, annee = r["email"], 0, 0, 0, 0
        html, url = fetch_site(r["site"]) if r["site"] else (None, "")
        if html:
            https = int(url.startswith("https"))
            s = Scan(); s.feed(html); mobile = int(s.viewport)
            bot = int(any(k in html.lower() for k in CHATBOTS))
            ys = [int(y) for y in re.findall(r"(?:©|&copy;|copyright)\D{0,20}(20\d\d)", html, re.I)]
            annee = max(ys) if ys else 0
            if not mail:
                em = find_emails(html, url)
                mail = em[0] if em else ""
        if mail:
            ok, raison = verify.verifier(mail)
            if not ok:
                print(f"   email écarté ({mail}) : {raison}")
                mail = ""
        # scores 0-100 (heuristiques simples, à ajuster)
        if not r["site"]:
            s_site = 90
        elif html is None:
            s_site = 80  # site cassé / injoignable
        else:
            s_site = 20 + (25 if not https else 0) + (30 if not mobile else 0) + (20 if annee and annee < datetime.now().year - 3 else 0)
        s_bot = 0 if not html else (60 if not bot else 5)
        s_voc = 70 if r["metier"] in ("garage", "restaurant", "coiffeur", "dentiste", "artisan", "veterinaire", "institut") else 35
        if r["tel"]:
            s_voc += 15
        best = max([("site", s_site), ("chatbot", s_bot), ("vocal", s_voc)], key=lambda x: x[1])[0]
        c.execute("UPDATE p SET email=?,https=?,mobile=?,chatbot=?,annee=?,score_site=?,score_chatbot=?,score_vocal=?,service=?,statut='audité' WHERE id=?",
                  (mail, https, mobile, bot, annee, s_site, s_bot, min(s_voc, 100), best, r["id"]))
        print(f"{r['nom'][:32]:32} {best:8} site={s_site} bot={s_bot} voc={min(s_voc,100)} {mail}")
        time.sleep(1)
    c.commit()


# ---------- 4. MESSAGES (templates ; pas d'IA dans la version gratuite) ----------
def cfg():
    if not CFG.exists():
        sys.exit("Copie config.example.json -> config.json et remplis-le.")
    return json.loads(CFG.read_text())


HOOK = {
    "site": {
        "no": "j'ai remarqué que {nom} n'a pas encore de site internet",
        "old": "j'ai regardé le site de {nom} : il n'est pas optimisé pour le mobile / pas sécurisé, ce qui fait fuir des clients",
        "sujet": "Un site web pour {nom} ?",
        "offre": "Je crée des sites professionnels, rapides et prêts à recevoir des demandes, livrés en quelques jours.",
    },
    "chatbot": {
        "no": "", "old": "votre site reçoit sûrement les mêmes questions toute la journée (horaires, tarifs, rendez-vous)",
        "sujet": "Répondre automatiquement à vos clients, {nom}",
        "offre": "Je mets en place un chatbot qui répond 24h/24 aux questions fréquentes et collecte les demandes de rendez-vous.",
    },
    "vocal": {
        "no": "", "old": "un appel manqué, c'est souvent un client perdu, surtout quand vous êtes en plein travail",
        "sujet": "Ne ratez plus aucun appel, {nom}",
        "offre": "Je mets en place un assistant vocal qui décroche, répond aux questions et prend les rendez-vous à votre place.",
    },
}


def message(r, c):
    h = HOOK[r["service"]]
    accroche = (h["no"] if not r["site"] and h["no"] else h["old"]).format(nom=r["nom"])
    corps = (f"Bonjour,\n\n{accroche[0].upper() + accroche[1:]}.\n\n{h['offre']}\n\n"
             f"Seriez-vous ouvert à un échange de 10 minutes cette semaine ? Je peux aussi vous montrer une démo gratuite.\n\n"
             f"{c['signature']}\n\n--\n{c['mention_legale']}\nPour ne plus recevoir mes messages, répondez « STOP ».")
    return h["sujet"].format(nom=r["nom"]), corps


# ---------- 5. EXPORT + ENVOI ----------
def export(a):
    c, conf = db(), cfg()
    out = HERE / "sortie"; out.mkdir(exist_ok=True)
    rows = c.execute("SELECT * FROM p WHERE statut IN ('audité','contacté') ORDER BY MAX(score_site,score_chatbot,score_vocal) DESC").fetchall()
    rows = [r for r in rows if max(r["score_site"], r["score_chatbot"], r["score_vocal"]) >= a.min_score]
    with open(out / "prospects.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f); w.writerow(["nom", "metier", "ville", "tel", "email", "site", "service", "score", "statut"])
        for r in rows:
            w.writerow([r["nom"], r["metier"], r["ville"], r["tel"], r["email"], r["site"], r["service"],
                        max(r["score_site"], r["score_chatbot"], r["score_vocal"]), r["statut"]])
    with open(out / "sms.txt", "w", encoding="utf-8") as f:  # SMS : à envoyer à la main depuis ton téléphone (gratuit)
        for r in rows:
            if r["tel"] and re.match(r"^(\+33|0)[67]", r["tel"].replace(" ", "")):
                f.write(f"{r['tel']}\tBonjour, {conf['prenom']} ici ({conf['entreprise']}). {HOOK[r['service']]['offre']} "
                        f"Un échange de 10 min cette semaine ? STOP au {conf['tel_stop']}\n")
    print(f"{len(rows)} prospects -> {out}/prospects.csv ; SMS mobiles -> {out}/sms.txt")


def send(a):
    c, conf = db(), cfg()
    opt = {r[0] for r in c.execute("SELECT email FROM optout")}
    rows = [r for r in c.execute("SELECT * FROM p WHERE statut='audité' AND email!='' ORDER BY MAX(score_site,score_chatbot,score_vocal) DESC")
            if r["email"] not in opt and max(r["score_site"], r["score_chatbot"], r["score_vocal"]) >= a.min_score][: a.limit]
    srv = None
    if a.go:
        srv = smtplib.SMTP_SSL(conf["smtp_host"], 465, context=ssl.create_default_context())
        srv.login(conf["smtp_user"], conf["smtp_password"])
    for r in rows:
        sujet, corps = message(r, conf)
        if not a.go:
            print(f"--- SIMULATION -> {r['email']}\nSujet : {sujet}\n{corps}\n")
            continue
        m = EmailMessage()
        m["From"], m["To"], m["Subject"] = f"{conf['prenom']} <{conf['smtp_user']}>", r["email"], sujet
        m["List-Unsubscribe"] = f"<mailto:{conf['smtp_user']}?subject=STOP>"
        m.set_content(corps)
        srv.send_message(m)
        c.execute("UPDATE p SET statut='contacté', contacte_le=? WHERE id=?", (datetime.now().isoformat(timespec="minutes"), r["id"]))
        c.commit(); print("envoyé :", r["email"])
        time.sleep(conf.get("delai_secondes", 90))  # étale les envois
    if srv: srv.quit()
    print(f"{len(rows)} email(s) {'envoyé(s)' if a.go else 'simulé(s) — ajoute --go pour envoyer'}")


def main():
    p = argparse.ArgumentParser(); s = p.add_subparsers(dest="cmd", required=True)
    x = s.add_parser("collect"); x.add_argument("--ville", required=True); x.add_argument("--metier", required=True); x.add_argument("--max", type=int, default=100)
    x = s.add_parser("audit"); x.add_argument("--max", type=int, default=50)
    x = s.add_parser("export"); x.add_argument("--min-score", type=int, default=40)
    x = s.add_parser("send"); x.add_argument("--limit", type=int, default=20); x.add_argument("--min-score", type=int, default=50); x.add_argument("--go", action="store_true")
    x = s.add_parser("optout"); x.add_argument("email")
    s.add_parser("stats")
    x = s.add_parser("import-csv"); x.add_argument("fichier"); x.add_argument("--metier", default=""); x.add_argument("--ville", default="")
    s.add_parser("verify")
    x = s.add_parser("run"); x.add_argument("--go", action="store_true"); x.add_argument("--force", action="store_true", help="ignore les horaires"); x.add_argument("--min-score", type=int, default=50)
    s.add_parser("inbox")
    a = p.parse_args()
    if a.cmd in ("run", "inbox"):
        import auto
        if a.cmd == "run":
            auto.run(a)
        else:
            c = db(); auto.init(c); print("\n".join(auto.inbox(c, cfg())) or "rien de nouveau")
        return
    if a.cmd == "optout":
        import auto
        auto.optout(db(), a.email); print("ok"); return
    if a.cmd == "stats":
        for r in db().execute("SELECT statut, COUNT(*) n FROM p GROUP BY statut"): print(r["statut"], r["n"])
        return
    {"collect": collect, "audit": audit, "export": export, "send": send, "import-csv": import_csv, "verify": verifier_emails}[a.cmd](a)


if __name__ == "__main__":
    main()
