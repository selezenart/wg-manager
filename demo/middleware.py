from django.contrib.messages import INFO
from django.contrib.messages.storage import default_storage
from django.http import JsonResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _

from .services import get_demo_wg, is_demo_user

SAFE_METHODS = {"GET", "HEAD", "OPTIONS", "TRACE"}


class DemoReadOnlyMiddleware:
    """Blocks changes (POST/PUT/PATCH/DELETE) made by demo users, except a
    small allow-list (log out, language switch, starting the demo)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if (
            request.method not in SAFE_METHODS
            and is_demo_user(getattr(request, "user", None))
            and request.path not in self._allowed()
        ):
            return self._block(request)
        return self.get_response(request)

    @staticmethod
    def _allowed():
        return {reverse("logout"), reverse("set_language"), reverse("demo-start")}

    def _block(self, request):
        text = _("This is a read-only demo. Sign up to try it with your own WG.")
        if request.path.startswith("/api/"):
            return JsonResponse({"detail": text}, status=403)
        referer = request.META.get("HTTP_REFERER", "")
        if referer and url_has_allowed_host_and_scheme(
            referer, allowed_hosts={request.get_host()}, require_https=request.is_secure()
        ):
            target = referer
        else:
            wg = get_demo_wg()
            target = reverse("expenses:list", args=[wg.pk]) if wg else reverse("wgs:list")
        response = redirect(target)
        # MessageMiddleware sits after this one in MIDDLEWARE, so request._messages
        # doesn't exist yet: set the storage up here and write it to the response.
        if not hasattr(request, "_messages"):
            request._messages = default_storage(request)
        request._messages.add(INFO, text)
        request._messages.update(response)
        return response
