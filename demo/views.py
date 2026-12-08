from django.contrib.auth import login, logout
from django.shortcuts import redirect
from django.urls import reverse

from .services import demo_login_user, get_demo_wg, is_demo_user


def start(request):
    """POST: sign the visitor in as the demo user and open the demo WG."""
    if request.method != "POST":
        return redirect("login")
    if request.user.is_authenticated and not is_demo_user(request.user):
        logout(request)  # never mix a real account with the demo
    user = demo_login_user()
    login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    wg = get_demo_wg()
    if wg is None:  # the nightly reset is rebuilding it right now
        return redirect(reverse("wgs:list"))
    return redirect(reverse("expenses:list", args=[wg.pk]))
