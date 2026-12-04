"""REST API views. Thin: they look objects up inside the URL's WG and call the services."""

from datetime import date, timedelta

from django.core.exceptions import PermissionDenied, ValidationError
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import exceptions, mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.generics import get_object_or_404
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from chores import services as chore_services
from chores.models import ChoreAssignment, week_start
from expenses import services as expense_services
from expenses.balances import wg_balances
from expenses.models import Expense, Settlement
from shopping import services as shopping_services
from shopping.models import ShoppingItem
from wgs.models import WG

from . import serializers
from .permissions import IsActiveWGMember

WG_PARAM = OpenApiParameter("wg_pk", int, OpenApiParameter.PATH, description="WG id")


class ServiceErrorsMixin:
    """Map the services' Django exceptions to API answers: 403 and 400."""

    def handle_exception(self, exc):
        if isinstance(exc, PermissionDenied):
            exc = exceptions.PermissionDenied(detail=str(exc) or None)
        elif isinstance(exc, ValidationError):
            exc = exceptions.ValidationError({"detail": exc.messages})
        return super().handle_exception(exc)


class WGScopedMixin(ServiceErrorsMixin):
    """Everything under /api/wgs/{wg_pk}/ needs an active membership (404 otherwise)."""

    permission_classes = [IsAuthenticated, IsActiveWGMember]
    wg = None
    membership = None

    def _fake(self):
        return getattr(self, "swagger_fake_view", False)


class WGViewSet(ServiceErrorsMixin, viewsets.ReadOnlyModelViewSet):
    """The WGs I am an active member of."""

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return WG.objects.none()
        return WG.objects.filter(
            memberships__user=self.request.user, memberships__left_at__isnull=True
        ).order_by("name", "pk")

    def get_serializer_class(self):
        if self.action == "retrieve":
            return serializers.WGDetailSerializer
        return serializers.WGSerializer


@extend_schema(parameters=[WG_PARAM])
class ExpenseViewSet(WGScopedMixin, viewsets.ModelViewSet):
    serializer_class = serializers.ExpenseSerializer

    def get_queryset(self):
        if self._fake():
            return Expense.objects.none()
        return (
            Expense.objects.live()
            .filter(wg=self.wg)
            .prefetch_related("shares")
            .order_by("-date", "-created_at", "-pk")
        )

    def perform_create(self, serializer):
        data = serializer.validated_data
        serializer.instance = expense_services.create_expense(
            wg=self.wg,
            actor=self.request.user,
            payer=data["payer"],
            description=data["description"],
            amount_cents=data["amount_cents"],
            date=data.get("date") or timezone.localdate(),
            split_type=data["split_type"],
            split=data["split"],
        )

    def perform_update(self, serializer):
        data = serializer.validated_data
        old = serializer.instance
        if "split" in data:
            split = data["split"]
        else:  # partial update without a new split: keep the stored one
            split = serializers.SplitField().to_representation(old)
            if isinstance(split, dict):
                split = {int(k): v for k, v in split.items()}
        serializer.instance = expense_services.update_expense(
            expense=old,
            actor=self.request.user,
            payer=data.get("payer", old.payer),
            description=data.get("description", old.description),
            amount_cents=data.get("amount_cents", old.amount_cents),
            date=data.get("date", old.date),
            split_type=data.get("split_type", old.split_type),
            split=split,
        )

    def perform_destroy(self, instance):
        expense_services.delete_expense(expense=instance, actor=self.request.user)


@extend_schema(parameters=[WG_PARAM], responses=serializers.BalanceSerializer(many=True))
class BalanceView(WGScopedMixin, APIView):
    def get(self, request, wg_pk):
        rows = wg_balances(self.wg)
        return Response(serializers.BalanceSerializer(rows, many=True).data)


@extend_schema(parameters=[WG_PARAM], responses=serializers.TransferSerializer(many=True))
class SettleUpView(WGScopedMixin, APIView):
    def get(self, request, wg_pk):
        transfers = expense_services.suggested_transfers(self.wg)
        return Response(serializers.TransferSerializer(transfers, many=True).data)


@extend_schema(parameters=[WG_PARAM])
class SettlementViewSet(
    WGScopedMixin,
    mixins.ListModelMixin,
    mixins.CreateModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    serializer_class = serializers.SettlementSerializer

    def get_queryset(self):
        if self._fake():
            return Settlement.objects.none()
        return Settlement.objects.live().filter(wg=self.wg)

    def perform_create(self, serializer):
        data = serializer.validated_data
        serializer.instance = expense_services.record_settlement(
            wg=self.wg,
            actor=self.request.user,
            from_user=data["from_user"],
            to_user=data["to_user"],
            amount_cents=data["amount_cents"],
        )

    def perform_destroy(self, instance):
        expense_services.undo_settlement(settlement=instance, actor=self.request.user)


@extend_schema(
    parameters=[
        WG_PARAM,
        OpenApiParameter("week", str, description="Any day in the week, YYYY-MM-DD"),
    ],
    responses=serializers.PutzplanSerializer,
)
class PutzplanView(WGScopedMixin, APIView):
    def get(self, request, wg_pk):
        week = week_start()
        raw = request.query_params.get("week")
        if raw:
            try:
                week = week_start(date.fromisoformat(raw))
            except ValueError:
                pass
        this_week = week_start()
        if this_week <= week <= this_week + timedelta(days=7):
            chore_services.ensure_week(self.wg, week)
        assignments = (
            ChoreAssignment.objects.filter(wg=self.wg, week=week)
            .select_related("chore")
            .order_by("chore__name")
        )
        return Response(
            serializers.PutzplanSerializer({"week": week, "assignments": assignments}).data
        )


class TaskActionView(WGScopedMixin, APIView):
    """POST /api/wgs/{wg_pk}/tasks/{id}/<action>/. Subclasses set `service`."""

    service = None

    @extend_schema(parameters=[WG_PARAM], request=None, responses=serializers.AssignmentSerializer)
    def post(self, request, wg_pk, pk):
        assignment = get_object_or_404(ChoreAssignment, pk=pk, wg=self.wg)
        if assignment.week < week_start():
            raise exceptions.ValidationError({"detail": ["Past weeks can't be changed."]})
        result = type(self).service(assignment=assignment, actor=request.user)
        return Response(serializers.AssignmentSerializer(result).data)


def _task_view(name, service):
    return type(name, (TaskActionView,), {"service": staticmethod(service)})


TaskDoneView = _task_view("TaskDoneView", chore_services.mark_done)
TaskTakeView = _task_view("TaskTakeView", chore_services.take_over)
TaskSkipView = _task_view("TaskSkipView", chore_services.skip)
TaskReopenView = _task_view("TaskReopenView", chore_services.reopen)


@extend_schema(parameters=[WG_PARAM])
class ShoppingViewSet(
    WGScopedMixin,
    mixins.ListModelMixin,
    mixins.CreateModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    serializer_class = serializers.ShoppingItemSerializer
    lookup_value_regex = r"\d+"

    def get_queryset(self):
        if self._fake():
            return ShoppingItem.objects.none()
        return ShoppingItem.objects.filter(wg=self.wg)

    def perform_create(self, serializer):
        data = serializer.validated_data
        serializer.instance = shopping_services.add_item(
            wg=self.wg,
            actor=self.request.user,
            name=data["name"],
            quantity=data.get("quantity", ""),
        )

    def perform_destroy(self, instance):
        shopping_services.delete_item(item=instance, actor=self.request.user)

    @extend_schema(request=None, responses=serializers.ShoppingItemSerializer)
    @action(detail=True, methods=["post"])
    def toggle(self, request, wg_pk, pk):
        item = self.get_object()
        item = shopping_services.set_bought(
            item=item, actor=request.user, bought=not item.is_bought
        )
        return Response(self.get_serializer(item).data)

    @extend_schema(request=serializers.CheckoutSerializer, responses=serializers.ExpenseSerializer)
    @action(detail=False, methods=["post"])
    def checkout(self, request, wg_pk):
        form = serializers.CheckoutSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        expense = shopping_services.checkout(
            wg=self.wg,
            actor=request.user,
            item_ids=form.validated_data["item_ids"],
            amount_cents=form.validated_data["amount_cents"],
        )
        return Response(serializers.ExpenseSerializer(expense).data, status=status.HTTP_201_CREATED)
