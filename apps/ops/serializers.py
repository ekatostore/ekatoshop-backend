from rest_framework import serializers

from apps.platform.models import ReportSchedule

from . import schedules


class SearchHitSerializer(serializers.Serializer):
    id = serializers.CharField()
    title = serializers.CharField()
    code = serializers.CharField(required=False)
    subtitle = serializers.CharField(required=False)
    status = serializers.CharField(required=False, allow_null=True)
    status_tone = serializers.ChoiceField(
        choices=["good", "warn", "bad", "neutral", "info"], required=False, allow_null=True)
    meta = serializers.CharField(required=False)
    meta_tone = serializers.ChoiceField(
        choices=["good", "warn", "bad", "neutral", "info"], required=False)
    href = serializers.CharField()


class SearchGroupSerializer(serializers.Serializer):
    group = serializers.CharField()
    label = serializers.CharField()
    total = serializers.IntegerField()
    hits = SearchHitSerializer(many=True)


class SearchResponse(serializers.Serializer):
    took_ms = serializers.IntegerField()
    groups = SearchGroupSerializer(many=True)


class ReportScheduleSerializer(serializers.ModelSerializer):
    time = serializers.TimeField(format="%H:%M", input_formats=["%H:%M", "%H:%M:%S"])
    recipients = serializers.ListField(child=serializers.EmailField(), min_length=1,
                                       max_length=20)
    attachments = serializers.ListField(
        child=serializers.ChoiceField(choices=["pdf", "csv"]), min_length=1, max_length=2)

    class Meta:
        model = ReportSchedule
        fields = ["id", "report", "frequency", "weekday", "day_of_month", "time",
                  "timezone", "recipients", "attachments", "is_active", "next_run_at",
                  "last_run_at", "created_by", "created_at"]
        read_only_fields = ["id", "next_run_at", "last_run_at", "created_by", "created_at"]
        extra_kwargs = {"weekday": {"allow_null": True, "required": False},
                        "day_of_month": {"required": False}}

    def validate_report(self, value):
        from .reports import SLUGS
        if value not in SLUGS:
            raise serializers.ValidationError(f"Use one of: {', '.join(SLUGS)}.")
        return value

    def validate(self, attrs):
        inst = self.instance
        get = lambda k: attrs.get(k, getattr(inst, k, None))  # noqa: E731
        freq = get("frequency")
        weekday = get("weekday") or ""
        dom = get("day_of_month")
        errors = {}
        if freq == "weekly":
            if not weekday:
                errors["weekday"] = "Required for a weekly schedule."
            dom = None
        elif freq == "monthly":
            if dom is None or not 1 <= dom <= 28:
                errors["day_of_month"] = "Required for a monthly schedule: 1–28."
            weekday = ""
        else:
            weekday, dom = "", None
        if not schedules.zone(get("timezone") or "GMT"):
            errors["timezone"] = "Unknown time zone."
        if errors:
            raise serializers.ValidationError(errors)
        attrs["weekday"] = weekday
        attrs["day_of_month"] = dom
        attrs["recipients"] = sorted({e.lower() for e in get("recipients") or []})
        attrs["attachments"] = sorted(set(get("attachments") or []))
        return attrs


class StaffOrderPaymentSerializer(serializers.Serializer):
    method = serializers.ChoiceField(choices=["momo", "cash", "payment_link"])
    reference = serializers.CharField(required=False, allow_blank=True, max_length=64)
    provider = serializers.ChoiceField(choices=["MTN MoMo", "Telecel Cash", "AirtelTigo Money"],
                                       required=False)
    received_by = serializers.CharField(required=False, allow_blank=True, max_length=80)

    def validate(self, attrs):
        if attrs["method"] == "momo" and not attrs.get("reference"):
            raise serializers.ValidationError({"reference": "The MoMo reference is required."})
        if attrs["method"] == "cash" and not attrs.get("received_by"):
            raise serializers.ValidationError({"received_by": "Who received the cash?"})
        return attrs


class StaffOrderSerializer(serializers.Serializer):
    campaign = serializers.UUIDField()
    quantity = serializers.IntegerField(min_value=1)
    tier = serializers.UUIDField(required=False, allow_null=True, default=None)
    address = serializers.UUIDField(required=False, allow_null=True, default=None)
    payment = StaffOrderPaymentSerializer()
