"""Vérification d'emails sans rien envoyer : syntaxe, domaine jetable, MX/DNS.
(Pas de sondage SMTP : le port 25 est souvent bloqué et ça peut faire blacklister ton IP.)
Un doute (DNS indisponible) ne supprime jamais une adresse : seule une preuve d'invalidité le fait."""
import re, shutil, socket, subprocess

SYNTAXE = re.compile(r"^[a-z0-9._%+-]{1,64}@([a-z0-9-]+\.)+[a-z]{2,}$")
JETABLES = {"mailinator.com", "yopmail.com", "guerrillamail.com", "10minutemail.com", "tempmail.com", "trashmail.com", "sharklasers.com"}
_cache = {}
_dns_ok = None


def dns_disponible():
    """Garde-fou : si un domaine qui existe à coup sûr ne résout pas, le DNS est en panne -> on ne supprime rien."""
    global _dns_ok
    if _dns_ok is None:
        try:
            socket.getaddrinfo("gmail.com", None); _dns_ok = True
        except Exception:
            _dns_ok = False
    return _dns_ok


def _mx(domaine):
    """True = domaine mail valide, False = n'existe pas, None = indéterminé."""
    try:
        import dns.resolver, dns.exception  # pip install dnspython (optionnel)
        try:
            return bool(list(dns.resolver.resolve(domaine, "MX")))
        except dns.resolver.NXDOMAIN:
            return False
        except dns.resolver.NoAnswer:
            try:
                return bool(list(dns.resolver.resolve(domaine, "A")))
            except Exception:
                return False
        except Exception:
            return None
    except ImportError:
        pass
    if shutil.which("dig"):
        try:
            p = subprocess.run(["dig", "+short", "+time=4", "+tries=1", "MX", domaine], capture_output=True, text=True, timeout=10)
            if p.returncode == 0 and p.stdout.strip():
                return True
        except Exception:
            pass
    try:  # repli : le domaine résout-il au moins ?
        socket.getaddrinfo(domaine, None)
        return True
    except socket.gaierror as e:
        return False if e.errno == socket.EAI_NONAME else None
    except Exception:
        return None


def verifier(adr):
    """Retourne (ok, raison)."""
    adr = (adr or "").strip().lower()
    if not SYNTAXE.match(adr):
        return False, "syntaxe invalide"
    dom = adr.split("@")[1]
    if dom in JETABLES:
        return False, "domaine jetable"
    if not dns_disponible():
        return True, "non vérifié (DNS indisponible)"
    if dom not in _cache:
        _cache[dom] = _mx(dom)
    if _cache[dom] is False:
        return False, "domaine inexistant ou sans serveur mail"
    return True, "ok" if _cache[dom] else "non vérifié (DNS indisponible)"
