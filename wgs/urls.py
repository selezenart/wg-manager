from django.urls import path

from . import views

app_name = "wgs"

urlpatterns = [
    path("", views.wg_list, name="list"),
    path("<int:pk>/", views.wg_detail, name="detail"),
    path("<int:pk>/invite/", views.invite_create, name="invite_create"),
    path("<int:pk>/leave/", views.leave, name="leave"),
    path(
        "<int:pk>/members/<int:membership_id>/remove/",
        views.remove_member,
        name="remove_member",
    ),
    path("join/<str:token>/", views.join, name="join"),
]
