"""Recruiter demo: a demo WG with realistic data (week-6 contract; built later).

Demo accounts have e-mails ending in DEMO_DOMAIN and no usable password; the
only way in is the "Try the demo" button (demo.views.start).
"""

DEMO_DOMAIN = "@demo.invalid"


def is_demo_user(user):
    return bool(getattr(user, "is_authenticated", False)) and user.email.lower().endswith(
        DEMO_DOMAIN
    )


def reset_demo(today=None):
    """Delete and rebuild the demo WG with data dated around `today`.
    Returns a dict of counts. Run nightly by the `reset-demo` schedule."""
    raise NotImplementedError


def demo_login_user():
    """The demo account a visitor is signed in as (creating the demo if missing)."""
    raise NotImplementedError
