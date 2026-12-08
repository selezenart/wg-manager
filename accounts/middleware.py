from django.utils import translation

from demo.services import is_demo_user


class UserLanguageMiddleware:
    """Use the logged-in user's saved language instead of the browser's.

    Must come after AuthenticationMiddleware (needs request.user) and after
    LocaleMiddleware (which it overrides for logged-in users).
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        # Demo users share one account: cookie / browser decide their language.
        if (
            user is not None
            and user.is_authenticated
            and user.language
            and not is_demo_user(user)
        ):
            translation.activate(user.language)
            request.LANGUAGE_CODE = user.language
        return self.get_response(request)
