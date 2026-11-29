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
