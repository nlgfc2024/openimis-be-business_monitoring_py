from django.conf import settings
from django.db import models

from core.models import HistoryBusinessModel


class BusinessMonitoringRecord(HistoryBusinessModel):
    submission_id = models.UUIDField(unique=True, editable=False)
    beneficiary = models.ForeignKey(
        "social_protection.Beneficiary", models.PROTECT, null=True, blank=True, related_name="+",
    )
    group_beneficiary = models.ForeignKey(
        "social_protection.GroupBeneficiary", models.PROTECT, null=True, blank=True, related_name="+",
    )
    period_start = models.DateField()
    period_end = models.DateField()
    answers = models.JSONField(blank=True)
    form = models.JSONField()
    submitted_by = models.ForeignKey(settings.AUTH_USER_MODEL, models.PROTECT, related_name="+")
    date_submitted = models.DateTimeField()

    class Meta:
        ordering = ("-date_submitted", "-id")
        constraints = [
            models.CheckConstraint(
                check=(
                    models.Q(beneficiary__isnull=False, group_beneficiary__isnull=True)
                    | models.Q(beneficiary__isnull=True, group_beneficiary__isnull=False)
                ),
                name="bm_record_exactly_one_enrolment",
            ),
            models.CheckConstraint(
                check=models.Q(period_end__gte=models.F("period_start")),
                name="bm_record_valid_period",
            ),
        ]
