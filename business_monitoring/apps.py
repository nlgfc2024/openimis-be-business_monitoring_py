from django.apps import AppConfig

from core.module_config_registry import register_validator

from business_monitoring.configuration import validate_monitoring_configuration

DEFAULT_CONFIG = {
    "programmes": {},
    "gql_business_monitoring_view_perms": ["172001"],
    "gql_business_monitoring_submit_perms": ["172002"],
    "gql_business_monitoring_edit_perms": ["172003"],
    "gql_business_monitoring_delete_perms": ["172004"],
}
PERMISSION_KEYS = tuple(key for key in DEFAULT_CONFIG if key.endswith("_perms"))


class BusinessMonitoringConfig(AppConfig):
    name = "business_monitoring"
    verbose_name = "Business Monitoring"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        register_validator(self.name, self.validate_module_config)

    @staticmethod
    def validate_module_config(instance):
        from django.core.exceptions import ValidationError
        from social_protection.models import BenefitPlan

        config = {**DEFAULT_CONFIG, **instance._cfg}
        for key in PERMISSION_KEYS:
            values = config[key]
            if not isinstance(values, list) or not values or any(
                not isinstance(value, str) or not value.strip() for value in values
            ):
                raise ValidationError({"config": f"{key} must be a non-empty list of permission strings."})
        form_config = {"programmes": config["programmes"]}
        validate_monitoring_configuration(form_config)
        codes = form_config["programmes"].keys()
        known = BenefitPlan.objects.filter(code__in=codes, is_deleted=False).values_list("code", flat=True)
        validate_monitoring_configuration(form_config, set(known))
