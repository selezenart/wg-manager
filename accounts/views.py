from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST
from django.views.i18n import set_language as django_set_language

from demo.services import is_demo_user

from . import services
from .forms import DeleteAccountForm, SignupForm


@require_POST
def set_language(request):
    """Django's language switcher, plus: remember the choice on the user."""
    code = request.POST.get("language")
    if (
        request.user.is_authenticated
        and not is_demo_user(request.user)  # the demo account is shared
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


# --- GDPR -----------------------------------------------------------------------


def privacy(request):
    """Public privacy page (no login needed)."""
    return render(request, "privacy.html", {"contact_email": settings.PRIVACY_CONTACT_EMAIL})


@never_cache
@login_required
def export_data(request):
    """Logged-in user downloads their own data as JSON."""
    data = services.export_user_data(request.user)
    response = JsonResponse(data, json_dumps_params={"indent": 2, "ensure_ascii": False})
    filename = f"wg-manager-data-{timezone.localdate().isoformat()}.json"
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


@login_required
def delete_account(request):
    """Logged-in user deletes their account (GET confirms, POST deletes)."""
    form = DeleteAccountForm(request.user, request.POST or None)
    open_wgs = services.wgs_with_open_balance(request.user)
    if request.method == "POST" and form.is_valid() and not open_wgs:
        try:
            services.delete_account(request.user)
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            logout(request)
            messages.success(request, _("Your account has been deleted."))
            return redirect("login")
    context = {
        "form": form,
        "open_wgs": open_wgs,
        "contact_email": settings.PRIVACY_CONTACT_EMAIL,
    }
    return render(request, "accounts/delete.html", context)
