from django.contrib import admin
from django.urls import include, path
from django.views.generic import RedirectView
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView
from rest_framework.authtoken.views import obtain_auth_token

from accounts import views as account_views
from config.health import healthz
from config.jobs import run_job
from demo import views as demo_views

admin.site.site_header = "WG Manager admin"
admin.site.site_title = "WG Manager admin"
admin.site.index_title = "WG Manager"

urlpatterns = [
    path("", RedirectView.as_view(pattern_name="wgs:list", permanent=False)),
    path("admin/", admin.site.urls),
    path("healthz", healthz, name="healthz"),
    path("internal/jobs/<slug:name>/", run_job, name="run-job"),
    path("privacy/", account_views.privacy, name="privacy"),
    path("demo/start/", demo_views.start, name="demo-start"),
    path("accounts/signup/", account_views.signup, name="signup"),
    path("accounts/export/", account_views.export_data, name="account_export"),
    path("accounts/delete/", account_views.delete_account, name="account_delete"),
    path("accounts/", include("django.contrib.auth.urls")),
    path("i18n/setlang/", account_views.set_language, name="set_language"),
    path("wgs/", include("wgs.urls")),
    path("wgs/<int:pk>/expenses/", include("expenses.urls")),
    path("wgs/<int:pk>/putzplan/", include("chores.urls")),
    path("wgs/<int:pk>/shopping/", include("shopping.urls")),
    path("api/auth/token/", obtain_auth_token, name="api-token"),
    path("api/schema/", SpectacularAPIView.as_view(), name="api-schema"),
    path("api/docs/", SpectacularSwaggerView.as_view(url_name="api-schema"), name="api-docs"),
    path("api/", include("api.urls")),
]
