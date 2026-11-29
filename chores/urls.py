from django.urls import path

from . import views

app_name = "chores"

# Mounted under wgs/<int:pk>/putzplan/
urlpatterns = [
    path("", views.plan, name="plan"),
    path("away/", views.away, name="away"),
    path("chores/", views.manage, name="manage"),
    path("chores/<int:chore_id>/toggle/", views.chore_toggle, name="chore_toggle"),
    path("tasks/<int:assignment_id>/done/", views.assignment_done, name="done"),
    path("tasks/<int:assignment_id>/take/", views.assignment_take, name="take"),
    path("tasks/<int:assignment_id>/skip/", views.assignment_skip, name="skip"),
    path("tasks/<int:assignment_id>/reopen/", views.assignment_reopen, name="reopen"),
]
