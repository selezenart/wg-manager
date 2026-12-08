from .services import is_demo_user


def demo_context(request):
    """`is_demo` in every template, for the demo banner."""
    return {"is_demo": is_demo_user(getattr(request, "user", None))}
