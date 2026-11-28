import re

from rest_framework import serializers

from accounts.serializers import UserBriefSerializer
from core.permissions import require_role
from workspaces.models import Workspace

from .models import Comment, Document, DocumentVersion, Tag

TAG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,49}$")


# --------------------------------------------------------------------------- documents
class DocumentSerializer(serializers.ModelSerializer):
    workspace = serializers.PrimaryKeyRelatedField(queryset=Workspace.objects.all())
    workspace_name = serializers.CharField(source="workspace.name", read_only=True)
    created_by = UserBriefSerializer(read_only=True)
    last_edited_by = UserBriefSerializer(read_only=True)
    # Annotated in the viewset queryset.
    comment_count = serializers.IntegerField(read_only=True, default=0)
    latest_version = serializers.IntegerField(read_only=True, default=1)
    tags = serializers.SerializerMethodField()
    # Optional on create: tag names to attach in the same transaction.
    tag_names = serializers.ListField(
        child=serializers.CharField(max_length=50), write_only=True, required=False
    )

    class Meta:
        model = Document
        fields = ["id", "workspace", "workspace_name", "title", "content", "status", "tags",
                  "tag_names", "created_by", "last_edited_by", "latest_version",
                  "comment_count", "created_at", "updated_at"]
        read_only_fields = ["id", "created_by", "last_edited_by", "created_at", "updated_at"]

    def get_tags(self, obj):
        # Uses the prefetch cache from the viewset, so no extra query per row.
        return sorted(tag.name for tag in obj.tags.all())

    # --- custom validation -------------------------------------------------
    def validate_title(self, value):
        value = value.strip()
        if len(value) < 3:
            raise serializers.ValidationError("Title must be at least 3 characters long.")
        return value

    def validate_tag_names(self, value):
        return TagAttachSerializer().validate_tags(value)

    def validate(self, attrs):
        request = self.context["request"]
        instance = self.instance

        if instance is None:
            workspace = attrs["workspace"]
            if not workspace.is_active:
                raise serializers.ValidationError({"workspace": "This workspace is inactive."})
            require_role(request.user, workspace, "editor")
        else:
            if "workspace" in attrs and attrs["workspace"].pk != instance.workspace_id:
                raise serializers.ValidationError(
                    {"workspace": "A document cannot be moved to another workspace."}
                )
            # Archived documents are read-only until restored to draft.
            if instance.status == Document.Status.ARCHIVED:
                editing_other_fields = any(
                    attrs.get(f, getattr(instance, f)) != getattr(instance, f)
                    for f in ("title", "content")
                )
                if attrs.get("status") != Document.Status.DRAFT or editing_other_fields:
                    raise serializers.ValidationError(
                        "Archived documents are read-only. Send only "
                        "{\"status\": \"draft\"} to restore it first."
                    )
            changed = [f for f in ("title", "content", "status")
                       if f in attrs and attrs[f] != getattr(instance, f)]
            if not changed:
                raise serializers.ValidationError(
                    "No changes detected; a new version was not created."
                )
        return attrs


class DocumentVersionSerializer(serializers.ModelSerializer):
    edited_by = UserBriefSerializer(read_only=True)

    class Meta:
        model = DocumentVersion
        fields = ["id", "version_number", "title", "content", "status", "edited_by", "created_at"]
        read_only_fields = fields


# --------------------------------------------------------------------------- comments
class CommentSerializer(serializers.ModelSerializer):
    author = UserBriefSerializer(read_only=True)
    document = serializers.PrimaryKeyRelatedField(queryset=Document.objects.select_related("workspace"))
    parent = serializers.PrimaryKeyRelatedField(
        queryset=Comment.objects.all(), required=False, allow_null=True
    )
    reply_count = serializers.SerializerMethodField()
    replies = serializers.SerializerMethodField()

    class Meta:
        model = Comment
        fields = ["id", "document", "parent", "author", "body", "reply_count", "replies",
                  "created_at", "updated_at"]
        read_only_fields = ["id", "author", "created_at", "updated_at"]

    def get_reply_count(self, obj):
        return len(obj.replies.all())  # prefetched

    def get_replies(self, obj):
        """Nest replies only when the client asks for a threaded view."""
        if not self.context.get("threaded"):
            return None
        children = sorted(obj.replies.all(), key=lambda c: c.created_at)
        return CommentSerializer(children, many=True, context=self.context).data

    # --- custom validation -------------------------------------------------
    def validate_body(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Comment body cannot be empty.")
        if len(value) > 5000:
            raise serializers.ValidationError("Comment body must be at most 5000 characters.")
        return value

    def validate(self, attrs):
        request = self.context["request"]
        document = attrs.get("document") or (self.instance and self.instance.document)
        parent = attrs.get("parent")

        if self.instance and "document" in attrs and attrs["document"] != self.instance.document:
            raise serializers.ValidationError({"document": "A comment cannot be moved."})
        if parent is not None:
            if parent.document_id != document.id:
                raise serializers.ValidationError(
                    {"parent": "The parent comment belongs to a different document."}
                )
            if self.instance and parent.pk == self.instance.pk:
                raise serializers.ValidationError({"parent": "A comment cannot reply to itself."})
        if self.instance is None:
            require_role(request.user, document.workspace, "viewer")  # any member may comment
        return attrs


# --------------------------------------------------------------------------- tags
class TagSerializer(serializers.ModelSerializer):
    document_count = serializers.IntegerField(read_only=True, default=0)

    class Meta:
        model = Tag
        fields = ["id", "name", "document_count", "created_at"]
        read_only_fields = ["id", "created_at"]

    def validate_name(self, value):
        value = value.strip().lower()
        if not TAG_RE.match(value):
            raise serializers.ValidationError(
                "Tag names must be lowercase letters, digits, '-' or '_' (max 50 chars)."
            )
        if Tag.objects.filter(name=value).exists():
            raise serializers.ValidationError("A tag with this name already exists.")
        return value


class TagAttachSerializer(serializers.Serializer):
    tags = serializers.ListField(child=serializers.CharField(max_length=50), allow_empty=False)
    mode = serializers.ChoiceField(choices=["add", "replace", "remove"], default="add")

    def validate_tags(self, value):
        cleaned = []
        for raw in value:
            name = raw.strip().lower()
            if not TAG_RE.match(name):
                raise serializers.ValidationError(
                    f"'{raw}' is not a valid tag (lowercase letters, digits, '-', '_')."
                )
            if name not in cleaned:
                cleaned.append(name)
        if len(cleaned) > 10:
            raise serializers.ValidationError("A document can have at most 10 tags.")
        return cleaned
