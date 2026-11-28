from django.contrib.auth import get_user_model
from rest_framework import serializers

from accounts.serializers import UserBriefSerializer
from core.permissions import get_role

from .models import Workspace, WorkspaceMember

User = get_user_model()


class WorkspaceSerializer(serializers.ModelSerializer):
    owner = UserBriefSerializer(read_only=True)
    # Annotated in the queryset with Count(); read_only and default 0 for new objects.
    member_count = serializers.IntegerField(read_only=True, default=0)
    document_count = serializers.IntegerField(read_only=True, default=0)
    my_role = serializers.SerializerMethodField()

    class Meta:
        model = Workspace
        fields = ["id", "name", "description", "owner", "is_active", "member_count",
                  "document_count", "my_role", "created_at", "updated_at"]
        read_only_fields = ["id", "owner", "created_at", "updated_at"]

    def get_my_role(self, obj):
        # Prefer the value annotated by the viewset (no extra query);
        # fall back to a lookup for freshly created objects.
        if hasattr(obj, "my_role_value"):
            return obj.my_role_value
        request = self.context.get("request")
        return get_role(request.user, obj) if request else None

    # --- custom validation -------------------------------------------------
    def validate_name(self, value):
        value = value.strip()
        if len(value) < 3:
            raise serializers.ValidationError("Workspace name must be at least 3 characters.")
        request = self.context["request"]
        owner = self.instance.owner if self.instance else request.user
        clash = Workspace.objects.filter(owner=owner, name__iexact=value, is_active=True)
        if self.instance:
            clash = clash.exclude(pk=self.instance.pk)
        if clash.exists():
            raise serializers.ValidationError("You already own an active workspace with this name.")
        return value


class WorkspaceMemberSerializer(serializers.ModelSerializer):
    user = UserBriefSerializer(read_only=True)

    class Meta:
        model = WorkspaceMember
        fields = ["id", "workspace", "user", "role", "joined_at"]
        read_only_fields = fields


class AddMemberSerializer(serializers.Serializer):
    """Identify the user by exactly one of user_id / username / email."""

    user_id = serializers.UUIDField(required=False)
    username = serializers.CharField(required=False)
    email = serializers.EmailField(required=False)
    role = serializers.ChoiceField(choices=WorkspaceMember.Role.choices,
                                   default=WorkspaceMember.Role.VIEWER)

    def validate(self, attrs):
        given = [k for k in ("user_id", "username", "email") if attrs.get(k)]
        if len(given) != 1:
            raise serializers.ValidationError(
                "Provide exactly one of 'user_id', 'username' or 'email'."
            )
        return attrs

    def get_user(self):
        """Raises User.DoesNotExist - the view turns that into a 404."""
        data = self.validated_data
        if data.get("user_id"):
            return User.objects.get(pk=data["user_id"])
        if data.get("username"):
            return User.objects.get(username=data["username"])
        return User.objects.get(email__iexact=data["email"])
