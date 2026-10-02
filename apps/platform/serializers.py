from rest_framework import serializers

from .models import AuditLog


class AuditLogSerializer(serializers.ModelSerializer):
    actor_name = serializers.SerializerMethodField()
    summary = serializers.SerializerMethodField()
    tone = serializers.SerializerMethodField()

    class Meta:
        model = AuditLog
        fields = ["id", "occurred_at", "actor", "actor_name", "action", "summary", "tone",
                  "target_type", "target_id", "target_ref", "metadata"]

    def get_actor_name(self, obj) -> str | None:
        """Stored at write time (renames and removals don't rewrite history).
        'System' for jobs and webhooks."""
        if obj.actor_id is None:
            return "System"
        return obj.actor_name or (obj.actor.full_name if obj.actor else None)

    def get_summary(self, obj) -> str:
        from .audit import describe
        return describe(obj)[0]

    def get_tone(self, obj) -> str:
        from .audit import describe
        return describe(obj)[1]


class SettingsUpdateSerializer(serializers.Serializer):
    payload = serializers.DictField()


from .models import ExportJob, ImportJob  # noqa: E402


class ImportJobSerializer(serializers.ModelSerializer):
    class Meta:
        model = ImportJob
        fields = ["id", "type", "filename", "status", "rows", "created", "updated",
                  "errors", "created_at"]


class ExportJobSerializer(serializers.ModelSerializer):
    class Meta:
        model = ExportJob
        fields = ["id", "type", "status", "row_count", "includes_pii", "created_by",
                  "created_at"]


class UploadSignRequestSerializer(serializers.Serializer):
    folder = serializers.ChoiceField(
        choices=["campaigns", "products", "misc", "avatars"], default="misc",
        help_text="Sub-folder under the configured base folder.")
