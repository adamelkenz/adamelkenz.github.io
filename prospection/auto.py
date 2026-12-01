"""Automatisation complète : cycle quotidien (collecte -> audit -> envoi -> relances -> SMS -> lecture des réponses).
Lancé par cron : python3 prospect.py run --go   (sans --go : simulation, rien n'est envoyé)
"""
import email, imaplib, json, re, smtplib, ssl, time, urllib.request
from datetime import date, datetime, timedelta
from email.header import decode_header
from email.message import EmailMessage
from email.utils import make_msgid, parseaddr
import prospect as P

try:
    from zoneinfo import ZoneInfo
except ImportError:  # très ancien Python
    ZoneInfo = None

STOP_RE = re.compile(r"\b(stop|d[ée]sinscri\w*|ne plus recevoir|unsubscribe|supprimez?|retirez?)\b", re.I)
AUTO_RE = re.compile(r"(absence|out of office|auto-?reply|r[ée]ponse automatique|automatic reply)", re.I)
SMS_OFFRE = {"site": "créer ou refaire votre site internet", "chatbot": "installer un chatbot sur votre site",
             "vocal": "un assistant vocal qui répond à vos appels et prend vos rendez-vous"}


# ---------- règles horaires / jours fériés ----------
def paques(y):
    a, b, c = y % 19, y // 100, y % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    n = h + l - 7 * m + 114
    return date(y, n // 31, n % 31 + 1)


def feries(y):
    p = paques(y)
    fixes = [(1, 1), (5, 1), (5, 8), (7, 14), (8, 15), (11, 1), (11, 11), (12, 25)]
    return {date(y, m, d) for m, d in fixes} | {p + timedelta(days=n) for n in (1, 39, 50)}


def ouvre(now):
    """Lun-ven, 9h-18h, hors jours fériés."""
    return now.weekday() < 5 and now.date() not in feries(now.year) and 9 <= now.hour < 18


def maintenant(conf):
    tz = conf.get("fuseau", "Europe/Paris")
    try:
        return datetime.now(ZoneInfo(tz)) if ZoneInfo else datetime.now()
    except Exception:
        return datetime.now()


# ---------- base : journal, quotas, montée en charge ----------
def init(c):
    c.execute("CREATE TABLE IF NOT EXISTS log(ts TEXT, canal TEXT, pid INT, kind TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS seen(msgid TEXT PRIMARY KEY)")
    c.execute("CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT)")
    c.commit()


def sent_today(c, canal):
    return c.execute("SELECT COUNT(*) FROM log WHERE canal=? AND substr(ts,1,10)=?", (canal, date.today().isoformat())).fetchone()[0]


def quota(c, canal, conf):
    """Montée en charge : 5/jour la 1re semaine, +5 par semaine, plafonné (protège la réputation du domaine)."""
    plafond = conf.get(f"max_{canal}_par_jour", 30 if canal == "email" else 20)
    first = c.execute("SELECT MIN(ts) FROM log WHERE canal=?", (canal,)).fetchone()[0]
    semaines = (date.today() - date.fromisoformat(first[:10])).days // 7 if first else 0
    return max(0, min(plafond, 5 + 5 * semaines) - sent_today(c, canal))


def journal(c, canal, pid, kind):
    c.execute("INSERT INTO log VALUES(?,?,?,?)", (datetime.now().isoformat(timespec="seconds"), canal, pid, kind)); c.commit()


def notifier(conf, texte):
    print("NOTIF:", texte)
    if conf.get("notify_url"):
        try:
            urllib.request.urlopen(urllib.request.Request(conf["notify_url"], texte.encode(), {"User-Agent": P.UA}), timeout=10)
        except Exception as e:
            print("notif échouée:", e)


# ---------- messages ----------
def relance(r, conf, n):
    h = P.HOOK[r["service"]]
    if n == 1:
        corps = (f"Bonjour,\n\nJe reviens vers vous au sujet de mon précédent message concernant {r['nom']}.\n\n{h['offre']}\n\n"
                 f"Dix minutes d'échange cette semaine vous conviendraient-elles ?\n\n")
        sujet = "Re: " + h["sujet"].format(nom=r["nom"])
    else:
        corps = (f"Bonjour,\n\nDernier message de ma part, je ne souhaite pas vous déranger. {h['offre']}\n\n"
                 f"Si ce n'est pas le bon moment, aucun souci. Sinon, je reste disponible pour une démo gratuite.\n\n")
        sujet = "Re: " + h["sujet"].format(nom=r["nom"])
    return sujet, corps + f"{conf['signature']}\n\n--\n{conf['mention_legale']}\nPour ne plus recevoir mes messages, répondez « STOP »."


def sms_texte(r, conf):
    return (f"Bonjour, c'est {conf['prenom']} ({conf['entreprise']}). Je propose {SMS_OFFRE[r['service']]} pour {r['nom']}. "
            f"Une démo gratuite vous intéresse ? Répondez OUI. Pour ne plus être contacté, répondez STOP.")


def num_fr(tel):
    t = re.sub(r"[^\d+]", "", tel or "")
    if t.startswith("00"):
        t = "+" + t[2:]
    if t.startswith("0"):
        t = "+33" + t[1:]
    return t if re.match(r"^\+33[67]\d{8}$", t) else ""


# ---------- envois ----------
class Mailer:
    def __init__(self, conf, go):
        self.conf, self.go, self.srv = conf, go, None

    def send(self, to, sujet, corps, msgid=None, reply_to_id=None):
        if not self.go:
            print(f"[simulation email] -> {to} | {sujet}"); return msgid
        if self.srv is None:
            self.srv = smtplib.SMTP_SSL(self.conf["smtp_host"], 465, context=ssl.create_default_context())
            self.srv.login(self.conf["smtp_user"], self.conf["smtp_password"])
        m = EmailMessage()
        m["From"], m["To"], m["Subject"] = f"{self.conf['prenom']} <{self.conf['smtp_user']}>", to, sujet
        m["Message-ID"] = msgid = msgid or make_msgid(domain=self.conf["smtp_user"].split("@")[-1])
        m["List-Unsubscribe"] = f"<mailto:{self.conf['smtp_user']}?subject=STOP>"
        if reply_to_id:
            m["In-Reply-To"] = m["References"] = reply_to_id
        m.set_content(corps)
        self.srv.send_message(m)
        time.sleep(self.conf.get("delai_secondes", 90))
        return msgid

    def close(self):
        if self.srv:
            self.srv.quit()


def sms_send(conf, tel, texte, go):
    if not go:
        print(f"[simulation sms] -> {tel} | {texte[:60]}…"); return True
    s = conf.get("sms")
    if not s:
        return False
    req = urllib.request.Request(s["url"], json.dumps({"message": texte, "phoneNumbers": [tel]}).encode(),
                                 {"Content-Type": "application/json", "User-Agent": P.UA})
    import base64
    req.add_header("Authorization", "Basic " + base64.b64encode(f"{s['user']}:{s['password']}".encode()).decode())
    try:
        urllib.request.urlopen(req, timeout=20); time.sleep(conf.get("delai_secondes", 90)); return True
    except Exception as e:
        print("SMS échoué:", e); return False


# ---------- lecture des réponses (IMAP) ----------
def texte_mail(msg):
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == "text/plain":
                return (part.get_payload(decode=True) or b"").decode(part.get_content_charset() or "utf-8", "replace")
        return ""
    return (msg.get_payload(decode=True) or b"").decode(msg.get_content_charset() or "utf-8", "replace")


def sujet_mail(msg):
    return "".join(t.decode(e or "utf-8", "replace") if isinstance(t, bytes) else t for t, e in decode_header(msg.get("Subject", "")))


def traiter_message(c, conf, msg):
    """Met à jour la base selon un mail reçu. Retourne une description ou None."""
    expediteur = parseaddr(msg.get("From", ""))[1].lower()
    corps, sujet = texte_mail(msg), sujet_mail(msg)
    if expediteur.startswith(("mailer-daemon", "postmaster")):  # rebond
        for adr in set(P.MAIL_RE.findall(corps.lower())):
            cur = c.execute("UPDATE p SET statut='invalide' WHERE email=? AND statut IN ('contacté','audité')", (adr,))
            if cur.rowcount:
                return f"rebond : {adr} marqué invalide"
        return None
    if msg.get("Auto-Submitted", "no") != "no" or AUTO_RE.search(sujet):
        return None  # répondeur automatique
    dom = expediteur.split("@")[-1]
    r = c.execute("SELECT * FROM p WHERE email=? AND statut IN ('contacté','répondu')", (expediteur,)).fetchone() or \
        c.execute("SELECT * FROM p WHERE email LIKE ? AND statut IN ('contacté','répondu') LIMIT 1", (f"%@{dom}",)).fetchone() \
        if dom not in ("gmail.com", "hotmail.fr", "hotmail.com", "outlook.fr", "outlook.com", "yahoo.fr", "orange.fr", "wanadoo.fr", "free.fr", "sfr.fr") else \
        c.execute("SELECT * FROM p WHERE email=? AND statut IN ('contacté','répondu')", (expediteur,)).fetchone()
    if not r:
        return None
    haut = corps.split("\n>")[0][:600].strip()  # sans l'historique cité
    if STOP_RE.search(haut[:200]):
        optout(c, r["email"]); return f"désinscription : {r['nom']} ({r['email']})"
    c.execute("UPDATE p SET statut='répondu', reponse=? WHERE id=?", (haut[:500], r["id"]))
    return f"RÉPONSE de {r['nom']} ({r['email']}) : {haut[:200]}"


def inbox(c, conf):
    if not conf.get("imap_host"):
        return []
    res = []
    M = imaplib.IMAP4_SSL(conf["imap_host"])
    M.login(conf["smtp_user"], conf["smtp_password"])
    M.select("INBOX")
    depuis = (date.today() - timedelta(days=14)).strftime("%d-%b-%Y")
    _, data = M.search(None, f'(SINCE "{depuis}")')
    for num in data[0].split()[-300:]:
        _, d = M.fetch(num, "(RFC822)")
        msg = email.message_from_bytes(d[0][1])
        mid = msg.get("Message-ID", num.decode())
        if c.execute("SELECT 1 FROM seen WHERE msgid=?", (mid,)).fetchone():
            continue
        c.execute("INSERT INTO seen VALUES(?)", (mid,))
        out = traiter_message(c, conf, msg)
        if out:
            res.append(out)
    c.commit(); M.logout()
    return res


def optout(c, cle):
    cle = (cle or "").lower().strip()
    tel = num_fr(cle)
    c.execute("INSERT OR IGNORE INTO optout VALUES(?)", (tel or cle,))
    c.execute("UPDATE p SET statut='optout' WHERE email=? OR (?!='' AND REPLACE(REPLACE(tel,' ',''),'.','') IN (?, ?))",
              (cle, tel, tel, "0" + tel[3:] if tel else "x"))
    c.commit()


# ---------- dossier imports/ ----------
def importer_dossier(go):
    """Importe chaque CSV de imports/ (nom conseillé : metier__ville.csv, ex. garage__avignon.csv) puis le range dans imports/traites/."""
    dossier = P.HERE / "imports"
    dossier.mkdir(exist_ok=True)
    fait = 0
    for f in sorted(dossier.glob("*.csv")):
        metier, _, ville = f.stem.partition("__")
        metier = metier.lower() if metier.lower() in P.METIERS else ""
        print(f"Import de {f.name}" + ("" if go else " (simulation : fichier non importé)"))
        if go:
            P.import_csv(type("A", (), {"fichier": str(f), "metier": metier, "ville": ville.replace("-", " ").title()}))
            (dossier / "traites").mkdir(exist_ok=True)
            f.rename(dossier / "traites" / f"{datetime.now():%Y%m%d-%H%M}-{f.name}")
        fait += 1
    return fait


# ---------- cycle quotidien ----------
def prochaine_cible(c, conf):
    cibles = conf.get("cibles", [])
    if not cibles:
        return None
    i = int((c.execute("SELECT v FROM kv WHERE k='cible'").fetchone() or ["0"])[0])
    c.execute("INSERT OR REPLACE INTO kv VALUES('cible',?)", (str((i + 1) % len(cibles)),)); c.commit()
    return cibles[i % len(cibles)]


def run(a):
    conf = P.cfg()
    c = P.db(); init(c)
    now = maintenant(conf)
    go = a.go
    print(f"== cycle {now:%Y-%m-%d %H:%M} ({'ENVOI RÉEL' if go else 'SIMULATION'}) ==")

    # 1. réponses (à toute heure)
    try:
        for ligne in inbox(c, conf):
            notifier(conf, ligne)
            with open(P.HERE / "reponses.log", "a", encoding="utf-8") as f:
                f.write(f"{now:%Y-%m-%d %H:%M} {ligne}\n")
    except Exception as e:
        print("lecture boîte mail échouée:", e)

    # 1bis. nouveaux CSV déposés dans imports/ (exports omkarcloud Google Maps Extractor) + audit des nouveaux prospects
    try:
        importes = importer_dossier(go)
        if go or importes:
            nouveaux = c.execute("SELECT COUNT(*) FROM p WHERE statut='nouveau'").fetchone()[0]
            if nouveaux and go:
                P.audit(type("A", (), {"max": conf.get("audit_par_cycle", 80)}))
    except Exception as e:
        print("import/audit échoué:", e)

    # 2. envois (jours/heures ouvrés seulement)
    if not ouvre(now) and not a.force:
        print("Hors horaires d'envoi (lun-ven 9h-18h, hors fériés) : pas d'envoi.")
    else:
        opt = {r[0] for r in c.execute("SELECT email FROM optout")}
        mailer = Mailer(conf, go)
        try:
            qe = quota(c, "email", conf)
            # relances par email : J+4 puis J+5
            for n, delai in ((1, 4), (2, 5)):
                limite = (datetime.now() - timedelta(days=delai)).isoformat(timespec="minutes")
                for r in c.execute("SELECT * FROM p WHERE statut='contacté' AND relance=? AND email!='' AND dernier_envoi<=?", (n - 1, limite)).fetchall():
                    if qe <= 0 or r["email"] in opt:
                        continue
                    sujet, corps = relance(r, conf, n)
                    mailer.send(r["email"], sujet, corps, reply_to_id=r["msgid"])
                    if go:
                        c.execute("UPDATE p SET relance=?, dernier_envoi=? WHERE id=?", (n, datetime.now().isoformat(timespec="minutes"), r["id"]))
                        journal(c, "email", r["id"], f"relance{n}")
                    qe -= 1
            # nouveaux contacts par email
            for r in c.execute("SELECT * FROM p WHERE statut='audité' AND email!='' ORDER BY MAX(score_site,score_chatbot,score_vocal) DESC").fetchall():
                if qe <= 0:
                    break
                if r["email"] in opt or max(r["score_site"], r["score_chatbot"], r["score_vocal"]) < a.min_score:
                    continue
                sujet, corps = P.message(r, conf)
                mid = mailer.send(r["email"], sujet, corps)
                if go:
                    c.execute("UPDATE p SET statut='contacté', relance=0, msgid=?, dernier_envoi=?, contacte_le=? WHERE id=?",
                              (mid, datetime.now().isoformat(timespec="minutes"), datetime.now().isoformat(timespec="minutes"), r["id"]))
                    journal(c, "email", r["id"], "premier")
                qe -= 1
        finally:
            mailer.close()
        c.commit()

        # 3. SMS : relance des mobiles sans réponse après la 1re relance, + 1er contact si pas d'email
        if conf.get("sms") or not go:
            qs = quota(c, "sms", conf)
            cand = c.execute("SELECT * FROM p WHERE statut='contacté' AND relance>=1 AND sms_le IS NULL AND dernier_envoi<=?",
                             ((datetime.now() - timedelta(days=3)).isoformat(timespec="minutes"),)).fetchall()
            cand += c.execute("SELECT * FROM p WHERE statut='audité' AND email='' AND sms_le IS NULL ORDER BY MAX(score_site,score_chatbot,score_vocal) DESC").fetchall()
            for r in cand:
                tel = num_fr(r["tel"])
                if qs <= 0 or not tel or tel in opt:
                    continue
                if r["statut"] == "audité" and max(r["score_site"], r["score_chatbot"], r["score_vocal"]) < a.min_score:
                    continue
                if sms_send(conf, tel, sms_texte(r, conf), go):
                    if go:
                        c.execute("UPDATE p SET sms_le=?, statut=CASE WHEN statut='audité' THEN 'sms' ELSE statut END, contacte_le=COALESCE(contacte_le,?) WHERE id=?",
                                  (datetime.now().isoformat(timespec="minutes"),) * 2 + (r["id"],))
                        journal(c, "sms", r["id"], "sms")
                    qs -= 1
            c.commit()

        # 4. clôture : plus de réponse 5 jours après la dernière relance
        if go:
            c.execute("UPDATE p SET statut='terminé' WHERE statut='contacté' AND relance>=2 AND dernier_envoi<=?",
                      ((datetime.now() - timedelta(days=5)).isoformat(timespec="minutes"),))
            c.commit()

    # 5. réapprovisionnement du stock de prospects
    stock = c.execute("SELECT COUNT(*) FROM p WHERE statut='audité' AND (email!='' OR tel!='')").fetchone()[0]
    if stock < 2 * conf.get("max_email_par_jour", 30):
        cible = prochaine_cible(c, conf)
        if not cible and go:
            deja = c.execute("SELECT v FROM kv WHERE k='alerte_stock'").fetchone()
            if not deja or deja[0] != date.today().isoformat():
                notifier(conf, f"Stock de prospects bas ({stock}) : lance une recherche dans Google Maps Extractor et dépose le CSV dans prospection/imports/")
                c.execute("INSERT OR REPLACE INTO kv VALUES('alerte_stock',?)", (date.today().isoformat(),)); c.commit()
        if cible:
            print(f"Stock bas ({stock}) : collecte {cible}")
            try:
                P.collect(type("A", (), {"ville": cible["ville"], "metier": cible["metier"], "max": 150}))
                P.audit(type("A", (), {"max": 80}))
            except Exception as e:
                print("collecte échouée:", e)
    print({r[0]: r[1] for r in c.execute("SELECT statut, COUNT(*) FROM p GROUP BY statut")})
