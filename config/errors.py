"""Error views that need more than Django's defaults give them."""

from django.shortcuts import render


def csrf_failure(request, reason=""):
    """Django renders its CSRF page without the request, so the site header can't
    show who is logged in. Render it like every other page instead."""
    return render(request, "403_csrf.html", status=403)
