from django.conf import settings
from django.contrib.auth import login
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST
from django.views.i18n import set_language as django_set_language

from .forms import SignupForm


@require_POST
def set_language(request):
    """Django's language switcher, plus: remember the choice on the user."""
    code = request.POST.get("language")
    if (
        request.user.is_authenticated
        and code in dict(settings.LANGUAGES)
        and code != request.user.language
    ):
        request.user.language = code
        request.user.save(update_fields=["language"])
    return django_set_language(request)


def _safe_next(request):
    nxt = request.POST.get("next") or request.GET.get("next")
    if nxt and url_has_allowed_host_and_scheme(
        nxt, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return nxt
    return None


def signup(request):
    if request.user.is_authenticated:
        return redirect(settings.LOGIN_REDIRECT_URL)
    if request.method == "POST":
        form = SignupForm(request.POST)
        if form.is_valid():
            user = form.save()
            login(request, user)
            return redirect(_safe_next(request) or settings.LOGIN_REDIRECT_URL)
    else:
        form = SignupForm()
    return render(
        request, "registration/signup.html", {"form": form, "next": _safe_next(request)}
    )


# --- GDPR (week 6 contract; built in Track B) -----------------------------------


def privacy(request):
    """Public privacy page (no login needed)."""
    raise NotImplementedError


def export_data(request):
    """Logged-in user downloads their own data as JSON."""
    raise NotImplementedError


def delete_account(request):
    """Logged-in user deletes their account (GET confirms, POST deletes)."""
    raise NotImplementedError
