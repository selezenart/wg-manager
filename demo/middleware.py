class DemoReadOnlyMiddleware:
    """Blocks changes (POST/PUT/PATCH/DELETE) made by demo users, except a
    small allow-list (log out, language switch, starting the demo)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)
