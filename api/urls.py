"""REST API routes, mounted at /api/ by config/urls.py.

Contract (week 5): all endpoints live under /api/wgs/... and are built in this app.
"""

from django.urls import path
from rest_framework.routers import SimpleRouter

from . import views

app_name = "api"

router = SimpleRouter()
router.register("wgs", views.WGViewSet, basename="wg")
router.register(r"wgs/(?P<wg_pk>\d+)/expenses", views.ExpenseViewSet, basename="expense")
router.register(r"wgs/(?P<wg_pk>\d+)/settlements", views.SettlementViewSet, basename="settlement")
router.register(r"wgs/(?P<wg_pk>\d+)/shopping", views.ShoppingViewSet, basename="shopping")

urlpatterns = [
    path("wgs/<int:wg_pk>/balances/", views.BalanceView.as_view(), name="balances"),
    path("wgs/<int:wg_pk>/settle-up/", views.SettleUpView.as_view(), name="settle-up"),
    path("wgs/<int:wg_pk>/putzplan/", views.PutzplanView.as_view(), name="putzplan"),
    path("wgs/<int:wg_pk>/tasks/<int:pk>/done/", views.TaskDoneView.as_view(), name="task-done"),
    path("wgs/<int:wg_pk>/tasks/<int:pk>/take/", views.TaskTakeView.as_view(), name="task-take"),
    path("wgs/<int:wg_pk>/tasks/<int:pk>/skip/", views.TaskSkipView.as_view(), name="task-skip"),
    path(
        "wgs/<int:wg_pk>/tasks/<int:pk>/reopen/",
        views.TaskReopenView.as_view(),
        name="task-reopen",
    ),
    *router.urls,
]
