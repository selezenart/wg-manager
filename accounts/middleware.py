from django.utils import translation


class UserLanguageMiddleware:
    """Use the logged-in user's saved language instead of the browser's.

    Must come after AuthenticationMiddleware (needs request.user) and after
    LocaleMiddleware (which it overrides for logged-in users).
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated and user.language:
            translation.activate(user.language)
            request.LANGUAGE_CODE = user.language
        return self.get_response(request)
