"""Web tests for expenses, with the same rule as WGs: outsiders get 404 for
everything, including receipts."""

from datetime import date

import pytest
from django.urls import reverse

from expenses import services
from expenses.models import Expense
from expenses.splits import EQUAL

pytestmark = pytest.mark.django_db


def post_data(members, **overrides):
    data = {
        "description": "Rewe",
        "amount": "30,00",
        "date": "2026-11-20",
        "payer": members[0].pk,
        "split_type": "equal",
    }
    for u in members:
        data[f"in_{u.pk}"] = "on"
        data[f"weight_{u.pk}"] = "1"
        data[f"exact_{u.pk}"] = ""
    data.update(overrides)
    return data


@pytest.fixture
def expense(flat):
    wg, anna, ben, cem = flat
    return services.create_expense(
        wg=wg, actor=anna, payer=anna, description="Internet", amount_cents=3999,
        date=date(2026, 11, 1), split_type=EQUAL, split=[anna.pk, ben.pk, cem.pk],
    )


@pytest.fixture
def other_expense(make_wg):
    wg, olga, _ = make_wg(name="Other WG")
    return services.create_expense(
        wg=wg, actor=olga, payer=olga, description="Secret", amount_cents=100,
        date=date(2026, 11, 1), split_type=EQUAL, split=[olga.pk],
    )


# --- isolation ----------------------------------------------------------------


@pytest.mark.parametrize("name", ["list", "create"])
def test_outsider_gets_404_on_wg_pages(client, flat, make_user, name):
    wg = flat[0]
    client.force_login(make_user())
    assert client.get(reverse(f"expenses:{name}", args=[wg.pk])).status_code == 404


@pytest.mark.parametrize(
    "method,name", [("get", "detail"), ("get", "edit"), ("post", "edit"),
                    ("post", "delete"), ("get", "receipt")]
)
def test_outsider_gets_404_on_expense(client, expense, make_user, method, name):
    client.force_login(make_user())
    url = reverse(f"expenses:{name}", args=[expense.wg_id, expense.pk])
    assert getattr(client, method)(url).status_code == 404
    expense.refresh_from_db()
    assert not expense.is_deleted


@pytest.mark.parametrize(
    "method,name", [("get", "detail"), ("get", "edit"), ("post", "delete"), ("get", "receipt")]
)
def test_other_wgs_expense_via_own_wg_url_is_404(client, flat, other_expense, method, name):
    """Member of WG A puts WG B's expense id into a WG A URL."""
    wg, anna, _, _ = flat
    client.force_login(anna)
    url = reverse(f"expenses:{name}", args=[wg.pk, other_expense.pk])
    assert getattr(client, method)(url).status_code == 404
    other_expense.refresh_from_db()
    assert not other_expense.is_deleted


def test_list_never_shows_other_wgs_expenses(client, flat, expense, other_expense):
    client.force_login(flat[1])
    resp = client.get(reverse("expenses:list", args=[flat[0].pk]))
    assert b"Internet" in resp.content
    assert b"Secret" not in resp.content


def test_payer_from_other_wg_rejected(client, flat, other_expense):
    wg, anna, ben, cem = flat
    client.force_login(anna)
    resp = client.post(
        reverse("expenses:create", args=[wg.pk]),
        post_data([anna, ben, cem], payer=other_expense.payer_id),
    )
    assert resp.status_code == 200
    assert not Expense.objects.filter(wg=wg).exists()


def test_injected_share_for_outsider_is_ignored(client, flat, other_expense):
    wg, anna, ben, cem = flat
    client.force_login(anna)
    data = post_data([anna, ben, cem], **{f"in_{other_expense.payer_id}": "on"})
    client.post(reverse("expenses:create", args=[wg.pk]), data)
    e = Expense.objects.get(wg=wg)
    assert other_expense.payer_id not in set(e.shares.values_list("user_id", flat=True))


def test_anonymous_redirected(client, flat):
    resp = client.get(reverse("expenses:list", args=[flat[0].pk]))
    assert resp.status_code == 302 and reverse("login") in resp.url


# --- creating -----------------------------------------------------------------


def test_add_form_defaults(client, flat):
    wg, anna, _, _ = flat
    client.force_login(anna)
    resp = client.get(reverse("expenses:create", args=[wg.pk]))
    assert resp.status_code == 200
    form = resp.context["form"]
    assert form.initial["payer"] == anna.pk
    assert form.initial["split_type"] == "equal"


def test_create_equal(client, flat):
    wg, anna, ben, cem = flat
    client.force_login(ben)
    resp = client.post(
        reverse("expenses:create", args=[wg.pk]),
        post_data([anna, ben, cem], amount="10,00", payer=ben.pk),
    )
    assert resp.status_code == 302 and resp.url == reverse("expenses:list", args=[wg.pk])
    e = Expense.objects.get(wg=wg)
    assert e.created_by == ben
    assert dict(e.shares.values_list("user_id", "amount_cents")) == {
        anna.pk: 333, ben.pk: 334, cem.pk: 333
    }


def test_create_equal_only_ticked_people(client, flat):
    wg, anna, ben, cem = flat
    client.force_login(anna)
    data = post_data([anna, ben, cem])
    del data[f"in_{cem.pk}"]
    client.post(reverse("expenses:create", args=[wg.pk]), data)
    e = Expense.objects.get(wg=wg)
    assert set(e.shares.values_list("user_id", flat=True)) == {anna.pk, ben.pk}


def test_create_by_shares(client, flat):
    wg, anna, ben, cem = flat
    client.force_login(anna)
    data = post_data(
        [anna, ben, cem], amount="90", split_type="shares",
        **{f"weight_{anna.pk}": "2", f"weight_{ben.pk}": "1", f"weight_{cem.pk}": "0"},
    )
    client.post(reverse("expenses:create", args=[wg.pk]), data)
    e = Expense.objects.get(wg=wg)
    assert dict(e.shares.values_list("user_id", "amount_cents")) == {anna.pk: 6000, ben.pk: 3000}


def test_create_exact(client, flat):
    wg, anna, ben, cem = flat
    client.force_login(anna)
    data = post_data(
        [anna, ben, cem], amount="25,00", split_type="exact",
        **{f"exact_{anna.pk}": "20", f"exact_{ben.pk}": "5,00"},
    )
    client.post(reverse("expenses:create", args=[wg.pk]), data)
    e = Expense.objects.get(wg=wg)
    assert dict(e.shares.values_list("user_id", "amount_cents")) == {anna.pk: 2000, ben.pk: 500}


def test_exact_mismatch_shows_error(client, flat):
    wg, anna, ben, cem = flat
    client.force_login(anna)
    data = post_data(
        [anna, ben, cem], amount="25,00", split_type="exact",
        **{f"exact_{anna.pk}": "20", f"exact_{ben.pk}": "4,99"},
    )
    resp = client.post(reverse("expenses:create", args=[wg.pk]), data)
    assert resp.status_code == 200
    assert "split_type" in resp.context["form"].errors
    assert not Expense.objects.exists()


def test_bad_exact_amount_shows_field_error(client, flat):
    wg, anna, ben, cem = flat
    client.force_login(anna)
    data = post_data([anna, ben, cem], split_type="exact", **{f"exact_{anna.pk}": "lots"})
    resp = client.post(reverse("expenses:create", args=[wg.pk]), data)
    assert f"exact_{anna.pk}" in resp.context["form"].errors


def test_nobody_ticked_shows_error(client, flat):
    wg, anna, ben, cem = flat
    client.force_login(anna)
    data = post_data([anna, ben, cem])
    for u in (anna, ben, cem):
        del data[f"in_{u.pk}"]
    resp = client.post(reverse("expenses:create", args=[wg.pk]), data)
    assert resp.status_code == 200 and not Expense.objects.exists()


@pytest.mark.parametrize("amount", ["", "0", "-3", "abc", "1,999"])
def test_bad_amount_rejected(client, flat, amount):
    wg, anna, ben, cem = flat
    client.force_login(anna)
    resp = client.post(
        reverse("expenses:create", args=[wg.pk]), post_data([anna, ben, cem], amount=amount)
    )
    assert "amount" in resp.context["form"].errors


def test_save_and_add_another(client, flat):
    wg, anna, ben, cem = flat
    client.force_login(anna)
    resp = client.post(
        reverse("expenses:create", args=[wg.pk]), post_data([anna, ben, cem], add_another="1")
    )
    assert resp.url == reverse("expenses:create", args=[wg.pk])


# --- receipts -----------------------------------------------------------------


def test_receipt_upload_and_private_download(client, flat, make_user, receipt_file):
    wg, anna, ben, cem = flat
    client.force_login(anna)
    data = post_data([anna, ben, cem], receipt=receipt_file())
    client.post(reverse("expenses:create", args=[wg.pk]), data)
    e = Expense.objects.get(wg=wg)
    assert e.receipt.name.startswith(f"receipts/{wg.pk}/")
    assert "bon" not in e.receipt.name  # original file name is not kept

    client.force_login(ben)
    resp = client.get(reverse("expenses:receipt", args=[wg.pk, e.pk]))
    assert resp.status_code == 200
    assert resp["Content-Type"] == "image/png"
    assert b"".join(resp.streaming_content).startswith(b"\x89PNG")

    client.force_login(make_user())
    assert client.get(reverse("expenses:receipt", args=[wg.pk, e.pk])).status_code == 404


def test_receipt_wrong_type_rejected(client, flat, receipt_file):
    wg, anna, ben, cem = flat
    client.force_login(anna)
    data = post_data([anna, ben, cem], receipt=receipt_file(name="x.svg"))
    resp = client.post(reverse("expenses:create", args=[wg.pk]), data)
    assert "receipt" in resp.context["form"].errors


def test_receipt_too_big_rejected(client, flat, receipt_file):
    wg, anna, ben, cem = flat
    client.force_login(anna)
    data = post_data([anna, ben, cem], receipt=receipt_file(size=4 * 1024 * 1024 + 1))
    resp = client.post(reverse("expenses:create", args=[wg.pk]), data)
    assert "receipt" in resp.context["form"].errors


def test_no_receipt_is_404(client, flat, expense):
    client.force_login(flat[1])
    resp = client.get(reverse("expenses:receipt", args=[expense.wg_id, expense.pk]))
    assert resp.status_code == 404


def test_missing_receipt_file_is_404(client, flat, expense, receipt_file):
    expense.receipt = receipt_file()
    expense.save()
    expense.receipt.storage.delete(expense.receipt.name)
    client.force_login(flat[1])
    resp = client.get(reverse("expenses:receipt", args=[expense.wg_id, expense.pk]))
    assert resp.status_code == 404


def test_clear_receipt_on_edit(client, flat, expense, receipt_file):
    wg, anna, ben, cem = flat
    expense.receipt = receipt_file()
    expense.save()
    client.force_login(anna)
    data = post_data([anna, ben, cem], amount="39,99", clear_receipt="on")
    client.post(reverse("expenses:edit", args=[wg.pk, expense.pk]), data)
    expense.refresh_from_db()
    assert not expense.receipt


# --- edit, delete, history ----------------------------------------------------


def test_edit_form_prefilled(client, flat, expense):
    wg, anna, _, _ = flat
    client.force_login(anna)
    resp = client.get(reverse("expenses:edit", args=[wg.pk, expense.pk]))
    form = resp.context["form"]
    assert form.initial["amount"] == "39.99"
    assert form.initial["payer"] == anna.pk


def test_edit_shows_history_with_changes(client, flat, expense):
    wg, anna, ben, cem = flat
    client.force_login(ben)
    resp = client.post(
        reverse("expenses:edit", args=[wg.pk, expense.pk]),
        post_data([anna, ben, cem], description="Internet November", amount="45,00"),
    )
    assert resp.url == expense.get_absolute_url()
    page = client.get(expense.get_absolute_url()).content.decode()
    assert "Internet November" in page
    assert "Ben" in page and "edited" in page
    assert "39.99 €" in page and "45.00 €" in page


def test_delete_hides_from_list_but_keeps_detail(client, flat, expense):
    wg, anna, _, _ = flat
    client.force_login(anna)
    resp = client.post(reverse("expenses:delete", args=[wg.pk, expense.pk]))
    assert resp.status_code == 302
    listing = client.get(reverse("expenses:list", args=[wg.pk]))
    assert expense not in listing.context["expenses"]
    assert b"No expenses yet" in listing.content
    detail = client.get(expense.get_absolute_url())
    assert detail.status_code == 200 and b"Deleted by" in detail.content
    assert client.get(reverse("expenses:edit", args=[wg.pk, expense.pk])).status_code == 404


def test_delete_requires_post(client, flat, expense):
    client.force_login(flat[1])
    resp = client.get(reverse("expenses:delete", args=[expense.wg_id, expense.pk]))
    assert resp.status_code == 405


def test_list_shows_balances(client, flat, expense):
    wg, anna, ben, _ = flat
    client.force_login(ben)
    page = client.get(reverse("expenses:list", args=[wg.pk])).content.decode()
    # Anna paid 39,99 € for three: she gets back 26,66 €; Ben owes 13,33 €.
    assert "26.66 €" in page
    assert "You owe 13.33 €." in page
    assert "−13.33 €" in page  # Ben's row in the balance list


def test_german_formatting_follows_user_language(client, flat, expense):
    wg, anna, _, _ = flat
    anna.language = "de"
    anna.save()
    client.force_login(anna)
    # The user's saved language wins over the browser's Accept-Language.
    page = client.get(
        reverse("expenses:list", args=[wg.pk]), HTTP_ACCEPT_LANGUAGE="en"
    ).content.decode()
    assert "39,99 €" in page


def test_exact_mismatch_message_in_euros(client, flat):
    wg, anna, ben, cem = flat
    client.force_login(anna)
    data = post_data(
        [anna, ben, cem], amount="30,00", split_type="exact",
        **{f"exact_{anna.pk}": "20", f"exact_{ben.pk}": "9,99"},
    )
    resp = client.post(reverse("expenses:create", args=[wg.pk]), data)
    msg = resp.context["form"].errors["split_type"][0]
    assert msg == (
        "The amounts add up to 29.99 €, but the total is 30.00 €. 0.01 € is still missing."
    )


def test_exact_too_much_message(client, flat):
    wg, anna, ben, cem = flat
    client.force_login(anna)
    data = post_data(
        [anna, ben, cem], amount="30,00", split_type="exact",
        **{f"exact_{anna.pk}": "20", f"exact_{ben.pk}": "12"},
    )
    resp = client.post(reverse("expenses:create", args=[wg.pk]), data)
    assert "2.00 € too much" in resp.context["form"].errors["split_type"][0]


def test_detail_actions_render_side_by_side(client, flat, expense):
    """Regression: a <form> inside <p> made the browser split Edit and Delete."""
    client.force_login(flat[1])
    page = client.get(expense.get_absolute_url()).content.decode()
    assert '<div class="actions">' in page


def test_form_shrinks_big_photos_before_upload(client, flat):
    """Phone photos over the limit are scaled down in the browser; the page
    carries the limit and the message for files that still don't fit."""
    from expenses.models import RECEIPT_MAX_BYTES

    wg, anna, _, _ = flat
    client.force_login(anna)
    page = client.get(reverse("expenses:create", args=[wg.pk])).content.decode()
    assert f"var MAX = {RECEIPT_MAX_BYTES};" in page
    assert "Receipts can be at most 4 MB." in page
