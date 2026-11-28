from rest_framework import serializers

from accounts.serializers import UserBriefSerializer

from .models import AuditLog


class AuditLogSerializer(serializers.ModelSerializer):
    actor = UserBriefSerializer(read_only=True)
    workspace_name = serializers.CharField(source="workspace.name", read_only=True, default=None)
    description = serializers.SerializerMethodField()

    class Meta:
        model = AuditLog
        fields = ["id", "actor", "action", "model_name", "object_id", "workspace",
                  "workspace_name", "changes", "description", "timestamp"]
        read_only_fields = fields

    def get_description(self, obj):
        who = obj.actor.username if obj.actor else "someone"
        return f"{who} {obj.get_action_display().lower()} {obj.model_name} {obj.object_id}"
