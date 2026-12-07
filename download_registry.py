"""Download the newest registry export from the DPS website into data/.

Usage:
    python3 download_registry.py                  # log in, download the newest export if it's new
    python3 download_registry.py --check          # log in and show what's available; download nothing
    python3 download_registry.py --refresh [connection]   # after a new download, run refresh.py on it
    python3 download_registry.py --loop 24 --refresh      # keep running, check every 24 hours

Settings come from the environment or the repo's .env file (gitignored). Never commit them.
    SOR_USERNAME       your TxDPS public website login (email address or user ID)
    SOR_PASSWORD       its password
  DPS sometimes asks for your contact details before a download ("Contact Information").
  If it does, the script fills them in from these:
    SOR_CONTACT_LAST_NAME, SOR_CONTACT_FIRST_NAME, SOR_CONTACT_ORGANIZATION, SOR_CONTACT_PHONE,
    SOR_CONTACT_EMAIL, SOR_CONTACT_ADDRESS, SOR_CONTACT_CITY, SOR_CONTACT_STATE (e.g. Texas),
    SOR_CONTACT_ZIP

What one run does
1. Logs in at https://sor.dps.texas.gov (the same login form you use in the browser).
2. Opens the Download Registry page and finds the "Current Data" export link
   (for example 20261202_DATA-CURRENT.zip). If DPS shows the contact form instead, it fills it in
   from the settings above, saves it, and opens the page again.
3. If data/<that file name> already exists, stops: nothing new. Otherwise downloads it to a
   temporary file, checks it's a real zip, and renames it into place, so refresh.py never sees a
   half-downloaded file.
4. Logs out. With --refresh, runs refresh.py on the new zip.

Downloads are about 40 MB. DPS updates the export twice a week, so checking once a day is plenty.
Exit codes: 0 done or nothing new, 1 error (login, network, bad file), 2 DPS asked for contact
details that aren't set. Standard library only; Python 3.8+.
"""
import argparse
import html.parser
import http.cookiejar
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

from fetch_removal_emails import load_dotenv

ROOT = Path(__file__).resolve().parent
BASE = "https://sor.dps.texas.gov"
LOGIN_URL = BASE + "/Profile/Security/Login"
DOWNLOAD_PAGE = BASE + "/Home/Export/Download"
LOGOUT_URL = BASE + "/Profile/Security/Logout"
USER_AGENT = "sor-registry-download/1.0 (+TxDPS public website account holder)"
EXIT_OK, EXIT_ERROR, EXIT_NEEDS_CONTACT = 0, 1, 2

# Contact form label (lowercase, as DPS shows it) -> setting that fills it.
CONTACT_FIELDS = {
    "last name": "SOR_CONTACT_LAST_NAME", "first name": "SOR_CONTACT_FIRST_NAME",
    "organization name": "SOR_CONTACT_ORGANIZATION", "phone number": "SOR_CONTACT_PHONE",
    "email address": "SOR_CONTACT_EMAIL", "address": "SOR_CONTACT_ADDRESS", "city": "SOR_CONTACT_CITY",
    "state": "SOR_CONTACT_STATE", "zip code": "SOR_CONTACT_ZIP",
}


class SorError(Exception):
    pass


class NeedsContact(SorError):
    pass


# ---------- reading the DPS pages ----------

class PageParser(html.parser.HTMLParser):
    """Collects forms (fields, selects with options, labels) and links from one page."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.forms, self.links, self.labels = [], [], {}
        self._form = self._select = self._label = self._link = None
        self._text = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form":
            self._form = {"action": a.get("action") or "", "method": (a.get("method") or "get").lower(),
                          "fields": []}
            self.forms.append(self._form)
        elif tag in ("input", "textarea") and self._form is not None:
            self._form["fields"].append({"tag": tag, "name": a.get("name"), "id": a.get("id"),
                                         "type": (a.get("type") or "text").lower(), "value": a.get("value") or ""})
        elif tag == "select" and self._form is not None:
            self._select = {"tag": "select", "name": a.get("name"), "id": a.get("id"), "type": "select",
                            "value": "", "options": []}
            self._form["fields"].append(self._select)
        elif tag == "option" and self._select is not None:
            self._select["options"].append([a.get("value", ""), ""])
            if "selected" in a:
                self._select["value"] = a.get("value", "")
        elif tag == "label":
            self._label, self._text = a.get("for"), []
        elif tag == "a" and a.get("href"):
            self._link, self._text = a["href"], []

    def handle_data(self, data):
        self._text.append(data)
        if self._select is not None and self._select["options"]:
            self._select["options"][-1][1] += data

    def handle_endtag(self, tag):
        text = " ".join("".join(self._text).split())
        if tag == "label" and self._label:
            self.labels[self._label] = text
            self._label = None
        elif tag == "a" and self._link:
            self.links.append((self._link, text))
            self._link = None
        elif tag == "select":
            self._select = None
        elif tag == "form":
            self._form = None


def parse(page):
    p = PageParser()
    p.feed(page)
    for f in p.forms:
        for fld in f["fields"]:
            label = p.labels.get(fld.get("id") or "", "")
            fld["label"] = re.sub(r"\s*\(required\)\s*$", "", label, flags=re.I).strip().lower()
    return p


def form_data(form, overrides=None):
    """Field values as the browser would send them (hidden fields and the anti-forgery token included)."""
    data = {}
    for f in form["fields"]:
        if not f["name"] or f["type"] in ("submit", "button", "checkbox", "radio", "file"):
            continue
        data[f["name"]] = f["value"]
    data.update(overrides or {})
    return data


def is_login_page(p):
    return any("Password" in {f["name"] for f in form["fields"]} for form in p.forms)


def contact_form(p):
    """The contact-details form, if the page is asking for it."""
    for form in p.forms:
        labels = {f["label"] for f in form["fields"]}
        if {"last name", "first name", "zip code"} <= labels:
            return form
    return None


def fill_contact(form, env=os.environ):
    """Values for the contact form from SOR_CONTACT_* settings. Raises NeedsContact if any are missing."""
    values, missing = {}, []
    for f in form["fields"]:
        setting = CONTACT_FIELDS.get(f["label"])
        if not setting or not f["name"]:
            continue
        v = env.get(setting, "").strip()
        if not v:
            missing.append(setting)
            continue
        if f["type"] == "select":
            match = [val for val, text in f["options"] if v.lower() in (text.strip().lower(), val.lower())]
            if not match:
                raise NeedsContact(f"{setting}={v!r} is not one of the choices for {f['label']!r}")
            v = match[0]
        values[f["name"]] = v
    if missing:
        raise NeedsContact("DPS is asking for contact details before the download. Set these in .env: "
                           + ", ".join(missing))
    return form_data(form, values)


def current_export_link(p):
    """(url, date) of the newest Current Data export on the download page."""
    found = []
    for href, _text in p.links:
        q = urllib.parse.parse_qs(urllib.parse.urlparse(href).query)
        if "DownloadFile" in href and q.get("exportcode", [""])[0].upper() == "DATA-CURRENT":
            found.append((q.get("date", [""])[0], urllib.parse.urljoin(BASE, href)))
    if not found:
        return None
    date, url = max(found)
    return url, date


# ---------- talking to DPS ----------

class Session:
    def __init__(self, timeout=60):
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.timeout = timeout

    def open(self, url, data=None):
        body = urllib.parse.urlencode(data).encode() if data is not None else None
        req = urllib.request.Request(url, data=body, headers={"User-Agent": USER_AGENT})
        return self.opener.open(req, timeout=self.timeout)

    def page(self, url, data=None):
        with self.open(url, data) as r:
            return r.geturl(), parse(r.read().decode("utf-8", errors="replace"))

    def login(self, username, password):
        _url, p = self.page(LOGIN_URL + "?ReturnUrl=%2FHome%2FExport%2FDownload")
        form = next((f for f in p.forms if "Password" in {x["name"] for x in f["fields"]}), None)
        if not form:
            raise SorError("could not find the DPS login form; the website may have changed")
        url, p = self.page(urllib.parse.urljoin(LOGIN_URL, form["action"] or LOGIN_URL),
                           form_data(form, {"UserName": username, "Password": password}))
        if is_login_page(p):
            raise SorError("DPS login failed: check SOR_USERNAME and SOR_PASSWORD (try logging in in a browser)")
        return url, p

    def logout(self):
        try:
            self.open(LOGOUT_URL).close()
        except (urllib.error.URLError, OSError):
            pass


def download(session, url, dest_dir, say=print):
    """Download url into dest_dir. Returns the final path, or None if that file already exists."""
    with session.open(url) as r:
        ctype = r.headers.get("Content-Type", "")
        m = re.search(r'filename="?([^";]+)"?', r.headers.get("Content-Disposition", ""))
        if "zip" not in ctype and "octet-stream" not in ctype:
            raise SorError(f"DPS sent {ctype or 'an unknown type'} instead of a zip file")
        name = Path(m.group(1) if m else "DATA-CURRENT.zip").name
        dest = dest_dir / name
        if dest.exists():
            return None
        dest_dir.mkdir(parents=True, exist_ok=True)
        part = dest.with_suffix(dest.suffix + ".part")
        size = int(r.headers.get("Content-Length") or 0)
        say(f"downloading {name} ({size / 1e6:.0f} MB)" if size else f"downloading {name}")
        with open(part, "wb") as f:
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
    if size and part.stat().st_size != size:
        part.unlink()
        raise SorError(f"download incomplete: got {part.stat().st_size} of {size} bytes")
    if not zipfile.is_zipfile(part):
        part.unlink()
        raise SorError("the downloaded file is not a valid zip")
    part.rename(dest)
    return dest


def run_once(a, say=print):
    username, password = os.getenv("SOR_USERNAME", ""), os.getenv("SOR_PASSWORD", "")
    if not username or not password:
        say("ERROR set SOR_USERNAME and SOR_PASSWORD in .env (see the top of this file)")
        return EXIT_ERROR
    dest_dir = Path(a.dest).expanduser()
    s = Session()
    try:
        url, p = s.login(username, password)
        say(f"logged in to {BASE} as {username}")
        if not url.startswith(DOWNLOAD_PAGE):
            url, p = s.page(DOWNLOAD_PAGE)
        form = contact_form(p)
        if form:
            if a.check:
                say("DPS is asking for contact details before the next download (--check: not submitted)")
                return EXIT_OK
            say("DPS asked for contact details; filling them in from SOR_CONTACT_* in .env")
            s.page(urllib.parse.urljoin(url, form["action"] or url), fill_contact(form))
            url, p = s.page(DOWNLOAD_PAGE)
            if contact_form(p):
                raise SorError("DPS still asks for contact details after saving them; open the site in a "
                               "browser to see what it wants")
        link = current_export_link(p)
        if not link:
            raise SorError(f"no Current Data export link on {url}; the website may have changed")
        export_url, export_date = link
        say(f"newest export on DPS: {export_date}_DATA-CURRENT")
        if a.check:
            have = sorted(x.name for x in dest_dir.glob("*_DATA-CURRENT.zip"))
            say(f"already in {dest_dir}: {', '.join(have) or 'none'}")
            return EXIT_OK
        # The link already says which export it is; don't fetch 40 MB just to find we have it.
        path = None if (dest_dir / f"{export_date}_DATA-CURRENT.zip").exists() else download(s, export_url, dest_dir, say)
    except NeedsContact as e:
        say(f"ERROR {e}")
        return EXIT_NEEDS_CONTACT
    except (SorError, urllib.error.URLError, OSError) as e:
        say(f"ERROR {e}")
        return EXIT_ERROR
    finally:
        s.logout()
    if path is None:
        say(f"{export_date}_DATA-CURRENT.zip is already in {dest_dir}; nothing new")
        return EXIT_OK
    say(f"saved {path}")
    if a.refresh:
        cmd = [sys.executable, str(ROOT / "refresh.py")] + ([a.refresh] if a.refresh != "-" else []) + ["--zip", str(path)]
        say("running refresh.py on it")
        return subprocess.call(cmd, cwd=ROOT)
    return EXIT_OK


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="log in and show what's available; download nothing")
    ap.add_argument("--dest", default=str(ROOT / "data"), help="folder to save the zip in (default data/)")
    ap.add_argument("--refresh", nargs="?", const="-", metavar="CONNECTION",
                    help="run refresh.py on a new download (optionally give the database connection)")
    ap.add_argument("--loop", type=float, metavar="HOURS", help="keep running, checking every HOURS")
    a = ap.parse_args(argv)
    load_dotenv()
    sys.stdout.reconfigure(line_buffering=True)  # keep our lines in order with child scripts' output
    while True:
        code = run_once(a)
        if not a.loop:
            return code
        print(f"next check in {a.loop:g} h")
        time.sleep(a.loop * 3600)


if __name__ == "__main__":
    sys.exit(main())
