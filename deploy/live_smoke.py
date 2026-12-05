"""Live smoke test: fake flatmates on fake phones against a real deployment.

    python deploy/live_smoke.py --base https://wg-manager-beta.vercel.app
    python deploy/live_smoke.py --base https://... --keep   # leave the WG for a real phone

Every flatmate is its own browser session (own cookies) with a phone's
User-Agent. They sign up, join through the invite link and use every part of
the app, and each step prints PASS or FAIL. Standard library only.

All accounts use e-mails ending in @smoke.invalid and a random password per
run. Remove them afterwards with `python manage.py purge_smoke_data --yes`
(run against the same database).

With --keep, the test WG stays and the script prints its invite link, so you
can join from your real phone and see the fake flatmates' expenses, tasks and
shopping list.
"""

import argparse
import http.cookiejar
import json
import re
import secrets
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import date

PHONES = {
    "iphone": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1",
    "pixel": "Mozilla/5.0 (Linux; Android 15; Pixel 9) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Mobile Safari/537.36",
    "galaxy": "Mozilla/5.0 (Linux; Android 14; SM-S921B) AppleWebKit/537.36 (KHTML, like Gecko) "
    "SamsungBrowser/26.0 Chrome/122.0.0.0 Mobile Safari/537.36",
}

# A tiny valid PNG (1x1 pixel), used as a receipt photo.
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360f8cfc0f01f0005000201e2c1"
    "51a60000000049454e44ae426082"
)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Response:
    def __init__(self, status, headers, body):
        self.status, self.headers, self.body = status, headers, body

    @property
    def text(self):
        return self.body.decode("utf-8", "replace")

    @property
    def location(self):
        return self.headers.get("Location", "")


class Phone:
    """One flatmate's phone: a browser session with its own cookies."""

    def __init__(self, base, name, model):
        self.base, self.name, self.model = base, name, model
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.jar), NoRedirect()
        )
        self.user_agent = PHONES[model]
        self.email = None
        self.password = None
        self.user_id = None

    def request(self, method, path, data=None, headers=None):
        url = path if path.startswith("http") else self.base + path
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("User-Agent", self.user_agent)
        req.add_header("Accept-Language", "en")
        for key, value in (headers or {}).items():
            req.add_header(key, value)
        try:
            with self.opener.open(req, timeout=60) as resp:
                return Response(resp.status, resp.headers, resp.read())
        except urllib.error.HTTPError as err:
            return Response(err.code, err.headers, err.read())

    def get(self, path):
        return self.request("GET", path)

    def csrf(self):
        for cookie in self.jar:
            if cookie.name == "csrftoken":
                return cookie.value
        self.get("/accounts/login/")
        for cookie in self.jar:
            if cookie.name == "csrftoken":
                return cookie.value
        raise RuntimeError(f"no CSRF cookie from {self.base} (is the site up?)")

    def post(self, path, fields=None, files=None):
        fields = {"csrfmiddlewaretoken": self.csrf(), **(fields or {})}
        headers = {"Referer": self.base + path, "X-CSRFToken": self.csrf()}
        if files:
            body, content_type = multipart(fields, files)
        else:
            body = urllib.parse.urlencode(fields, doseq=True).encode()
            content_type = "application/x-www-form-urlencoded"
        headers["Content-Type"] = content_type
        return self.request("POST", path, data=body, headers=headers)


def multipart(fields, files):
    boundary = "----smoke" + secrets.token_hex(8)
    parts = []
    for key, values in fields.items():
        for value in values if isinstance(values, list) else [values]:
            parts.append(
                f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n'
                f"{value}\r\n".encode()
            )
    for key, (filename, content, ctype) in files.items():
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"; '
            f'filename="{filename}"\r\nContent-Type: {ctype}\r\n\r\n'.encode()
            + content
            + b"\r\n"
        )
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


class Run:
    def __init__(self):
        self.failures = 0

    def check(self, label, ok, detail=""):
        print(("PASS " if ok else "FAIL ") + label + (f"  ({detail})" if detail and not ok else ""))
        if not ok:
            self.failures += 1
        return ok


def money_form(phone, wg, description, amount, split_type, members, extra=None, files=None):
    fields = {
        "description": description,
        "amount": amount,
        "date": date.today().isoformat(),
        "payer": phone.user_id,
        "split_type": split_type,
    }
    for m in members:
        fields[f"in_{m.user_id}"] = "on"
        fields[f"weight_{m.user_id}"] = "1"
        fields[f"exact_{m.user_id}"] = ""
    fields.update(extra or {})
    return phone.post(f"/wgs/{wg}/expenses/new/", fields, files)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", required=True, help="e.g. https://wg-manager-beta.vercel.app")
    parser.add_argument("--keep", action="store_true", help="print an invite link for a real phone")
    args = parser.parse_args()
    base = args.base.rstrip("/")
    run_id = secrets.token_hex(3)
    password = secrets.token_urlsafe(16)
    r = Run()
    print(f"Run {run_id} against {base}\n")

    anna = Phone(base, "Anna", "iphone")
    ben = Phone(base, "Ben", "pixel")
    cem = Phone(base, "Cem", "galaxy")
    olga = Phone(base, "Olga", "iphone")  # not in the WG
    anon = Phone(base, "Anonymous", "pixel")
    flat = [anna, ben, cem]

    # --- accounts -------------------------------------------------------------
    for p in [anna, ben, cem, olga]:
        p.email, p.password = f"{p.name.lower()}-{run_id}@smoke.invalid", password
        resp = p.post(
            "/accounts/signup/",
            {
                "email": p.email,
                "name": f"{p.name} {run_id}",
                "language": "en",
                "password1": password,
                "password2": password,
            },
        )
        r.check(f"{p.name} signs up on {p.model}", resp.status == 302, f"status {resp.status}")

    # --- WG and invite ----------------------------------------------------------
    resp = anna.post("/wgs/", {"name": f"Smoke WG {run_id}"})
    match = re.search(r"/wgs/(\d+)/", resp.location)
    if not r.check("Anna creates a WG", bool(match), f"status {resp.status}"):
        return finish(r)
    wg = match.group(1)
    anna.post(f"/wgs/{wg}/invite/")
    invite = re.search(
        r'id="invite-url"[^>]*value="([^"]+)"|value="([^"]+)"[^>]*id="invite-url"',
        anna.get(f"/wgs/{wg}/").text,
    )
    invite_url = invite and (invite.group(1) or invite.group(2))
    if not r.check("Anna gets an invite link", bool(invite_url)):
        return finish(r)
    invite_path = urllib.parse.urlparse(invite_url).path
    for p in [ben, cem]:
        p.get(invite_path)
        resp = p.post(invite_path)
        r.check(
            f"{p.name} joins via the link",
            resp.status == 302 and f"/wgs/{wg}/" in resp.location,
            f"status {resp.status}",
        )
    members = anna.get(f"/wgs/{wg}/").text
    r.check("WG page lists all three", all(f"{p.name} {run_id}" in members for p in flat))

    form = anna.get(f"/wgs/{wg}/expenses/new/").text
    for p in flat:
        m = re.search(rf'<option value="(\d+)"[^>]*>{p.name} {run_id}</option>', form)
        p.user_id = m and m.group(1)
    r.check("user ids found in the expense form", all(p.user_id for p in flat))

    # --- access -----------------------------------------------------------------
    resp = anon.get(f"/wgs/{wg}/")
    r.check(
        "anonymous visitor is sent to login",
        resp.status == 302 and "/accounts/login/" in resp.location,
    )
    for path in [
        f"/wgs/{wg}/",
        f"/wgs/{wg}/expenses/",
        f"/wgs/{wg}/putzplan/",
        f"/wgs/{wg}/shopping/",
    ]:
        r.check(f"outsider gets 404 for {path}", olga.get(path).status == 404)

    # --- expenses ---------------------------------------------------------------
    resp = money_form(
        anna, wg, "Rewe", "30,00", "equal", flat, files={"receipt": ("bon.png", PNG, "image/png")}
    )
    r.check("equal split with a receipt photo", resp.status == 302, f"status {resp.status}")
    resp = money_form(
        ben,
        wg,
        "Strom",
        "90,00",
        "shares",
        flat,
        extra={
            f"weight_{anna.user_id}": "2",
            f"weight_{ben.user_id}": "1",
            f"weight_{cem.user_id}": "0",
        },
    )
    r.check("split by shares", resp.status == 302, f"status {resp.status}")
    resp = money_form(
        cem,
        wg,
        "Pizza",
        "25,00",
        "exact",
        flat,
        extra={f"exact_{anna.user_id}": "20", f"exact_{cem.user_id}": "5"},
    )
    r.check("exact amounts", resp.status == 302, f"status {resp.status}")
    resp = money_form(
        cem,
        wg,
        "Bad",
        "25,00",
        "exact",
        flat,
        extra={f"exact_{anna.user_id}": "20", f"exact_{cem.user_id}": "4,99"},
    )
    r.check(
        "exact amounts that don't add up are refused",
        resp.status == 200 and "still missing" in resp.text,
    )

    listing = ben.get(f"/wgs/{wg}/expenses/").text
    expense_ids = re.findall(rf"/wgs/{wg}/expenses/(\d+)/", listing)
    r.check("all three expenses listed", all(d in listing for d in ["Rewe", "Strom", "Pizza"]))
    receipt_path = None
    for eid in expense_ids:
        if f"/wgs/{wg}/expenses/{eid}/receipt/" in ben.get(f"/wgs/{wg}/expenses/{eid}/").text:
            receipt_path = f"/wgs/{wg}/expenses/{eid}/receipt/"
            break
    if r.check("receipt link on the expense", bool(receipt_path)):
        resp = ben.get(receipt_path)
        r.check(
            "flatmate can open the receipt",
            resp.status == 200 and resp.body == PNG,
            f"status {resp.status}",
        )
        r.check("outsider gets 404 for the receipt", olga.get(receipt_path).status == 404)
        r.check("anonymous gets no receipt", anon.get(receipt_path).status == 302)

    big = b"\x89PNG" + b"0" * (4 * 1024 * 1024 + 1024)
    resp = money_form(
        anna, wg, "Big photo", "1", "equal", flat, files={"receipt": ("big.png", big, "image/png")}
    )
    r.check(
        "receipt just over 4 MB gets a friendly error",
        resp.status == 200 and "at most 4 MB" in resp.text,
        f"status {resp.status}",
    )
    huge = b"\x89PNG" + b"0" * (5 * 1024 * 1024)
    resp = money_form(
        anna,
        wg,
        "Huge photo",
        "1",
        "equal",
        flat,
        files={"receipt": ("huge.png", huge, "image/png")},
    )
    print(f"INFO 5 MB photo -> HTTP {resp.status} (the platform's own limit is 4.5 MB per request)")

    # --- German -----------------------------------------------------------------
    cem.post("/i18n/setlang/", {"language": "de", "next": "/"})
    page = cem.get(f"/wgs/{wg}/expenses/").text
    r.check("Cem switches to German", "Ausgabe eintragen" in page and "€" in page)

    # --- Putzplan ---------------------------------------------------------------
    for chore in ["Küche", "Bad", "Müll"]:
        anna.post(f"/wgs/{wg}/putzplan/chores/", {"name": chore, "frequency_weeks": "1"})
    plan = anna.get(f"/wgs/{wg}/putzplan/").text
    task_ids = re.findall(rf"/wgs/{wg}/putzplan/tasks/(\d+)/done/", plan)
    r.check(
        "Putzplan has three tasks this week", len(set(task_ids)) == 3, f"found {len(set(task_ids))}"
    )
    if task_ids:
        tid = task_ids[0]
        anna.post(f"/wgs/{wg}/putzplan/tasks/{tid}/done/")
        after = anna.get(f"/wgs/{wg}/putzplan/").text
        r.check(
            "a task can be marked done",
            f"/putzplan/tasks/{tid}/reopen/" in after
            and f"/putzplan/tasks/{tid}/done/" not in after,
        )
    week = re.search(r'name="week" value="([\d-]+)"', plan)
    if week:
        ben.post(f"/wgs/{wg}/putzplan/away/", {"week": week.group(1), "away": "1"})
        r.check(
            "Ben marks himself away",
            bool(re.search(rf"Away:[^<]*Ben {run_id}", anna.get(f"/wgs/{wg}/putzplan/").text)),
        )

    # --- shopping list ------------------------------------------------------------
    for item in ["Hafermilch", "Kaffee"]:
        cem.post(f"/wgs/{wg}/shopping/add/", {"name": item, "quantity": ""})
    items = re.findall(rf"/wgs/{wg}/shopping/(\d+)/toggle/", cem.get(f"/wgs/{wg}/shopping/").text)
    for item_id in items:
        cem.post(f"/wgs/{wg}/shopping/{item_id}/toggle/")
    resp = cem.post(f"/wgs/{wg}/shopping/checkout/", {"items": items, "amount": "9,99"})
    r.check(
        "ticked items become one expense",
        resp.status == 302 and "/expenses/" in resp.location,
        f"status {resp.status}",
    )

    # --- API ----------------------------------------------------------------------
    api = Phone(base, "Ben API", "pixel")  # no session cookie: token auth only
    resp = api.request(
        "POST",
        "/api/auth/token/",
        urllib.parse.urlencode({"username": ben.email, "password": password}).encode(),
        {"Content-Type": "application/x-www-form-urlencoded"},
    )
    token = resp.status == 200 and json.loads(resp.body).get("token")
    if r.check("API token for Ben", bool(token), f"status {resp.status}"):
        auth = {"Authorization": f"Token {token}"}
        resp = api.request("GET", "/api/wgs/", headers=auth)
        r.check("API lists Ben's WG", resp.status == 200 and f"Smoke WG {run_id}" in resp.text)
        resp = api.request("GET", f"/api/wgs/{wg}/balances/", headers=auth)
        r.check(
            "API balances sum to 0",
            resp.status == 200 and sum(b["cents"] for b in json.loads(resp.body)) == 0,
        )
    resp = olga.request("GET", f"/api/wgs/{wg}/")
    r.check("outsider gets 404 from the API", resp.status == 404)

    # --- privacy ------------------------------------------------------------------
    resp = ben.get("/accounts/export/")
    r.check(
        "Ben downloads his data",
        resp.status == 200
        and ben.email.encode() in resp.body
        and "attachment" in resp.headers.get("Content-Disposition", ""),
    )
    resp = cem.post("/accounts/delete/", {"password": password})
    r.check(
        "deleting is refused while Cem owes money",
        resp.status == 200 and "Rechne zuerst" in resp.text,
    )

    # --- settle up ---------------------------------------------------------------
    settle = anna.get(f"/wgs/{wg}/expenses/settle/").text
    transfers = re.findall(
        r'name="from_user" value="(\d+)">\s*<input type="hidden" name="to_user" value="(\d+)">'
        r'\s*<input type="hidden" name="amount" value="([\d.]+)">',
        settle,
    )
    r.check("settle up suggests transfers", len(transfers) > 0)
    by_id = {p.user_id: p for p in flat}
    for from_id, to_id, amount in transfers:
        by_id[from_id].post(
            f"/wgs/{wg}/expenses/settle/record/",
            {"from_user": from_id, "to_user": to_id, "amount": amount},
        )
    r.check(
        "everyone marks their transfer as paid",
        "Everyone is settled up" in anna.get(f"/wgs/{wg}/expenses/settle/").text,
        f"{len(transfers)} transfers",
    )

    # --- account deletion ------------------------------------------------------
    resp = cem.post("/accounts/delete/", {"password": password})
    r.check("Cem deletes his account once settled", resp.status == 302, f"status {resp.status}")
    fresh = Phone(base, "Cem again", "galaxy")
    resp = fresh.post("/accounts/login/", {"username": cem.email, "password": password})
    r.check("deleted account can't log in", resp.status == 200)
    r.check(
        "history shows 'Deleted user'",
        "Deleted user" in anna.get(f"/wgs/{wg}/expenses/").text
        or any("Deleted user" in anna.get(f"/wgs/{wg}/expenses/{e}/").text for e in expense_ids),
    )

    if args.keep:
        print(f"\nTest WG kept. Join it from your real phone (link valid 7 days):\n  {invite_url}")
        print("Sign up there with your own account; the fake flatmates are Anna and Ben.")
    return finish(r)


def finish(r):
    print("\nClean up later with:  python manage.py purge_smoke_data --yes")
    print(f"\n{'All checks passed' if not r.failures else f'{r.failures} check(s) FAILED'}.")
    return 1 if r.failures else 0


if __name__ == "__main__":
    sys.exit(main())
