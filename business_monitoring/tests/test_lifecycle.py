from copy import deepcopy
import json
from datetime import date
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import graphene
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.utils import timezone
from core.models import ModuleConfiguration
from django.test import SimpleTestCase, TestCase, override_settings

from business_monitoring.answers import validate_monitoring_answers
from business_monitoring.apps import DEFAULT_CONFIG
from business_monitoring.configuration import effective_monitoring_form, validate_monitoring_configuration
from business_monitoring.models import BusinessMonitoringRecord
from business_monitoring.schema import DeleteBusinessMonitoringRecord, Query, SubmitBusinessMonitoringRecord, UpdateBusinessMonitoringRecord
from core.test_helpers import create_test_technical_user
from individual.models import Group
from social_protection.models import BenefitPlan, GroupBeneficiary


FORM = {"programmes": {"UPG001": {"fields": [
    {"key": "works", "label": "Active business", "type": "boolean"},
    {"key": "income", "label": "Business income", "type": "decimal",
     "visible_if": {"field": "works", "equals": True}},
]}}}


class FormConfigurationTest(SimpleTestCase):
    def test_validation_and_stable_version(self):
        validate_monitoring_configuration(FORM, {"UPG001"})
        form = effective_monitoring_form(FORM, "UPG001")
        self.assertEqual(validate_monitoring_answers(form["fields"], {"works": True, "income": "102.01"}),
                         {"works": True, "income": "102.01"})
        with self.assertRaises(ValidationError):
            validate_monitoring_answers(form["fields"], {"works": False, "income": "102.01"})
        with self.assertRaises(ValidationError):
            validate_monitoring_configuration(FORM, set())
        changed = deepcopy(FORM)
        changed["programmes"]["UPG001"]["fields"][0]["label"] = "Business open"
        self.assertNotEqual(form["version"], effective_monitoring_form(changed, "UPG001")["version"])


@override_settings(ROW_SECURITY=False)
class SubmissionLifecycleTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.submitter = create_test_technical_user(username="bm-test-submitter")
        cls.editor = create_test_technical_user(username="bm-test-editor")
        plan = BenefitPlan(code="UPG001", name="Test UPG", type="GROUP")
        plan.save(user=cls.submitter)
        group = Group(code="TEST-BM")
        group.save(user=cls.submitter)
        cls.enrolment = GroupBeneficiary(group=group, benefit_plan=plan, status="ACTIVE")
        cls.enrolment.save(user=cls.submitter)

    def test_create_retry_update_audit_and_delete(self):
        version = effective_monitoring_form(FORM, "UPG001")["version"]
        config = {**DEFAULT_CONFIG, **FORM}
        arguments = {"enrolment_id": self.enrolment.pk, "enrolment_type": "GROUP"}
        submitter = SimpleNamespace(context=SimpleNamespace(user=self.submitter))
        editor = SimpleNamespace(context=SimpleNamespace(user=self.editor))

        with (
            patch("business_monitoring.schema.monitoring_configuration", return_value=config),
            patch("business_monitoring.access.monitoring_enabled", return_value=True),
            patch.object(type(self.submitter), "has_perms", return_value=True),
            patch("business_monitoring.schema._owns_record_or_is_admin", return_value=True),
        ):
            submission_id = uuid4()
            inputs = dict(**arguments, submission_id=submission_id, period_start=date(2026, 12, 1),
                          form_version=version, answers={"works": True, "income": "102.01"})
            original = SubmitBusinessMonitoringRecord.mutate(None, submitter, **inputs)
            self.assertEqual(SubmitBusinessMonitoringRecord.mutate(None, submitter, **inputs).id, original.id)
            record = BusinessMonitoringRecord.objects.get(pk=original.id)
            self.assertEqual(record.submission_id, submission_id)

            UpdateBusinessMonitoringRecord.mutate(
                None, editor, **arguments, record_id=record.pk, period_start=date(2026, 12, 2),
                answers={"works": True, "income": "140.25"},
            )
            record.refresh_from_db()
            versions = list(record.history.order_by("history_date", "history_id"))
            self.assertEqual([item.answers["income"] for item in versions], ["102.01", "140.25"])
            self.assertEqual([item.history_user_id for item in versions], [self.submitter.pk, self.editor.pk])
            self.assertEqual(record.form["version"], version)

            with patch("business_monitoring.schema._owns_record_or_is_admin", return_value=False):
                records = graphene.Schema(query=Query).execute(
                    "query($id: UUID!){businessMonitoringRecords(enrolmentId:$id,enrolmentType:GROUP)"
                    "{canDelete canEdit}}",
                    variable_values={"id": str(self.enrolment.pk)}, context_value=editor.context,
                )
                self.assertIsNone(records.errors)
                self.assertEqual(records.data["businessMonitoringRecords"], [{"canDelete": True, "canEdit": False}])
                with patch("business_monitoring.access.can_monitor", return_value=False):
                    with self.assertRaises(PermissionDenied):
                        DeleteBusinessMonitoringRecord.mutate(None, editor, **arguments, record_id=record.pk)
                DeleteBusinessMonitoringRecord.mutate(None, editor, **arguments, record_id=record.pk)
            record.refresh_from_db()
            self.assertTrue(record.is_deleted)
            self.assertEqual(record.history.latest().history_user_id, self.editor.pk)

            result = graphene.Schema(query=Query).execute(
                "query($id: UUID!){businessMonitoringRecords(enrolmentId:$id,enrolmentType:GROUP){id}}",
                variable_values={"id": str(self.enrolment.pk)}, context_value=editor.context,
            )
            self.assertIsNone(result.errors)
            self.assertEqual(result.data["businessMonitoringRecords"], [])

    def test_legacy_import_is_idempotent_and_keeps_source_identifiers(self):
        legacy_id = uuid4()
        now = timezone.now()
        row = {
            "id": legacy_id, "beneficiary_id": None, "group_beneficiary_id": self.enrolment.pk,
            "period_start": date(2026, 12, 1), "period_end": date(2026, 12, 2),
            "answers": {"works": True, "income": "400.00"},
            "form": effective_monitoring_form(FORM, "UPG001"), "submitted_by_id": self.submitter.pk,
            "date_submitted": now, "date_updated": now, "date_deleted": None,
        }
        ModuleConfiguration.objects.create(
            module="social_protection", layer="be", version="test",
            config=json.dumps({
                "business_monitoring": FORM,
                "gql_business_monitoring_view_perms": ["171007"],
            }),
        )
        target = "business_monitoring.management.commands.import_legacy_business_monitoring._legacy_rows"
        with patch(target, side_effect=lambda: [deepcopy(row)]):
            call_command("import_legacy_business_monitoring", dry_run=True)
            self.assertFalse(BusinessMonitoringRecord.objects.exists())
            self.assertFalse(ModuleConfiguration.objects.filter(module="business_monitoring").exists())
            call_command("import_legacy_business_monitoring")
            call_command("import_legacy_business_monitoring")
        record = BusinessMonitoringRecord.objects.get(pk=legacy_id)
        self.assertEqual(record.submission_id, legacy_id)
        self.assertEqual(record.answers, row["answers"])
        self.assertEqual(record.form, row["form"])
        self.assertEqual(record.date_submitted, now)
        self.assertEqual(record.history.count(), 1)
        config = ModuleConfiguration.objects.get(module="business_monitoring")._cfg
        self.assertEqual(config["programmes"], FORM["programmes"])
        self.assertNotIn("gql_business_monitoring_view_perms", config)
