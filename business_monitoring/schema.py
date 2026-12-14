"""Versioned Business Monitoring forms and submissions."""

import graphene
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from graphene.types.generic import GenericScalar

from business_monitoring.access import (
    can_monitor, monitoring_configuration, monitoring_enabled, monitoring_enrolment,
)
from business_monitoring.answers import validate_monitoring_answers
from business_monitoring.configuration import effective_monitoring_form
from business_monitoring.models import BusinessMonitoringRecord
from social_protection.models import Beneficiary


class MonitoringEnrolmentType(graphene.Enum):
    INDIVIDUAL = "INDIVIDUAL"
    GROUP = "GROUP"


class BusinessMonitoringForm(graphene.ObjectType):
    programme_code = graphene.String(required=True)
    version = graphene.String(required=True)
    fields = graphene.List(graphene.NonNull(GenericScalar), required=True)
    can_submit = graphene.Boolean(required=True)


class BusinessMonitoringSubmission(graphene.ObjectType):
    id = graphene.UUID(required=True)
    period_start = graphene.Date(required=True)
    period_end = graphene.Date(required=True)
    answers = GenericScalar(required=True)
    form = GenericScalar(required=True)
    date_submitted = graphene.DateTime(required=True)
    submitter = graphene.String(required=True)
    can_manage = graphene.Boolean(required=True)
    can_edit = graphene.Boolean(required=True)
    can_delete = graphene.Boolean(required=True)

    def resolve_submitter(self, info):
        return self.submitted_by.username



def _current_form(enrolment, configuration):
    return effective_monitoring_form(configuration, enrolment.benefit_plan.code)


def _record_scope(enrolment):
    if isinstance(enrolment, Beneficiary):
        return {"beneficiary_id": enrolment.pk}
    return {"group_beneficiary_id": enrolment.pk}


def _owns_record_or_is_admin(user, record):
    return (
        user.pk == record.submitted_by_id
        or getattr(user, "is_superuser", False)
        or getattr(user, "is_imis_admin", False)
    )


def _managed_record(user, enrolment_id, enrolment_type, record_id, permission_key, *, require_owner=True):
    enrolment = monitoring_enrolment(
        user, enrolment_id, enrolment_type, monitoring_configuration()[permission_key],
    )
    record = BusinessMonitoringRecord.objects.select_for_update().filter(
        pk=record_id, is_deleted=False, **_record_scope(enrolment),
    ).first()
    if record is None or (require_owner and not _owns_record_or_is_admin(user, record)):
        raise PermissionDenied("The monitoring record is unavailable.")
    return record


class Query(graphene.ObjectType):
    business_monitoring_available = graphene.Boolean(required=True)
    business_monitoring_form = graphene.Field(
        BusinessMonitoringForm,
        enrolment_id=graphene.UUID(required=True),
        enrolment_type=MonitoringEnrolmentType(required=True),
    )
    business_monitoring_records = graphene.List(
        graphene.NonNull(BusinessMonitoringSubmission),
        enrolment_id=graphene.UUID(required=True),
        enrolment_type=MonitoringEnrolmentType(required=True),
        offset=graphene.Int(default_value=0),
        limit=graphene.Int(default_value=20),
    )

    def resolve_business_monitoring_available(self, info):
        return monitoring_enabled() and can_monitor(
            info.context.user, monitoring_configuration()["gql_business_monitoring_view_perms"],
        )

    def resolve_business_monitoring_form(self, info, enrolment_id, enrolment_type):
        user = info.context.user
        configuration = monitoring_configuration()
        enrolment = monitoring_enrolment(
            user, enrolment_id, enrolment_type, configuration["gql_business_monitoring_view_perms"],
        )
        form = _current_form(enrolment, configuration)
        if form is not None:
            return {
                **form, "can_submit": can_monitor(user, configuration["gql_business_monitoring_submit_perms"]),
            }
        return None

    def resolve_business_monitoring_records(self, info, enrolment_id, enrolment_type, offset, limit):
        user = info.context.user
        config = monitoring_configuration()
        enrolment = monitoring_enrolment(user, enrolment_id, enrolment_type, config["gql_business_monitoring_view_perms"])
        if offset is None or limit is None or offset < 0 or not 1 <= limit <= 100:
            raise ValidationError("Use a non-negative offset and a limit from 1 to 100.")
        records = list(BusinessMonitoringRecord.objects.filter(
            is_deleted=False, **_record_scope(enrolment),
        ).select_related("submitted_by")[offset:offset + limit])
        can_edit = can_monitor(user, config["gql_business_monitoring_edit_perms"])
        can_delete = can_monitor(user, config["gql_business_monitoring_delete_perms"])
        for record in records:
            in_scope = _owns_record_or_is_admin(user, record)
            record.can_edit = in_scope and can_edit
            record.can_delete = can_delete
            record.can_manage = record.can_edit or record.can_delete
        return records


class SubmitBusinessMonitoringRecord(graphene.Mutation):
    class Arguments:
        enrolment_id = graphene.UUID(required=True)
        enrolment_type = MonitoringEnrolmentType(required=True)
        submission_id = graphene.UUID(required=True)
        period_start = graphene.Date(required=True)
        period_end = graphene.Date()
        form_version = graphene.String(required=True)
        answers = GenericScalar(required=True)

    id = graphene.UUID()
    errors = GenericScalar()

    @classmethod
    @transaction.atomic
    def mutate(cls, root, info, enrolment_id, enrolment_type, submission_id,
               period_start, form_version, answers, period_end=None):
        user = info.context.user
        configuration = monitoring_configuration()
        enrolment = monitoring_enrolment(
            user, enrolment_id, enrolment_type, configuration["gql_business_monitoring_submit_perms"],
        )
        # This mutation returns only an ID, so submit permission does not grant access to history.
        period_end = period_end or period_start
        if period_end < period_start:
            return cls(errors={"period_end": ["The end date must be on or after the start date."]})

        scope = _record_scope(enrolment)
        record = BusinessMonitoringRecord.objects.filter(submission_id=submission_id).first()
        if record and (
            record.is_deleted
            or record.submitted_by_id != user.pk
            or any(getattr(record, field) != value for field, value in scope.items())
        ):
            raise PermissionDenied("That submission ID is unavailable.")
        form = record.form if record else _current_form(enrolment, configuration)
        if form is None or form_version != form["version"]:
            return cls(errors={"form_version": ["The monitoring form changed. Reload it before saving."]})
        try:
            validated = validate_monitoring_answers(form["fields"], answers)
        except ValidationError as error:
            return cls(errors=error.message_dict)

        values = {
            **scope, "submitted_by_id": user.pk, "period_start": period_start,
            "period_end": period_end, "form": form, "answers": validated,
        }
        if record is None:
            try:
                with transaction.atomic():
                    record = BusinessMonitoringRecord(
                        submission_id=submission_id, date_submitted=timezone.now(), **values,
                    )
                    record._history_user = user
                    record.save(user=user, force_insert=True)
            except IntegrityError:
                record = BusinessMonitoringRecord.objects.filter(submission_id=submission_id).first()
                if record is None:
                    raise
        if record.is_deleted or any(getattr(record, field) != value for field, value in values.items()):
            raise PermissionDenied("That submission ID is unavailable.")
        return cls(id=record.pk)


class UpdateBusinessMonitoringRecord(graphene.Mutation):
    class Arguments:
        enrolment_id = graphene.UUID(required=True)
        enrolment_type = MonitoringEnrolmentType(required=True)
        record_id = graphene.UUID(required=True)
        period_start = graphene.Date(required=True)
        answers = GenericScalar(required=True)

    id = graphene.UUID()
    errors = GenericScalar()

    @classmethod
    @transaction.atomic
    def mutate(cls, root, info, enrolment_id, enrolment_type, record_id, period_start, answers):
        record = _managed_record(
            info.context.user, enrolment_id, enrolment_type, record_id,
            "gql_business_monitoring_edit_perms",
        )
        try:
            validated = validate_monitoring_answers(record.form["fields"], answers)
        except ValidationError as error:
            return cls(errors=error.message_dict)
        if period_start != record.period_start and (
            record.period_end == record.period_start or period_start > record.period_end
        ):
            record.period_end = period_start
        record.period_start = period_start
        record.answers = validated
        record._history_user = info.context.user
        record.save(user=info.context.user)
        return cls(id=record.pk)


class DeleteBusinessMonitoringRecord(graphene.Mutation):
    class Arguments:
        enrolment_id = graphene.UUID(required=True)
        enrolment_type = MonitoringEnrolmentType(required=True)
        record_id = graphene.UUID(required=True)

    id = graphene.UUID()

    @classmethod
    @transaction.atomic
    def mutate(cls, root, info, enrolment_id, enrolment_type, record_id):
        record = _managed_record(
            info.context.user, enrolment_id, enrolment_type, record_id,
            "gql_business_monitoring_delete_perms", require_owner=False,
        )
        record._history_user = info.context.user
        record.delete(user=info.context.user)
        return cls(id=record.pk)


class Mutation(graphene.ObjectType):
    submit_business_monitoring_record = SubmitBusinessMonitoringRecord.Field()
    update_business_monitoring_record = UpdateBusinessMonitoringRecord.Field()
    delete_business_monitoring_record = DeleteBusinessMonitoringRecord.Field()
