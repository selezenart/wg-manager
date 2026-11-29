from django.contrib import admin
from django.urls import include, path
from django.views.generic import RedirectView

from accounts import views as account_views

urlpatterns = [
    path("", RedirectView.as_view(pattern_name="wgs:list", permanent=False)),
    path("admin/", admin.site.urls),
    path("accounts/signup/", account_views.signup, name="signup"),
    path("accounts/", include("django.contrib.auth.urls")),
    path("i18n/setlang/", account_views.set_language, name="set_language"),
    path("wgs/", include("wgs.urls")),
    path("wgs/<int:pk>/expenses/", include("expenses.urls")),
    path("wgs/<int:pk>/putzplan/", include("chores.urls")),
    path("wgs/<int:pk>/shopping/", include("shopping.urls")),
]
