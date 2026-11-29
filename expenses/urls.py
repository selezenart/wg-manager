from django.urls import path

from . import views

app_name = "expenses"

# Mounted under wgs/<int:pk>/expenses/ so every view gets the WG id as `pk`.
urlpatterns = [
    path("", views.expense_list, name="list"),
    path("new/", views.expense_create, name="create"),
    path("<int:expense_id>/", views.expense_detail, name="detail"),
    path("<int:expense_id>/edit/", views.expense_edit, name="edit"),
    path("<int:expense_id>/delete/", views.expense_delete, name="delete"),
    path("<int:expense_id>/receipt/", views.receipt, name="receipt"),
]

urlpatterns += [
    path("settle/", views.settle_up, name="settle"),
    path("settle/record/", views.settlement_create, name="settlement_create"),
    path("settle/<int:settlement_id>/undo/", views.settlement_undo, name="settlement_undo"),
    path("monthly/", views.recurring_list, name="recurring"),
    path("monthly/new/", views.recurring_create, name="recurring_create"),
    path("monthly/<int:recurring_id>/", views.recurring_edit, name="recurring_edit"),
    path("monthly/<int:recurring_id>/toggle/", views.recurring_toggle, name="recurring_toggle"),
]
