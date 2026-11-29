import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse

from expenses.balances import balance_map
from expenses.models import Expense
from shopping import services
from shopping.models import ShoppingItem

pytestmark = pytest.mark.django_db


@pytest.fixture
def flat(make_wg):
    wg, anna, (ben, cem) = make_wg(name="Altbau", members=2)
    return wg, anna, ben, cem


def add(wg, user, name, qty=""):
    return services.add_item(wg=wg, actor=user, name=name, quantity=qty)


# --- services -----------------------------------------------------------------


def test_add_tick_untick(flat):
    wg, anna, ben, _ = flat
    item = add(wg, anna, " Hafermilch ", "2 l")
    assert item.name == "Hafermilch" and item.quantity == "2 l" and item.added_by == anna
    services.set_bought(item=item, actor=ben, bought=True)
    item.refresh_from_db()
    assert item.is_bought and item.bought_by == ben
    services.set_bought(item=item, actor=ben, bought=False)
    item.refresh_from_db()
    assert not item.is_bought and item.bought_by is None


def test_empty_name_rejected(flat):
    wg, anna, *_ = flat
    with pytest.raises(ValidationError):
        add(wg, anna, "   ")


def test_outsider_cannot_add(flat, make_user):
    wg, *_ = flat
    with pytest.raises(PermissionDenied):
        add(wg, make_user(), "Brot")


def test_checkout_creates_equal_expense(flat):
    wg, anna, ben, cem = flat
    items = [add(wg, anna, n) for n in ("Milch", "Eier", "Brot")]
    for i in items[:2]:
        services.set_bought(item=i, actor=ben, bought=True)
    expense = services.checkout(
        wg=wg, actor=ben, item_ids=[i.pk for i in items[:2]], amount_cents=1000
    )
    assert expense.payer == ben
    assert expense.description == "Shopping: Milch, Eier"
    assert dict(expense.shares.values_list("user_id", "amount_cents")) == {
        anna.pk: 333, ben.pk: 334, cem.pk: 333
    }
    assert set(expense.shopping_items.values_list("name", flat=True)) == {"Milch", "Eier"}
    assert balance_map(wg)[ben.pk] == 666


def test_checkout_rejects_unbought_or_billed(flat):
    wg, anna, *_ = flat
    milk, eggs = add(wg, anna, "Milch"), add(wg, anna, "Eier")
    services.set_bought(item=milk, actor=anna, bought=True)
    with pytest.raises(ValidationError):
        services.checkout(wg=wg, actor=anna, item_ids=[milk.pk, eggs.pk], amount_cents=500)
    services.checkout(wg=wg, actor=anna, item_ids=[milk.pk], amount_cents=500)
    with pytest.raises(ValidationError):
        services.checkout(wg=wg, actor=anna, item_ids=[milk.pk], amount_cents=500)
    assert Expense.objects.count() == 1


def test_checkout_rejects_other_wgs_items(flat, make_wg):
    wg, anna, *_ = flat
    other, olga, _ = make_wg(name="Other")
    foreign = add(other, olga, "Secret")
    services.set_bought(item=foreign, actor=olga, bought=True)
    with pytest.raises(ValidationError):
        services.checkout(wg=wg, actor=anna, item_ids=[foreign.pk], amount_cents=100)
    foreign.refresh_from_db()
    assert foreign.expense is None


def test_billed_items_are_locked(flat):
    wg, anna, *_ = flat
    milk = add(wg, anna, "Milch")
    services.set_bought(item=milk, actor=anna, bought=True)
    services.checkout(wg=wg, actor=anna, item_ids=[milk.pk], amount_cents=100)
    milk.refresh_from_db()
    with pytest.raises(ValidationError):
        services.set_bought(item=milk, actor=anna, bought=False)
    with pytest.raises(ValidationError):
        services.delete_item(item=milk, actor=anna)


def test_long_trip_description_is_cut(flat):
    wg, anna, *_ = flat
    items = [add(wg, anna, f"Sehr langer Artikelname Nummer {n}") for n in range(12)]
    assert len(services.trip_description(items)) == 200


# --- views --------------------------------------------------------------------


def test_list_add_tick_checkout_flow(client, flat):
    wg, anna, ben, cem = flat
    client.force_login(anna)
    client.post(
        reverse("shopping:add", args=[wg.pk]), {"name": "Klopapier", "quantity": "8 Rollen"}
    )
    item = ShoppingItem.objects.get()
    page = client.get(reverse("shopping:list", args=[wg.pk])).content.decode()
    assert "Klopapier" in page and "8 Rollen" in page

    client.post(reverse("shopping:toggle", args=[wg.pk, item.pk]))
    page = client.get(reverse("shopping:list", args=[wg.pk])).content.decode()
    assert "In the basket" in page

    resp = client.post(
        reverse("shopping:checkout", args=[wg.pk]), {"items": [str(item.pk)], "amount": "4,95"}
    )
    expense = Expense.objects.get()
    assert resp.url == expense.get_absolute_url()
    assert expense.amount_cents == 495
    page = client.get(reverse("shopping:list", args=[wg.pk])).content.decode()
    assert "Already billed" in page


def test_add_empty_shows_error(client, flat):
    wg, anna, *_ = flat
    client.force_login(anna)
    resp = client.post(reverse("shopping:add", args=[wg.pk]), {"name": ""}, follow=True)
    assert "Write what to buy" in resp.content.decode()


def test_checkout_bad_amount(client, flat):
    wg, anna, *_ = flat
    item = add(wg, anna, "Milch")
    services.set_bought(item=item, actor=anna, bought=True)
    client.force_login(anna)
    resp = client.post(
        reverse("shopping:checkout", args=[wg.pk]),
        {"items": [str(item.pk)], "amount": "lots"},
        follow=True,
    )
    assert "Enter an amount" in resp.content.decode()
    assert not Expense.objects.exists()


def test_checkout_nothing_selected(client, flat):
    wg, anna, *_ = flat
    client.force_login(anna)
    resp = client.post(reverse("shopping:checkout", args=[wg.pk]), {"amount": "5"}, follow=True)
    assert "Choose bought items" in resp.content.decode()


def test_toggle_billed_shows_error(client, flat):
    wg, anna, *_ = flat
    item = add(wg, anna, "Milch")
    services.set_bought(item=item, actor=anna, bought=True)
    services.checkout(wg=wg, actor=anna, item_ids=[item.pk], amount_cents=100)
    client.force_login(anna)
    resp = client.post(reverse("shopping:toggle", args=[wg.pk, item.pk]), follow=True)
    assert "already part of an expense" in resp.content.decode()
    resp = client.post(reverse("shopping:delete", args=[wg.pk, item.pk]), follow=True)
    assert ShoppingItem.objects.filter(pk=item.pk).exists()


def test_delete_item(client, flat):
    wg, anna, *_ = flat
    item = add(wg, anna, "Milch")
    client.force_login(anna)
    client.post(reverse("shopping:delete", args=[wg.pk, item.pk]))
    assert not ShoppingItem.objects.exists()


def test_outsider_404(client, flat, make_user):
    wg, *_ = flat
    client.force_login(make_user())
    assert client.get(reverse("shopping:list", args=[wg.pk])).status_code == 404
    assert client.post(reverse("shopping:add", args=[wg.pk]), {"name": "x"}).status_code == 404
    assert not ShoppingItem.objects.exists()


@pytest.mark.parametrize("name", ["toggle", "delete"])
def test_other_wgs_item_via_own_url_is_404(client, flat, make_wg, name):
    wg, anna, *_ = flat
    item = add(wg, anna, "Milch")
    other, olga, _ = make_wg(name="Other")
    client.force_login(olga)
    assert client.post(reverse(f"shopping:{name}", args=[other.pk, item.pk])).status_code == 404
    item.refresh_from_db()
    assert not item.is_bought


def test_list_isolated(client, flat, make_wg):
    wg, anna, *_ = flat
    other, olga, _ = make_wg(name="Other")
    add(other, olga, "Geheimes Zeug")
    client.force_login(anna)
    page = client.get(reverse("shopping:list", args=[wg.pk])).content.decode()
    assert "Geheimes Zeug" not in page
