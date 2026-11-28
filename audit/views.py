from django.db.models import Count, Max, Q
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from core.permissions import member_workspace_ids
from core.utils import parse_csv

from .models import AuditLog
from .serializers import AuditLogSerializer


class AuditLogViewSet(viewsets.ReadOnlyModelViewSet):
    """
    GET /api/audit-logs/           filters: ?action=created,updated ?model_name=Document
                                            ?object_id= ?workspace= ?actor=
                                            ?since=YYYY-MM-DD ?until=YYYY-MM-DD
    GET /api/audit-logs/summary/   counts grouped by action, model and actor
    GET /api/audit-logs/{id}/      single entry
    Logs are visible for workspaces you belong to, plus anything you did yourself.
    """

    serializer_class = AuditLogSerializer

    def get_queryset(self):
        user = self.request.user
        qs = AuditLog.objects.filter(
            Q(workspace_id__in=member_workspace_ids(user)) | Q(actor=user)
        ).select_related("actor", "workspace")

        p = self.request.query_params
        if p.get("action"):
            qs = qs.filter(action__in=parse_csv(p["action"]))
        if p.get("model_name"):
            qs = qs.filter(model_name__iexact=p["model_name"])
        if p.get("object_id"):
            qs = qs.filter(object_id=p["object_id"])
        if p.get("workspace"):
            qs = qs.filter(workspace_id=p["workspace"])
        if p.get("actor"):
            qs = qs.filter(actor__username__iexact=p["actor"])
        if p.get("since"):
            qs = qs.filter(timestamp__date__gte=p["since"])
        if p.get("until"):
            qs = qs.filter(timestamp__date__lte=p["until"])
        return qs.order_by("-timestamp")

    @action(detail=False, methods=["get"])
    def summary(self, request):
        qs = self.get_queryset().order_by()  # clear ordering before GROUP BY

        overall = qs.aggregate(total=Count("id"), last_activity=Max("timestamp"))
        by_action = qs.values("action").annotate(count=Count("id")).order_by("-count")
        by_model = qs.values("model_name").annotate(count=Count("id")).order_by("-count")
        by_actor = (
            qs.values("actor__id", "actor__username")
            .annotate(count=Count("id"))
            .order_by("-count")[:10]
        )
        return Response({
            "total": overall["total"],
            "last_activity": overall["last_activity"],
            "by_action": list(by_action),
            "by_model": list(by_model),
            "top_actors": [
                {"id": r["actor__id"], "username": r["actor__username"], "count": r["count"]}
                for r in by_actor
            ],
        })
