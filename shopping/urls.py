from django.urls import path

from . import views

app_name = "shopping"

# Mounted under wgs/<int:pk>/shopping/
urlpatterns = [
    path("", views.shopping_list, name="list"),
    path("add/", views.item_add, name="add"),
    path("checkout/", views.checkout, name="checkout"),
    path("<int:item_id>/toggle/", views.item_toggle, name="toggle"),
    path("<int:item_id>/delete/", views.item_delete, name="delete"),
]
