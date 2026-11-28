from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.db.models import Count, OuterRef, Q, Subquery
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from audit.models import AuditLog
from audit.services import log_action
from core.exceptions import error_response
from core.permissions import member_workspace_ids, require_role
from core.utils import SimulatedFailure, maybe_simulate_failure
from documents.models import Comment, Document, DocumentVersion

from .models import Workspace, WorkspaceMember
from .serializers import AddMemberSerializer, WorkspaceMemberSerializer, WorkspaceSerializer

User = get_user_model()


class WorkspaceViewSet(viewsets.ModelViewSet):
    """
    POST   /api/workspaces/                create (owner becomes admin, atomically)
    GET    /api/workspaces/                list, filters: ?search= ?is_active= ?created_after= ?created_before=
    GET    /api/workspaces/{id}/           retrieve
    PUT    /api/workspaces/{id}/           update (admin)
    DELETE /api/workspaces/{id}/           soft-delete: is_active=False (owner)
    GET    /api/workspaces/{id}/members/   list members
    POST   /api/workspaces/{id}/members/   add member (admin) - 409 on duplicate
    GET    /api/workspaces/{id}/stats/     aggregated statistics
    """

    serializer_class = WorkspaceSerializer

    def get_queryset(self):
        user = self.request.user
        my_role = WorkspaceMember.objects.filter(workspace=OuterRef("pk"), user=user).values("role")[:1]

        qs = (
            Workspace.objects.filter(id__in=member_workspace_ids(user))
            .select_related("owner")
            .annotate(
                member_count=Count("memberships", distinct=True),
                document_count=Count("documents", distinct=True),
                my_role_value=Subquery(my_role),
            )
        )

        params = self.request.query_params
        if params.get("search"):
            qs = qs.filter(Q(name__icontains=params["search"]) | Q(description__icontains=params["search"]))
        if params.get("is_active") in ("true", "false"):
            qs = qs.filter(is_active=params["is_active"] == "true")
        if params.get("created_after"):
            qs = qs.filter(created_at__date__gte=params["created_after"])
        if params.get("created_before"):
            qs = qs.filter(created_at__date__lte=params["created_before"])
        return qs.order_by("-created_at")

    # ---- create: workspace + admin membership + audit log, all or nothing
    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            with transaction.atomic():
                workspace = serializer.save(owner=request.user)
                WorkspaceMember.objects.create(
                    workspace=workspace, user=request.user, role=WorkspaceMember.Role.ADMIN
                )
                log_action(actor=request.user, action=AuditLog.Action.CREATED,
                           instance=workspace, workspace=workspace,
                           changes={"name": workspace.name})
                maybe_simulate_failure(request)
        except SimulatedFailure as exc:
            return error_response(str(exc), status.HTTP_500_INTERNAL_SERVER_ERROR,
                                  rolled_back=True)

        workspace = self.get_queryset().get(pk=workspace.pk)  # re-read with annotations
        return Response(self.get_serializer(workspace).data, status=status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        workspace = self.get_object()
        require_role(request.user, workspace, "admin")
        partial = kwargs.pop("partial", False)
        serializer = self.get_serializer(workspace, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            serializer.save()
            log_action(actor=request.user, action=AuditLog.Action.UPDATED,
                       instance=workspace, workspace=workspace,
                       changes={k: str(v) for k, v in serializer.validated_data.items()})
        return Response(self.get_serializer(self.get_queryset().get(pk=workspace.pk)).data)

    def destroy(self, request, *args, **kwargs):
        workspace = self.get_object()
        if workspace.owner_id != request.user.id:
            return error_response("Only the workspace owner can delete it.", status.HTTP_403_FORBIDDEN)
        with transaction.atomic():
            workspace.is_active = False
            workspace.save(update_fields=["is_active", "updated_at"])
            log_action(actor=request.user, action=AuditLog.Action.DELETED,
                       instance=workspace, workspace=workspace)
        return Response(status=status.HTTP_204_NO_CONTENT)

    # ---- members
    @action(detail=True, methods=["get", "post"])
    def members(self, request, pk=None):
        workspace = self.get_object()

        if request.method == "GET":
            members = workspace.memberships.select_related("user").order_by("joined_at")
            role = request.query_params.get("role")
            if role:
                members = members.filter(role__in=role.split(","))
            return Response(WorkspaceMemberSerializer(members, many=True).data)

        require_role(request.user, workspace, "admin")
        if not workspace.is_active:
            return error_response("This workspace is inactive.", status.HTTP_400_BAD_REQUEST)

        serializer = AddMemberSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            user = serializer.get_user()
        except User.DoesNotExist:
            return error_response("No user matches the given identifier.", status.HTTP_404_NOT_FOUND)

        try:
            with transaction.atomic():
                member = WorkspaceMember.objects.create(
                    workspace=workspace, user=user, role=serializer.validated_data["role"]
                )
                log_action(actor=request.user, action=AuditLog.Action.MEMBER_ADDED,
                           instance=member, workspace=workspace,
                           changes={"user": user.username, "role": member.role})
        except IntegrityError:
            # The UniqueConstraint(workspace, user) fired: they are already a member.
            return error_response(
                f"'{user.username}' is already a member of this workspace.",
                status.HTTP_409_CONFLICT,
            )

        member = WorkspaceMember.objects.select_related("user").get(pk=member.pk)
        return Response(WorkspaceMemberSerializer(member).data, status=status.HTTP_201_CREATED)

    # ---- stats (aggregate / annotate)
    @action(detail=True, methods=["get"])
    def stats(self, request, pk=None):
        workspace = self.get_object()

        documents = Document.objects.filter(workspace=workspace).aggregate(
            total=Count("id"),
            draft=Count("id", filter=Q(status=Document.Status.DRAFT)),
            published=Count("id", filter=Q(status=Document.Status.PUBLISHED)),
            archived=Count("id", filter=Q(status=Document.Status.ARCHIVED)),
        )
        members = workspace.memberships.aggregate(
            total=Count("id"),
            admins=Count("id", filter=Q(role=WorkspaceMember.Role.ADMIN)),
            editors=Count("id", filter=Q(role=WorkspaceMember.Role.EDITOR)),
            viewers=Count("id", filter=Q(role=WorkspaceMember.Role.VIEWER)),
        )
        totals = {
            "comments": Comment.objects.filter(document__workspace=workspace).count(),
            "versions": DocumentVersion.objects.filter(document__workspace=workspace).count(),
        }
        top_contributors = (
            User.objects.filter(documents__workspace=workspace)
            .annotate(document_count=Count("documents", filter=Q(documents__workspace=workspace)))
            .order_by("-document_count", "username")
            .values("id", "username", "document_count")[:5]
        )
        most_discussed = (
            Document.objects.filter(workspace=workspace)
            .annotate(comment_count=Count("comments"))
            .filter(comment_count__gte=1)
            .order_by("-comment_count")
            .values("id", "title", "comment_count")[:5]
        )

        return Response({
            "workspace": {"id": workspace.id, "name": workspace.name},
            "documents": documents,
            "members": members,
            "totals": totals,
            "top_contributors": list(top_contributors),
            "most_discussed_documents": list(most_discussed),
        })
