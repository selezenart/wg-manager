"""Serializers only check shape and convert. Business rules stay in the services."""

from django.contrib.auth import get_user_model
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from expenses import splits
from expenses.balances import balance_map
from expenses.models import Expense, Settlement
from shopping.models import ShoppingItem
from wgs.models import WG, Membership

User = get_user_model()


class MemberSerializer(serializers.ModelSerializer):
    id = serializers.IntegerField(source="user_id")
    name = serializers.CharField(source="user.name")

    class Meta:
        model = Membership
        fields = ["id", "name", "role", "joined_at"]


class WGSerializer(serializers.ModelSerializer):
    class Meta:
        model = WG
        fields = ["id", "name", "created_at"]


class WGDetailSerializer(WGSerializer):
    members = serializers.SerializerMethodField()
    my_role = serializers.SerializerMethodField()

    class Meta(WGSerializer.Meta):
        fields = [*WGSerializer.Meta.fields, "members", "my_role"]

    @extend_schema_field(MemberSerializer(many=True))
    def get_members(self, wg):
        memberships = wg.memberships.active().select_related("user").order_by("joined_at", "pk")
        return MemberSerializer(memberships, many=True).data

    def get_my_role(self, wg) -> str:
        user = self.context["request"].user
        return wg.memberships.active().get(user=user).role


NOT_A_MEMBER = "Choose a member of this WG."


class _WGUserField(serializers.PrimaryKeyRelatedField):
    """A user id that must belong to the URL's WG. Unknown ids, wrong types and
    users from other WGs all give the same error, so ids can't be enumerated."""

    default_error_messages = {"does_not_exist": NOT_A_MEMBER, "incorrect_type": NOT_A_MEMBER}

    def __init__(self, **kwargs):
        super().__init__(queryset=User.objects.all(), **kwargs)

    def extra_user_ids(self, wg):
        return set()

    def get_queryset(self):
        wg = getattr(self.context.get("view"), "wg", None)
        if wg is None:
            return User.objects.none()
        ids = set(wg.memberships.active().values_list("user_id", flat=True))
        return User.objects.filter(pk__in=ids | self.extra_user_ids(wg))


class ExpensePersonField(_WGUserField):
    """Active members, plus the people already on the expense being edited."""

    def extra_user_ids(self, wg):
        expense = getattr(self.parent, "instance", None)
        if expense is None:
            return set()
        return {expense.payer_id, *expense.shares.values_list("user_id", flat=True)}


class SettlementPersonField(_WGUserField):
    """Active members, plus former members who still have a balance."""

    def extra_user_ids(self, wg):
        return {uid for uid, cents in balance_map(wg).items() if cents}


class ShareSerializer(serializers.Serializer):
    user = serializers.IntegerField(source="user_id")
    amount_cents = serializers.IntegerField()
    weight = serializers.IntegerField(allow_null=True)


@extend_schema_field(OpenApiTypes.OBJECT)
class SplitField(serializers.Field):
    """equal: [user_id, ...]; shares: {user_id: weight}; exact: {user_id: cents}."""

    def to_representation(self, expense):
        shares = list(expense.shares.all())
        if expense.split_type == splits.EQUAL:
            return [s.user_id for s in shares]
        key = "weight" if expense.split_type == splits.SHARES else "amount_cents"
        return {str(s.user_id): getattr(s, key) for s in shares}

    def to_internal_value(self, data):
        return {"split": data}


def _int(value):
    if isinstance(value, bool) or not isinstance(value, int):
        raise serializers.ValidationError({"split": "Use whole numbers."})
    return value


def _int_key(key):
    try:
        return int(key)
    except (TypeError, ValueError):
        raise serializers.ValidationError({"split": "Keys must be user ids."}) from None


class ExpenseSerializer(serializers.Serializer):
    id = serializers.IntegerField(read_only=True)
    description = serializers.CharField(max_length=200)
    amount_cents = serializers.IntegerField(min_value=1)
    date = serializers.DateField(required=False)
    payer = ExpensePersonField()
    split_type = serializers.ChoiceField(choices=Expense.SplitType.choices)
    split = SplitField(source="*", required=False)
    shares = ShareSerializer(many=True, read_only=True)
    created_by = serializers.IntegerField(source="created_by_id", read_only=True, allow_null=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)

    def validate(self, attrs):
        if "split" not in attrs:
            if not self.partial:
                raise serializers.ValidationError({"split": "This field is required."})
            new_type = attrs.get("split_type")
            if new_type and new_type != self.instance.split_type:
                raise serializers.ValidationError(
                    {"split": "split is required when split_type changes."}
                )
            return attrs
        split = attrs["split"]
        split_type = attrs.get("split_type") or self.instance.split_type
        if split_type == splits.EQUAL:
            if not isinstance(split, list):
                raise serializers.ValidationError({"split": "Equal splits take a list of ids."})
            attrs["split"] = [_int(uid) for uid in split]
        else:
            if not isinstance(split, dict):
                raise serializers.ValidationError({"split": "Use an object {user_id: number}."})
            attrs["split"] = {_int_key(k): _int(v) for k, v in split.items()}
        return attrs


class SettlementSerializer(serializers.ModelSerializer):
    from_user = SettlementPersonField()
    to_user = SettlementPersonField()
    amount_cents = serializers.IntegerField()
    created_by = serializers.IntegerField(source="created_by_id", read_only=True, allow_null=True)

    class Meta:
        model = Settlement
        fields = ["id", "from_user", "to_user", "amount_cents", "paid_at", "created_by"]
        read_only_fields = ["id", "paid_at"]


class BalanceSerializer(serializers.Serializer):
    user = serializers.IntegerField(source="user.pk")
    name = serializers.CharField(source="user.name")
    cents = serializers.IntegerField()
    is_member = serializers.BooleanField()


class TransferSerializer(serializers.Serializer):
    from_user = serializers.IntegerField(source="from_user.pk")
    to_user = serializers.IntegerField(source="to_user.pk")
    cents = serializers.IntegerField()


class AssignmentSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    chore = serializers.IntegerField(source="chore_id")
    chore_name = serializers.CharField(source="chore.name")
    assignee = serializers.IntegerField(source="assignee_id")
    status = serializers.CharField()
    swapped_from = serializers.IntegerField(source="swapped_from_id", allow_null=True)
    done_by = serializers.IntegerField(source="done_by_id", allow_null=True)


class PutzplanSerializer(serializers.Serializer):
    week = serializers.DateField()
    assignments = AssignmentSerializer(many=True)


class ShoppingItemSerializer(serializers.ModelSerializer):
    added_by = serializers.IntegerField(source="added_by_id", read_only=True, allow_null=True)
    bought_by = serializers.IntegerField(source="bought_by_id", read_only=True, allow_null=True)
    expense = serializers.IntegerField(source="expense_id", read_only=True, allow_null=True)
    is_bought = serializers.BooleanField(read_only=True)
    name = serializers.CharField(max_length=100)
    quantity = serializers.CharField(max_length=40, required=False, allow_blank=True)

    class Meta:
        model = ShoppingItem
        fields = [
            "id",
            "name",
            "quantity",
            "added_by",
            "added_at",
            "bought_by",
            "bought_at",
            "is_bought",
            "expense",
        ]
        read_only_fields = ["id", "added_at", "bought_at"]


class CheckoutSerializer(serializers.Serializer):
    item_ids = serializers.ListField(child=serializers.IntegerField(), allow_empty=False)
    amount_cents = serializers.IntegerField(min_value=1)
