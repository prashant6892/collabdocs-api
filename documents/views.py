from django.db import transaction
from django.db.models import Count, Max, Prefetch, Q
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from audit.models import AuditLog
from audit.services import log_action
from core.exceptions import error_response
from core.permissions import member_workspace_ids, require_role
from core.utils import SimulatedFailure, parse_csv, parse_int

from . import services
from .models import Comment, Document, Tag
from .serializers import (
    CommentSerializer,
    DocumentSerializer,
    DocumentVersionSerializer,
    TagAttachSerializer,
    TagSerializer,
)


# =========================================================================== documents
class DocumentViewSet(viewsets.ModelViewSet):
    """
    POST /api/documents/                  create (+ version 1 + audit log, atomic)
    GET  /api/documents/                  list with filters (see get_queryset)
    GET  /api/documents/{id}/             retrieve
    PUT  /api/documents/{id}/             update (+ new version + audit log, atomic)
    GET  /api/documents/{id}/versions/    version history
    GET|POST /api/documents/{id}/tags/    list / add / replace / remove tags
    """

    serializer_class = DocumentSerializer
    http_method_names = ["get", "post", "put", "patch", "delete", "head", "options"]

    def get_queryset(self):
        user = self.request.user
        qs = (
            Document.objects.filter(workspace_id__in=member_workspace_ids(user))
            .select_related("workspace", "created_by", "last_edited_by")
            .prefetch_related("tags")
            .annotate(
                comment_count=Count("comments", distinct=True),
                latest_version=Max("versions__version_number"),
            )
        )
        if self.action != "list":
            return qs

        p = self.request.query_params
        # Q objects -> OR filtering: match the search term in title OR content.
        if p.get("search"):
            qs = qs.filter(Q(title__icontains=p["search"]) | Q(content__icontains=p["search"]))
        # ?mine=true -> documents I created OR last edited.
        if p.get("mine") == "true":
            qs = qs.filter(Q(created_by=user) | Q(last_edited_by=user))
        if p.get("status"):
            qs = qs.filter(status__in=parse_csv(p["status"]))
        if p.get("workspace"):
            qs = qs.filter(workspace_id=p["workspace"])
        if p.get("author"):
            qs = qs.filter(created_by__username__iexact=p["author"])
        if p.get("tag"):
            qs = qs.filter(tags__name__in=parse_csv(p["tag"].lower())).distinct()
        if p.get("created_after"):
            qs = qs.filter(created_at__date__gte=p["created_after"])
        if p.get("created_before"):
            qs = qs.filter(created_at__date__lte=p["created_before"])
        if p.get("updated_after"):
            qs = qs.filter(updated_at__date__gte=p["updated_after"])
        if p.get("min_comments"):
            qs = qs.filter(comment_count__gte=parse_int(p["min_comments"], "min_comments"))

        ordering = p.get("ordering", "-updated_at")
        allowed = {"title", "-title", "created_at", "-created_at", "updated_at", "-updated_at",
                   "comment_count", "-comment_count"}
        return qs.order_by(ordering if ordering in allowed else "-updated_at")

    def _respond(self, document, code=status.HTTP_200_OK):
        fresh = self.get_queryset().get(pk=document.pk)
        return Response(self.get_serializer(fresh).data, status=code)

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            document = services.create_document(
                user=request.user, validated_data=dict(serializer.validated_data), request=request
            )
        except SimulatedFailure as exc:
            return error_response(str(exc), status.HTTP_500_INTERNAL_SERVER_ERROR, rolled_back=True)
        return self._respond(document, status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        document = self.get_object()
        require_role(request.user, document.workspace, "editor")
        serializer = self.get_serializer(document, data=request.data,
                                         partial=kwargs.pop("partial", False))
        serializer.is_valid(raise_exception=True)
        try:
            document, _ = services.update_document(
                user=request.user, document_id=document.pk,
                validated_data=dict(serializer.validated_data), request=request,
            )
        except SimulatedFailure as exc:
            return error_response(str(exc), status.HTTP_500_INTERNAL_SERVER_ERROR, rolled_back=True)
        return self._respond(document)

    def destroy(self, request, *args, **kwargs):
        document = self.get_object()
        require_role(request.user, document.workspace, "admin")
        with transaction.atomic():
            log_action(actor=request.user, action=AuditLog.Action.DELETED, instance=document,
                       workspace=document.workspace, changes={"title": document.title})
            document.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=["get"])
    def versions(self, request, pk=None):
        document = self.get_object()
        versions = document.versions.select_related("edited_by")
        if request.query_params.get("from_version"):
            versions = versions.filter(version_number__gte=parse_int(request.query_params["from_version"], "from_version"))
        if request.query_params.get("to_version"):
            versions = versions.filter(version_number__lte=parse_int(request.query_params["to_version"], "to_version"))
        return Response({
            "document": {"id": document.id, "title": document.title},
            "count": versions.count(),
            "versions": DocumentVersionSerializer(versions, many=True).data,
        })

    @action(detail=True, methods=["get", "post"])
    def tags(self, request, pk=None):
        document = self.get_object()
        if request.method == "POST":
            require_role(request.user, document.workspace, "editor")
            serializer = TagAttachSerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            services.change_tags(document=document, names=serializer.validated_data["tags"],
                                 mode=serializer.validated_data["mode"])
        names = list(document.tags.order_by("name").values_list("name", flat=True))
        return Response({"document": document.id, "tags": names})


# =========================================================================== comments
class CommentViewSet(viewsets.ModelViewSet):
    """
    POST /api/comments/     add a comment or a reply (send "parent")
    GET  /api/comments/     filters: ?document= ?author= ?top_level=true ?threaded=true
                                     ?created_after= ?created_before= ?search=
    """

    serializer_class = CommentSerializer
    http_method_names = ["get", "post", "put", "patch", "delete", "head", "options"]

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        ctx["threaded"] = self.request.query_params.get("threaded") == "true"
        return ctx

    def get_queryset(self):
        replies = Prefetch("replies", queryset=Comment.objects.select_related("author")
                           .prefetch_related("replies"))
        qs = (
            Comment.objects.filter(document__workspace_id__in=member_workspace_ids(self.request.user))
            .select_related("author", "document", "document__workspace")
            .prefetch_related(replies)
        )
        if self.action != "list":
            return qs

        p = self.request.query_params
        if p.get("document"):
            qs = qs.filter(document_id=p["document"])
        if p.get("author"):
            qs = qs.filter(author__username__iexact=p["author"])
        if p.get("top_level") == "true" or p.get("threaded") == "true":
            qs = qs.filter(parent__isnull=True)
        if p.get("search"):
            qs = qs.filter(body__icontains=p["search"])
        if p.get("created_after"):
            qs = qs.filter(created_at__date__gte=p["created_after"])
        if p.get("created_before"):
            qs = qs.filter(created_at__date__lte=p["created_before"])
        return qs.order_by("created_at")

    def perform_create(self, serializer):
        with transaction.atomic():
            comment = serializer.save(author=self.request.user)
            log_action(actor=self.request.user, action=AuditLog.Action.CREATED, instance=comment,
                       workspace=comment.document.workspace,
                       changes={"document": str(comment.document_id),
                                "parent": str(comment.parent_id) if comment.parent_id else None})

    def perform_update(self, serializer):
        if serializer.instance.author_id != self.request.user.id:
            raise PermissionDenied("You can only edit your own comments.")
        with transaction.atomic():
            comment = serializer.save()
            log_action(actor=self.request.user, action=AuditLog.Action.UPDATED, instance=comment,
                       workspace=comment.document.workspace)

    def perform_destroy(self, instance):
        is_admin = instance.document.workspace.memberships.filter(
            user=self.request.user, role="admin").exists()
        if instance.author_id != self.request.user.id and not is_admin:
            raise PermissionDenied("Only the author or a workspace admin can delete this comment.")
        with transaction.atomic():
            log_action(actor=self.request.user, action=AuditLog.Action.DELETED, instance=instance,
                       workspace=instance.document.workspace)
            instance.delete()


# =========================================================================== tags
class TagViewSet(viewsets.ModelViewSet):
    """
    GET  /api/tags/   every tag with the number of (visible) documents using it
                      filters: ?search=  ?min_documents=  ?names=python,django
    POST /api/tags/   create a tag
    """

    serializer_class = TagSerializer
    http_method_names = ["get", "post", "delete", "head", "options"]

    def get_queryset(self):
        visible = member_workspace_ids(self.request.user)
        qs = Tag.objects.annotate(
            document_count=Count("documents", filter=Q(documents__workspace_id__in=visible),
                                 distinct=True)
        )
        p = self.request.query_params
        if p.get("search"):
            qs = qs.filter(name__icontains=p["search"])
        if p.get("names"):
            qs = qs.filter(name__in=parse_csv(p["names"].lower()))
        if p.get("min_documents"):
            qs = qs.filter(document_count__gte=parse_int(p["min_documents"], "min_documents"))
        return qs.order_by("-document_count", "name")

    def destroy(self, request, *args, **kwargs):
        tag = self.get_object()
        if tag.documents.exists():
            return error_response("This tag is still attached to documents.",
                                  status.HTTP_409_CONFLICT)
        tag.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
